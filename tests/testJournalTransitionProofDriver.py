"""Independent synthetic partitioned universal-context controls, never actual Kani proofs."""
import copy
import errno
import hashlib
import json
import os
import re
import resource
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from tools import checkJournalTransitionProof

S_EXPECTED_LOOP_UNWINDSET = "_RINvXs2J_NtNtCs8xvirJzNMvV_4core5slice4iterINtB7_4IterNtNtCskHxFLrtx9TZ_14vaibify_domain16operationJournal13JournalRecordENtNtNtNtBb_4iter6traits8iterator8Iterator4findNCNvMs5_NtBS_18journalTransitionsNtBS_9JournalV126frecordApplyPureTransition0EBU_.0:3,_RINvXNvMNtCs6xMQmN1AWUs_5alloc5sliceSp9to_vec_inNtNtCskHxFLrtx9TZ_14vaibify_domain16operationJournal13JournalRecordNtB3_10ConvertVec6to_vecNtNtB8_5alloc6GlobalEBO_.0:3,_RINvNtCs8xvirJzNMvV_4core3ptr9drop_glueSNtNtCskHxFLrtx9TZ_14vaibify_domain16operationJournal13JournalRecordEBG_.0:3,memcmp.0:5"

TA_SYNTHETIC_LOOP_ROWS = (
    ("_RINvXs2J_NtNtCs8xvirJzNMvV_4core5slice4iterINtB7_4IterNtNtCskHxFLrtx9TZ_14vaibify_domain16operationJournal13JournalRecordENtNtNtNtBb_4iter6traits8iterator8Iterator4findNCNvMs5_NtBS_18journalTransitionsNtBS_9JournalV126frecordApplyPureTransition0EBU_.0", 3, "<core::slice::Iter<'_, operationJournal::JournalRecord> as core::iter::Iterator>::find::<{closure@rust/vaibify-domain/src/operationJournal/journalTransitions.rs:260:67: 260:84}>", "/core/src/slice/iter/macros.rs", 343),
    ("_RINvXNvMNtCs6xMQmN1AWUs_5alloc5sliceSp9to_vec_inNtNtCskHxFLrtx9TZ_14vaibify_domain16operationJournal13JournalRecordNtB3_10ConvertVec6to_vecNtNtB8_5alloc6GlobalEBO_.0", 3, "<operationJournal::JournalRecord as alloc::slice::<impl [T]>::to_vec_in::ConvertVec>::to_vec::<alloc::alloc::Global>", "/alloc/src/slice.rs", 430),
    ("_RINvNtCs8xvirJzNMvV_4core3ptr9drop_glueSNtNtCskHxFLrtx9TZ_14vaibify_domain16operationJournal13JournalRecordEBG_.0", 3, "core::ptr::drop_glue::<[operationJournal::JournalRecord]>", "/core/src/ptr/mod.rs", 848),
    ("memcmp.0", 5, "memcmp", "<builtin-library-memcmp>", 25),
)

S_SYNTHETIC_RUSTC = "synthetic nightly compiler, not an installed-tool observation"
BA_SYNTHETIC_ENCODING_HEADER = b"Running with 12 object bits, 52 offset bits (user-specified)\n"
SA_DIAGNOSTIC_HARNESSES = tuple("operationJournal::journalProof::fnCancelBaselineCase" + str(iCase).zfill(2)
    for iCase in range(20))
SA_HARNESSES = (
    "operationJournal::journalProof::fnCancelBaselineGroupZero",
    "operationJournal::journalProof::fnCancelBaselineGroupOne",
    "operationJournal::journalProof::fnCancelBaselineGroupTwo",
    "operationJournal::journalProof::fnCancelBaselineGroupThree",
)
TA_GROUP_CASES = ((0, 4, 8, 12, 16), (1, 5, 9, 13, 17), (2, 6, 10, 14, 18), (3, 7, 11, 15, 19))
TA_SYNTHETIC_DURATIONS = (131, 137, 149, 157)
TA_SYNTHETIC_GROUP_SOURCES = (
    (1122, (1043, 1057, 1071, 1085, 1099), (1145, 1146, 1147, 1148, 1149)),
    (1235, (1156, 1170, 1184, 1198, 1212), (1258, 1259, 1260, 1261, 1262)),
    (1348, (1269, 1283, 1297, 1311, 1325), (1371, 1372, 1373, 1374, 1375)),
    (1461, (1382, 1396, 1410, 1424, 1438), (1484, 1485, 1486, 1487, 1488)),
)
DICT_SYNTHETIC_COMMON_LOCATIONS = {
    'cancel-preserves-operation-identity': (106, 5),
    'cancel-preserves-record-state': (108, 5),
    'cancel-preserves-required-metadata': (109, 5),
    'cancel-preserves-optional-metadata': (113, 5),
    'cancel-preserves-holder-identity': (117, 5),
    'cancel-preserves-absent-holder-fields': (122, 5),
    'cancel-preserves-whole-field-set': (132, 5),
    'cancel-preserves-field-order': (152, 9),
    'cancel-preserves-record-count': (166, 5),
    'cancel-comparison-rejects-wrong-final-codepoint': (194, 9),
    'cancel-preserves-write-intent': (208, 9),
    'cancel-requires-in-flight': (214, 9),
}
S_MUTANT_HARNESS = "operationJournal::journalProof::fnCancelCase00"
BA_SYNTHETIC_MUTANT_ENCODING = ("Checking harness " + S_MUTANT_HARNESS + "...\n").encode() + BA_SYNTHETIC_ENCODING_HEADER
TA_EXPECTED_CASES = (
    (0, None), (1, None), (2, None), (3, None),
    (0, 0), (0, 1), (0, 2), (0, 3),
    (1, 0), (1, 1), (1, 2), (1, 3),
    (2, 0), (2, 1), (2, 2), (2, 3),
    (3, 0), (3, 1), (3, 2), (3, 3),
)
TA_LITERAL_CONTEXT_ARGUMENTS = (
    ('Prepared', 'Prepared', False),
    ('InFlight', 'Prepared', False),
    ('CancelRequested', 'Prepared', False),
    ('NeedsReconciliation', 'Prepared', False),
    ('Prepared', 'Prepared', True),
    ('Prepared', 'InFlight', True),
    ('Prepared', 'CancelRequested', True),
    ('Prepared', 'NeedsReconciliation', True),
    ('InFlight', 'Prepared', True),
    ('InFlight', 'InFlight', True),
    ('InFlight', 'CancelRequested', True),
    ('InFlight', 'NeedsReconciliation', True),
    ('CancelRequested', 'Prepared', True),
    ('CancelRequested', 'InFlight', True),
    ('CancelRequested', 'CancelRequested', True),
    ('CancelRequested', 'NeedsReconciliation', True),
    ('NeedsReconciliation', 'Prepared', True),
    ('NeedsReconciliation', 'InFlight', True),
    ('NeedsReconciliation', 'CancelRequested', True),
    ('NeedsReconciliation', 'NeedsReconciliation', True),
)
SA_PRESERVATION = (
    "cancel-preserves-operation-identity", "cancel-preserves-record-state",
    "cancel-preserves-required-metadata", "cancel-preserves-optional-metadata",
    "cancel-preserves-holder-identity", "cancel-preserves-absent-holder-fields",
    "cancel-preserves-whole-field-set", "cancel-preserves-field-order", "cancel-preserves-record-count",
)
SA_ALL_ASSERTIONS = SA_PRESERVATION + ("cancel-preserves-write-intent", "cancel-requires-in-flight")


def _fbaBuildSyntheticLoopStatus(bCut=False, iaGroups=(0, 1, 2, 3)):
    listRows = []
    for sIdentifier, iBound, sFunction, sSuffix, iLine in TA_SYNTHETIC_LOOP_ROWS:
        listRows.append(("Not unwinding" if bCut else "Unwinding") + " loop " + sIdentifier
            + " iteration " + str(iBound if bCut else 1)
            + " file " + (sSuffix if sIdentifier == "memcmp.0" else "/toolchain/lib/rustlib/src/rust/library" + sSuffix)
            + " line " + str(iLine) + (" function " if sIdentifier == "memcmp.0" else " column 1 function ")
            + sFunction + " thread 0\n")
    baLoops = "".join(listRows).encode("utf-8")
    return b"".join(("Checking harness " + SA_HARNESSES[iGroup] + "...\n").encode()
        + BA_SYNTHETIC_ENCODING_HEADER + baLoops for iGroup in iaGroups)



def _fdictBuildSyntheticExport():
    dictLocation = {"file": "rust/vaibify-domain/src/operationJournal/journalProof.rs", "line": "99", "column": "5"}
    dictExport = {
        "metadata": {"version": "1.0", "kani_version": "0.68.0", "target": "x86_64-unknown-linux-gnu"},
        "project": {"crate_name": ["vaibify_domain"], "workspace_root": "/owned/fixture"},
        "tools": {"kani": "0.68.0", "rustc": S_SYNTHETIC_RUSTC, "cbmc": "6.11.0"},
        "harness_metadata": [], "error_details": [], "property_details": [], "cbmc": [],
        "verification_results": {"summary": {"total_harnesses": 4, "executed": 4, "status": "completed",
            "successful": 4, "failed": 0, "duration_ms": 574}, "results": []},
        "coverage": {"enabled": False},
    }
    for iGroup, (sHarness, iaCases, iDuration) in enumerate(zip(SA_HARNESSES, TA_GROUP_CASES, TA_SYNTHETIC_DURATIONS)):
        iDomainLine, iaCoverFirstLines, iaCaseEndLines = TA_SYNTHETIC_GROUP_SOURCES[iGroup]
        sObserver = "operationJournal::journalProof::fnRequireGroup" + ("Zero", "One", "Two", "Three")[iGroup] + "ContextCovers"
        listChecks = [{"id": iIndex, "status": "Success", "description": sName,
            "category": "assertion", "location": {**dictLocation,
                "line": str(iDomainLine if sName == "cancel-context-domain-complete" else DICT_SYNTHETIC_COMMON_LOCATIONS[sName][0]),
                "column": str(5 if sName == "cancel-context-domain-complete" else DICT_SYNTHETIC_COMMON_LOCATIONS[sName][1])}, "function": sHarness}
            for iIndex, sName in enumerate(SA_ALL_ASSERTIONS + (
                "cancel-comparison-rejects-wrong-final-codepoint", "cancel-context-domain-complete"), 1)]
        for iLocalCase, iCase in enumerate(iaCases):
            sCase = str(iCase).zfill(2)
            iSelected, optionaliSibling = TA_EXPECTED_CASES[iCase]
            sContext = ("selected=" + str(iSelected) + ";sibling="
                + ("none" if optionaliSibling is None else str(optionaliSibling))
                + ";records=" + ("1" if optionaliSibling is None else "2"))
            listChecks.append({"id": len(listChecks) + 1, "status": "Success",
                "description": "cancel-case-" + sCase + "-preserved", "function": sHarness,
                "category": "assertion", "location": {**dictLocation, "line": str(iaCaseEndLines[iLocalCase])}})
            listCovers = ["cancel-case-" + sCase + "-entered:" + sContext,
                "cancel-case-" + sCase + "-comparison-index-12-entered"]
            listCovers += ["cancel-case-" + sCase + "-field-index-" + str(iField) + "-entered" for iField in range(7)]
            for iCover, sCover in enumerate(listCovers):
                listChecks.append({"id": len(listChecks) + 1, "status": "Satisfied",
                    "description": sCover, "category": "cover", "function": sObserver,
                    "location": {**dictLocation, "line": str(iaCoverFirstLines[iLocalCase] + iCover)}})
        dictExport["harness_metadata"].append({"pretty_name": sHarness, "crate_name": "vaibify_domain",
            "attributes": {"kind": "Proof", "should_panic": False}, "source": dict(dictLocation)})
        dictExport["error_details"].append({"harness_id": sHarness, "has_errors": False})
        dictExport["property_details"].append({"harness_id": sHarness, "property_details": {}})
        dictExport["cbmc"].append({"harness_id": sHarness, "cbmc_metadata": {"version": "6.11.0"},
            "configuration": {"object_bits": 12, "solver": "cadical"}})
        dictExport["verification_results"]["results"].append({"harness_id": sHarness, "status": "Success",
            "duration_ms": iDuration, "checks": listChecks})
    _fnRecountSyntheticProperties(dictExport)
    return dictExport


def _fnRecountSyntheticProperties(dictExport):
    dictNames = {"Success": "passed", "Failure": "failed", "Unreachable": "unreachable",
        "Undetermined": "undetermined", "Unknown": "undetermined", "Error": "solver_error",
        "Satisfied": "satisfied", "Unsatisfiable": "unsatisfiable",
        "Covered": "covered", "Uncovered": "uncovered"}
    for dictResult in dictExport["verification_results"]["results"]:
        dictCounts = {sName: 0 for sName in (
            "passed", "failed", "unreachable", "undetermined", "solver_error",
            "satisfied", "unsatisfiable", "covered", "uncovered")}
        for dictCheck in dictResult["checks"]:
            dictCounts[dictNames[dictCheck["status"]]] += 1
        next(dictRow for dictRow in dictExport["property_details"]
            if dictRow["harness_id"] == dictResult["harness_id"])["property_details"] = {
                "total_properties": len(dictResult["checks"]), **dictCounts}


def _fdictFindSyntheticCheck(dictExport, sDescription):
    return next(dictCheck for dictResult in dictExport["verification_results"]["results"]
        for dictCheck in dictResult["checks"] if dictCheck["description"] == sDescription)


def _fsReadSyntheticContextCover(iCase):
    iSelected, optionaliSibling = TA_EXPECTED_CASES[iCase]
    return ("cancel-case-" + str(iCase).zfill(2) + "-entered:selected=" + str(iSelected)
        + ";sibling=" + ("none" if optionaliSibling is None else str(optionaliSibling))
        + ";records=" + ("1" if optionaliSibling is None else "2"))


def _fdictBuildSyntheticCapture():
    return {"iExitCode": 0, "bTimedOut": False, "sCaptureError": "",
            "bDirectChildReaped": True, "bOwnedProcessGroupAbsent": True}


def _fdictBuildSyntheticCaseZeroExport():
    dictExport = _fdictBuildSyntheticExport()
    dictLocation = {"file": "rust/vaibify-domain/src/operationJournal/journalProof.rs", "line": "199", "column": "5"}
    listChecks = [{"id": iIndex, "status": "Success", "description": sName,
        "category": "assertion", "location": dict(dictLocation)}
        for iIndex, sName in enumerate(SA_PRESERVATION + ("cancel-requires-in-flight",), 1)]
    listChecks[9]["location"].update(line="214", column="9")
    listChecks += [
        {"id": 11, "status": "Success", "description": "cancel-case-00-preserved", "category": "assertion", "location": dict(dictLocation)},
        {"id": 12, "status": "Satisfied", "description": "cancel-case-00-entered:selected=0;sibling=none;records=1",
         "category": "cover", "location": dict(dictLocation)},
    ]
    dictExport["harness_metadata"] = [{**dictExport["harness_metadata"][0], "pretty_name": S_MUTANT_HARNESS}]
    for sFamily in ("error_details", "property_details", "cbmc"):
        dictExport[sFamily] = [{**dictExport[sFamily][0], "harness_id": S_MUTANT_HARNESS}]
    dictExport["verification_results"]["results"] = [dictExport["verification_results"]["results"][0]]
    dictExport["verification_results"]["summary"].update(total_harnesses=1, executed=1, successful=1, duration_ms=17)
    dictExport["property_details"][0]["property_details"].update(total_properties=12, passed=11, satisfied=1)
    dictExport["verification_results"]["results"][0].update(harness_id=S_MUTANT_HARNESS, checks=listChecks, duration_ms=17)
    return dictExport


def _fdictBuildSyntheticMutant():
    dictExport = _fdictBuildSyntheticCaseZeroExport()
    dictExport["verification_results"]["summary"].update(successful=0, failed=1)
    iCase = 0
    dictResult = dictExport["verification_results"]["results"][iCase]
    dictResult["status"] = "Failure"
    dictResult["checks"][9]["status"] = "Failure"
    dictResult["checks"][10]["status"] = "Unreachable"
    dictExport["property_details"][iCase]["property_details"].update(passed=9, failed=1, unreachable=1)
    dictExport["error_details"][iCase] = {"harness_id": S_MUTANT_HARNESS, "has_errors": True,
        "exit_status": "properties_failed", "failed_properties_type": "PanicsOnly", "error_type": "assertion_failure"}
    return dictExport


def _fbaBuildSyntheticPlayback(sValues="0", iHarness=0):
    sRows = "\n".join("        vec![" + sValue + "]," for sValue in sValues.split(", "))
    sFunction = "fnCancelCase" + str(iHarness).zfill(2)
    return BA_SYNTHETIC_MUTANT_ENCODING + ("Concrete playback unit test for `" + "operationJournal::journalProof::fnCancelCase" + str(iHarness).zfill(2) + "`:\n```\n"
        "/// Test generated for a synthetic reader fixture\n"
        '/// Check for `assertion`: "cancel-requires-in-flight"\n'
        "#[test]\nfn kani_concrete_playback_" + sFunction + "_42() {\n"
        "    let concrete_vals: Vec<Vec<u8>> = vec![\n" + sRows + "\n    ];\n"
        "    kani::concrete_playback_run(concrete_vals, " + sFunction + ");\n}\n```\n").encode()



def test_complete_synthetic_baseline_requires_each_named_reached_assertion():
    dictActual = checkJournalTransitionProof.fdictReadProof(_fdictBuildSyntheticExport(),
        _fdictBuildSyntheticCapture(), "baseline", _fbaBuildSyntheticLoopStatus(), S_SYNTHETIC_RUSTC)
    assert dictActual["sOutcome"] == "PASS" and dictActual["bFiniteBaselineProved"] is True
    assert dictActual["sEvidenceSchema"] == "PARTITIONED_UNIVERSAL_FINITE_CONTEXT_V1"
    assert dictActual["sCaseEvidenceScope"] == "TWENTY_CONTEXT_OBLIGATIONS_WITHIN_FOUR_ACTUAL_HARNESSES"
    assert dictActual["iProperties"] == 252 and dictActual["listConcreteInputs"] == []
    assert [dictCase["iCase"] for dictCase in dictActual["listCases"]] == list(range(20))
    assert len(dictActual["listHarnesses"]) == 4
    setDescriptions = set()
    setIdentities = set()
    for iGroup, dictHarness in enumerate(dictActual["listHarnesses"]):
        assert {sKey: dictHarness[sKey] for sKey in ("sHarness", "bFailed", "iProperties", "iMeasuredDurationMilliseconds")} == {
            "sHarness": SA_HARNESSES[iGroup], "bFailed": False, "iProperties": 63,
            "iMeasuredDurationMilliseconds": TA_SYNTHETIC_DURATIONS[iGroup]}
        assert [dictRow["dictCaseContext"]["iCase"] for dictRow in dictHarness["listCaseEvidence"]] == list(TA_GROUP_CASES[iGroup])
        for dictEvidence in dictHarness["listCaseEvidence"]:
            iCase = dictEvidence["dictCaseContext"]["iCase"]
            assert len(dictEvidence["listCoverProperties"]) == 9
            assert {dictRow["sDescription"] for dictRow in dictEvidence["listCoverProperties"]} == {
                _fsReadSyntheticContextCover(iCase),
                "cancel-case-" + str(iCase).zfill(2) + "-comparison-index-12-entered",
                *("cancel-case-" + str(iCase).zfill(2) + "-field-index-" + str(iField) + "-entered" for iField in range(7))}
            for dictCover in dictEvidence["listCoverProperties"]:
                assert dictCover["sStatus"] == "Satisfied"
                assert dictCover["dictPropertyIdentity"] == {"sHarness": SA_HARNESSES[iGroup], "iPropertyId": dictCover["iPropertyId"]}
                setDescriptions.add(dictCover["sDescription"])
                setIdentities.add((dictCover["dictPropertyIdentity"]["sHarness"], dictCover["iPropertyId"]))
            assert not any(sKey in dictEvidence for sKey in ("sHarness", "iMeasuredDurationMilliseconds", "bFailed"))
    assert len(setDescriptions) == len(setIdentities) == 180
    assert all("bFailed" not in dictRow and "iMeasuredDurationMilliseconds" not in dictRow for dictRow in dictActual["listCases"])


@pytest.mark.parametrize("sPoison", ["empty-selection", "incomplete", "wrong-harness", "should-panic",
    "wrong-source", "wrong-kani", "wrong-compiler", "wrong-cbmc", "wrong-config", "duplicate-check",
    "unreachable-property", "unwind-failure", "unknown-property", "missing-checks", "count-mismatch", "boolean-count"])
def test_synthetic_baseline_refuses_incomplete_vacuous_and_unrelated_results(sPoison):
    dictExport = _fdictBuildSyntheticExport()
    dictVerification = dictExport["verification_results"]
    listChecks = dictVerification["results"][0]["checks"]
    if sPoison == "empty-selection":
        dictVerification["summary"].update(total_harnesses=0, executed=0)
    elif sPoison == "incomplete":
        dictVerification["summary"]["status"] = "completed_with_fail_fast"
    elif sPoison == "wrong-harness":
        dictExport["harness_metadata"][0]["pretty_name"] = "different_harness"
    elif sPoison == "should-panic":
        dictExport["harness_metadata"][0]["attributes"]["should_panic"] = True
    elif sPoison == "wrong-source":
        dictExport["harness_metadata"][0]["source"]["file"] = "different.rs"
    elif sPoison == "wrong-kani":
        dictExport["metadata"]["kani_version"] = "0.67.0"
    elif sPoison == "wrong-compiler":
        dictExport["tools"]["rustc"] = "runtime 1.92, not the proof compiler"
    elif sPoison == "wrong-cbmc":
        dictExport["tools"]["cbmc"] = "6.10.0"
    elif sPoison == "wrong-config":
        dictExport["cbmc"][0]["configuration"]["object_bits"] = 8
    elif sPoison == "duplicate-check":
        listChecks[1]["id"] = 1
    elif sPoison == "unreachable-property":
        listChecks[9]["status"] = "Unreachable"
        _fnRecountSyntheticProperties(dictExport)
    elif sPoison == "unwind-failure":
        listChecks[9].update(status="Failure", category="unwind", description="unwinding assertion loop 0")
        _fnRecountSyntheticProperties(dictExport)
    elif sPoison == "unknown-property":
        listChecks[9]["status"] = "Unknown"
        _fnRecountSyntheticProperties(dictExport)
    elif sPoison == "missing-checks":
        listChecks.clear()
    elif sPoison == "count-mismatch":
        dictExport["property_details"][0]["property_details"]["passed"] = 1
    else:
        dictVerification["summary"]["executed"] = True
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(), "baseline", _fbaBuildSyntheticLoopStatus(), S_SYNTHETIC_RUSTC)


def test_synthetic_named_guard_counterexample_requires_concrete_non_inflight_input():
    dictCapture = _fdictBuildSyntheticCapture()
    dictCapture["iExitCode"] = 1
    dictActual = checkJournalTransitionProof.fdictReadProof(_fdictBuildSyntheticMutant(),
        dictCapture, "mutant", _fbaBuildSyntheticPlayback(), S_SYNTHETIC_RUSTC)
    assert dictActual["sOutcome"] == "PASS" and dictActual["bNamedGuardMutationKilled"] is True
    assert dictActual["iProperties"] == 12
    assert dictActual["listConcreteInputs"] == [[0]]


@pytest.mark.parametrize("sPoison", ["exit-only", "timeout", "unreaped", "group-live", "no-concrete",
    "selected-inflight", "case-outside-profile", "multiple-inputs", "wrong-harness-byte", "missing-one-playback",
    "unrelated-panic", "unwind", "wrong-property"])
def test_synthetic_mutant_does_not_credit_setup_panic_unwind_or_missing_counterexample(sPoison):
    dictExport = _fdictBuildSyntheticMutant()
    dictCapture = _fdictBuildSyntheticCapture()
    dictCapture["iExitCode"] = 1
    baPlayback = _fbaBuildSyntheticPlayback()
    if sPoison == "exit-only":
        dictExport = _fdictBuildSyntheticCaseZeroExport()
    elif sPoison == "timeout":
        dictCapture["bTimedOut"] = True
    elif sPoison == "unreaped":
        dictCapture["bDirectChildReaped"] = False
    elif sPoison == "group-live":
        dictCapture["bOwnedProcessGroupAbsent"] = False
    elif sPoison == "no-concrete":
        baPlayback = BA_SYNTHETIC_MUTANT_ENCODING + b"verification failed, but no concrete inputs retained"
    elif sPoison == "selected-inflight":
        baPlayback = _fbaBuildSyntheticPlayback("1", 1)
    elif sPoison == "case-outside-profile":
        baPlayback = _fbaBuildSyntheticPlayback("20")
    elif sPoison == "multiple-inputs":
        baPlayback = _fbaBuildSyntheticPlayback("0, 0")
    elif sPoison == "wrong-harness-byte":
        baPlayback = _fbaBuildSyntheticPlayback("2", 0)
    elif sPoison == "missing-one-playback":
        baPlayback = BA_SYNTHETIC_MUTANT_ENCODING
    else:
        dictCheck = dictExport["verification_results"]["results"][0]["checks"][9]
        dictCheck["description"] = {"unrelated-panic": "allocation or indexing panic",
            "unwind": "unwinding assertion loop 0", "wrong-property": "cancel-preserves-holder-identity"}[sPoison]
        if sPoison == "unwind":
            dictCheck["category"] = "unwind"
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, dictCapture, "mutant", baPlayback, S_SYNTHETIC_RUSTC)


def test_cancel_mutation_changes_only_the_shipped_cancel_guard():
    sGuard = "        if recordOperation.recordState != RecordState::InFlight { return Err(JournalMutationRefusal::NotInFlight); }"
    sBefore = "    pub fn fnAmendHolder() {\n" + sGuard + "\n    }\n"
    sCancel = "    fn fnRequireCancelInFlight() {\n" + sGuard + "\n    }\n"
    sAfter = "    pub fn fnPoison() {\n        preserve();\n    }\n"
    sActual = checkJournalTransitionProof.fsMutateCancelGuard(sBefore + sCancel + sAfter)
    assert sActual == sBefore + "    fn fnRequireCancelInFlight() {\n        if false { return Err(JournalMutationRefusal::NotInFlight); }\n    }\n" + sAfter


def test_duplicate_json_evidence_keys_refuse_instead_of_overwriting():
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        json.loads('{"status":"Failure","status":"Success"}',
                   object_pairs_hook=checkJournalTransitionProof.fdictRequireUniqueJsonKeys)


def test_final_reviewed_offline_config_is_required_instead_of_raw_generated_provenance():
    baFinal = (b'[net]\noffline = true\n\n[source.crates-io]\nreplace-with = "vendored-sources"\n'
               b'\n[source.vendored-sources]\ndirectory = "vendor"\n')
    assert len(baFinal) == 123
    checkJournalTransitionProof.fnRequireReviewedVendorConfig(baFinal)
    baRaw = baFinal.removeprefix(b'[net]\noffline = true\n\n')
    assert len(baRaw) == 101
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fnRequireReviewedVendorConfig(baRaw)


@pytest.mark.parametrize("bGroupEventuallyAbsent", [True, False])
def test_controlled_clock_waits_for_group_after_direct_child_reap(tmp_path, monkeypatch, bGroupEventuallyAbsent):
    dictClock = {"fNow": 0.0}
    listSignals = []

    class ProcessFixture:
        pid = 777777
        iWaits = 0

        def wait(self, **kwargs):
            self.iWaits += 1
            if self.iWaits == 1:
                raise checkJournalTransitionProof.subprocess.TimeoutExpired(["controlled-no-child"], kwargs["timeout"])
            return -15

        def poll(self):
            return -15

    processFixture = ProcessFixture()

    def fnAdvanceClock(fSeconds):
        dictClock["fNow"] += fSeconds

    monkeypatch.setattr(checkJournalTransitionProof.time, "monotonic", lambda: dictClock["fNow"])
    monkeypatch.setattr(checkJournalTransitionProof.time, "sleep", fnAdvanceClock)
    monkeypatch.setattr(checkJournalTransitionProof.subprocess, "Popen", lambda *args, **kwargs: processFixture)
    monkeypatch.setattr(checkJournalTransitionProof.os, "killpg", lambda iGroup, iSignal: listSignals.append((iGroup, iSignal)))
    monkeypatch.setattr(checkJournalTransitionProof, "fbGroupAbsent",
        lambda iGroup: bGroupEventuallyAbsent and dictClock["fNow"] >= 4)
    if bGroupEventuallyAbsent:
        dictCapture = checkJournalTransitionProof.fdictCapture(["controlled-no-child"], tmp_path, {}, tmp_path, "controlled")
        assert dictCapture["bTimedOut"] is True
        assert dictCapture["bDirectChildReaped"] is True
        assert dictCapture["bOwnedProcessGroupAbsent"] is True
        assert 4 <= dictCapture["fElapsedSeconds"] <= 6
    else:
        with pytest.raises(checkJournalTransitionProof.JournalProofError, match="Unknown proof-process settlement"):
            checkJournalTransitionProof.fdictCapture(["controlled-no-child"], tmp_path, {}, tmp_path, "controlled")
        dictCapture = json.loads((tmp_path / "controlled.capture.json").read_bytes())
        assert dictCapture["bOwnedProcessGroupAbsent"] is False
        assert dictCapture["bDirectChildReaped"] is True
        assert dictCapture["fElapsedSeconds"] == 6
    assert listSignals == [(777777, checkJournalTransitionProof.signal.SIGTERM),
                           (777777, checkJournalTransitionProof.signal.SIGKILL)]
    dictSettlement = json.loads((tmp_path / "controlled.process-settlement.json").read_bytes())
    assert dictSettlement["iPid"] == 777777
    assert dictSettlement["bRawHashesRecorded"] is False


def test_finite_case_contexts_match_the_independent_literal_twenty_journals():
    listExpected = [
        (0, None), (1, None), (2, None), (3, None),
        (0, 0), (0, 1), (0, 2), (0, 3),
        (1, 0), (1, 1), (1, 2), (1, 3),
        (2, 0), (2, 1), (2, 2), (2, 3),
        (3, 0), (3, 1), (3, 2), (3, 3),
    ]
    listActual = [checkJournalTransitionProof.fdictReadCaseContext(iCase) for iCase in range(20)]
    assert [(dictCase["iSelectedState"], dictCase["iSiblingState"]) for dictCase in listActual] == listExpected
    assert [dictCase["iCase"] for dictCase in listActual] == list(range(20))
    assert [dictCase["iRecords"] for dictCase in listActual] == [1, 1, 1, 1] + [2] * 16
    assert [dictCase["bIncludeSibling"] for dictCase in listActual] == [False] * 4 + [True] * 16



def test_complete_successful_mutant_is_literal_survived_failure():
    dictActual = checkJournalTransitionProof.fdictReadProof(_fdictBuildSyntheticCaseZeroExport(),
        _fdictBuildSyntheticCapture(), "mutant", BA_SYNTHETIC_MUTANT_ENCODING, S_SYNTHETIC_RUSTC)
    assert dictActual["sOutcome"] == "FAIL" and dictActual["sDisposition"] == "SURVIVED"
    assert dictActual["bNamedGuardMutationKilled"] is False and dictActual["iProperties"] == 12


def test_tagged_kani_selects_one_twenty_case_baseline_and_separate_exact_mutant():
    listArguments = checkJournalTransitionProof.flistProofArguments(
        Path("/owned/tool"), Path("/owned/copy"), Path("/owned/target"), Path("/owned/result.json"))
    listFeatures = [listArguments[iIndex + 1] for iIndex, sArgument in enumerate(listArguments[:-1]) if sArgument == "-Z"]
    listHarnesses = [listArguments[iIndex + 1] for iIndex, sArgument in enumerate(listArguments[:-1]) if sArgument == "--harness"]
    assert listFeatures == ["unstable-options", "concrete-playback"]
    assert listHarnesses == list(SA_HARNESSES)
    assert listArguments.count("--exact") == listArguments.count("--jobs") == 1
    assert listArguments[listArguments.index("--jobs") + 1] == "1"
    assert "--default-unwind" not in listArguments and "--unwind" not in listArguments
    sProof = (Path(__file__).resolve().parents[1] / "rust/vaibify-domain/src/operationJournal/journalProof.rs").read_text(encoding="utf-8")
    assert re.findall(r"#\[kani::proof\]\n#\[kani::unwind\((\d+)\)\]\nfn (fnCancel\w+)\(\)", sProof) == [
        ("16", "fnCancelBaselineCase" + str(iCase).zfill(2)) for iCase in range(20)] + [("16", "fnCancelCase00"), ("16", "fnCancelBaselineUniversal")] + [
        ("16", "fnCancelBaselineGroup" + sWord) for sWord in ("Zero", "One", "Two", "Three")]
    assert listArguments[listArguments.index("--harness-timeout") + 1] == "300s"
    iForwardingIndex = listArguments.index("--cbmc-args")
    assert "--concrete-playback" not in listArguments[:iForwardingIndex]
    assert listArguments[iForwardingIndex:] == ["--cbmc-args", "--symex-cache-dereferences", "--max-field-sensitivity-array-size", "52", "--unwindset", S_EXPECTED_LOOP_UNWINDSET, "--object-bits", "12"]
    assert checkJournalTransitionProof.I_TIMEOUT_SECONDS == 300
    assert "--fail-fast" not in listArguments
    assert not any(sArgument.startswith("--no-") or sArgument == "--prove-safety-only" for sArgument in listArguments)
    listMutant = checkJournalTransitionProof.flistProofArguments(
        Path("/owned/tool"), Path("/owned/copy"), Path("/owned/target"), Path("/owned/mutant.json"), "mutant")
    assert [listMutant[iIndex + 1] for iIndex, sArgument in enumerate(listMutant[:-1]) if sArgument == "--harness"] == [S_MUTANT_HARNESS]
    assert listMutant[listMutant.index("--jobs") + 1] == "1"
    assert listMutant[listMutant.index("--default-unwind") + 1] == "16"
    assert listMutant[listMutant.index("--harness-timeout") + 1] == "300s"
    iMutantForwardingIndex = listMutant.index("--cbmc-args")
    assert listMutant[iMutantForwardingIndex - 2:iMutantForwardingIndex] == ["--concrete-playback", "print"]
    assert listMutant[iMutantForwardingIndex:] == ["--cbmc-args", "--symex-cache-dereferences", "--max-field-sensitivity-array-size", "52", "--object-bits", "12"]
    assert checkJournalTransitionProof.I_CBMC_OBJECT_BITS == 12
    for listVariant in (listArguments, listMutant):
        assert listVariant.count("--cbmc-args") == listVariant.count("--object-bits") == 1
        iObjectBits = listVariant.index("--object-bits")
        assert iObjectBits > listVariant.index("--cbmc-args") and listVariant[iObjectBits + 1] == "12"
        assert not any(sArgument.startswith("--object-bits=") for sArgument in listVariant)



@pytest.mark.parametrize("sMissing", SA_ALL_ASSERTIONS)
def test_synthetic_typed_proof_requires_each_independent_literal_property(sMissing):
    dictExport = _fdictBuildSyntheticExport()
    _fdictFindSyntheticCheck(dictExport, sMissing)["description"] = "unrelated successful property"
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(),
            "baseline", _fbaBuildSyntheticLoopStatus(), S_SYNTHETIC_RUSTC)



@pytest.mark.parametrize("iCase", range(20))
def test_every_case_individually_requires_its_exact_selected_sibling_and_presence_context(iCase):
    dictExport = _fdictBuildSyntheticExport()
    dictCover = _fdictFindSyntheticCheck(dictExport, _fsReadSyntheticContextCover(iCase))
    dictCover["description"] = dictCover["description"].replace(";records=", ";wrong-records=")
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(),
            "baseline", _fbaBuildSyntheticLoopStatus(), S_SYNTHETIC_RUSTC)


@pytest.mark.parametrize("iCase", range(1, 20))
def test_other_literal_cases_are_not_the_selected_prepared_case00_counterexample(iCase):
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.flistReadPlaybackInputs(_fbaBuildSyntheticPlayback(str(iCase), iCase))


@pytest.mark.parametrize("sByte", ["1", "8", "9", "10", "11", "20", "255", "-1", "true", "0, 0"])
def test_inflight_outside_profile_and_extra_playback_inputs_never_count_as_guard_kills(sByte):
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.flistReadPlaybackInputs(_fbaBuildSyntheticPlayback(sByte))



@pytest.mark.parametrize("iCase", range(20))
@pytest.mark.parametrize("sPoison", ["missing-cover", "duplicate-cover", "extra-cover", "wrong-cover-class",
    "unsatisfied-cover", "unreachable-cover", "wrong-cover-source", "missing-case-assertion",
    "unreachable-case-assertion", "wrong-case-source", "wrong-case-label", "all-post-assume-unreachable"])
def test_complete_case_evidence_refuses_missing_vacuous_or_misattributed_cases(iCase, sPoison):
    dictExport = _fdictBuildSyntheticExport()
    listChecks = dictExport["verification_results"]["results"][iCase % 4]["checks"]
    dictCover = _fdictFindSyntheticCheck(dictExport, _fsReadSyntheticContextCover(iCase))
    dictCase = _fdictFindSyntheticCheck(dictExport, "cancel-case-" + str(iCase).zfill(2) + "-preserved")
    if sPoison == "missing-cover":
        listChecks.remove(dictCover)
    elif sPoison in ("duplicate-cover", "extra-cover"):
        listChecks.append({**copy.deepcopy(dictCover), "id": 999,
            "description": dictCover["description"] if sPoison == "duplicate-cover" else "cancel-case-20-entered"})
    elif sPoison == "wrong-cover-class":
        dictCover["category"] = "assertion"
    elif sPoison in ("unsatisfied-cover", "unreachable-cover"):
        dictCover["status"] = "Unsatisfiable" if sPoison == "unsatisfied-cover" else "Unreachable"
    elif sPoison == "wrong-cover-source":
        dictCover["location"]["file"] = "unrelated.rs"
    elif sPoison == "missing-case-assertion":
        listChecks.remove(dictCase)
    elif sPoison == "unreachable-case-assertion":
        dictCase["status"] = "Unreachable"
    elif sPoison == "wrong-case-source":
        dictCase["location"]["file"] = "unrelated.rs"
    elif sPoison == "wrong-case-label":
        dictCase["description"] = "cancel-case-20-preserved"
    else:
        for dictCheck in listChecks:
            if dictCheck["category"] == "assertion":
                dictCheck["status"] = "Unreachable"
    _fnRecountSyntheticProperties(dictExport)
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(),
            "baseline", _fbaBuildSyntheticLoopStatus(), S_SYNTHETIC_RUSTC)


@pytest.mark.parametrize("iGroup", range(4))
@pytest.mark.parametrize("sRows", ["harness_metadata", "error_details", "property_details", "cbmc", "results"])
@pytest.mark.parametrize("sPoison", ["missing", "duplicate", "extra", "wrong-identity", "repeated-identity"])
def test_every_export_family_requires_the_exact_single_baseline_harness_identity(iGroup, sRows, sPoison):
    dictExport = _fdictBuildSyntheticExport()
    listRows = dictExport["verification_results"]["results"] if sRows == "results" else dictExport[sRows]
    sKey = "pretty_name" if sRows == "harness_metadata" else "harness_id"
    if sPoison == "missing":
        listRows.pop(iGroup)
    elif sPoison == "duplicate":
        listRows.append(copy.deepcopy(listRows[iGroup]))
    elif sPoison == "extra":
        listRows.append({**copy.deepcopy(listRows[iGroup]), sKey: "unrelated::fnOther"})
    elif sPoison == "repeated-identity":
        listRows[iGroup][sKey] = SA_HARNESSES[(iGroup + 1) % 4]
    else:
        listRows[iGroup][sKey] = "unrelated::fnOther"
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(), "baseline", _fbaBuildSyntheticLoopStatus(), S_SYNTHETIC_RUSTC)


def test_actual_case_properties_join_by_context_instead_of_unrelated_position():
    dictExport = _fdictBuildSyntheticExport()
    for dictResult in dictExport["verification_results"]["results"]:
        dictResult["checks"].reverse()
    dictExport["verification_results"]["results"].reverse()
    for sFamily in ("harness_metadata", "property_details", "cbmc", "error_details"):
        dictExport[sFamily] = dictExport[sFamily][1:] + dictExport[sFamily][:1]
    dictActual = checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(), "baseline", _fbaBuildSyntheticLoopStatus(), S_SYNTHETIC_RUSTC)
    assert dictActual["sOutcome"] == "PASS" and len(dictActual["listCases"]) == 20
    assert len(dictActual["listHarnesses"]) == 4


@pytest.mark.parametrize("sPoison", ["duration", "successful", "failed", "executed"])
def test_single_harness_summary_must_match_its_measured_result(sPoison):
    dictExport = _fdictBuildSyntheticExport()
    dictSummary = dictExport["verification_results"]["summary"]
    sKey = "duration_ms" if sPoison == "duration" else sPoison
    dictSummary[sKey] += 1
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(), "baseline", _fbaBuildSyntheticLoopStatus(), S_SYNTHETIC_RUSTC)


def test_mutant_requires_its_selected_already_proved_case_reachable():
    dictExport = _fdictBuildSyntheticMutant()
    dictExport["verification_results"]["results"][0]["checks"][11]["status"] = "Unreachable"
    dictExport["property_details"][0]["property_details"].update(satisfied=0, unreachable=2)
    dictCapture = _fdictBuildSyntheticCapture()
    dictCapture["iExitCode"] = 1
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, dictCapture, "mutant", _fbaBuildSyntheticPlayback(), S_SYNTHETIC_RUSTC)


@pytest.mark.parametrize("sRows", ["harness_metadata", "error_details", "property_details", "cbmc", "results"])
def test_mutant_requires_the_exact_previously_proved_prepared_case_not_another_harness(sRows):
    dictExport = _fdictBuildSyntheticMutant()
    listRows = dictExport["verification_results"]["results"] if sRows == "results" else dictExport[sRows]
    sKey = "pretty_name" if sRows == "harness_metadata" else "harness_id"
    listRows[0][sKey] = SA_HARNESSES[0]
    dictCapture = _fdictBuildSyntheticCapture()
    dictCapture["iExitCode"] = 1
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, dictCapture, "mutant", _fbaBuildSyntheticPlayback(), S_SYNTHETIC_RUSTC)


def test_named_guard_panic_can_make_only_its_later_end_assertion_unreachable():
    dictExport = _fdictBuildSyntheticMutant()
    assert dictExport["verification_results"]["results"][0]["checks"][10]["status"] == "Unreachable"
    dictCapture = _fdictBuildSyntheticCapture()
    dictCapture["iExitCode"] = 1
    dictActual = checkJournalTransitionProof.fdictReadProof(dictExport, dictCapture, "mutant", _fbaBuildSyntheticPlayback(), S_SYNTHETIC_RUSTC)
    assert dictActual["bNamedGuardMutationKilled"] is True
    dictExport["verification_results"]["results"][0]["checks"][4]["status"] = "Unreachable"
    dictExport["property_details"][0]["property_details"].update(passed=8, unreachable=2)
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, dictCapture, "mutant", _fbaBuildSyntheticPlayback(), S_SYNTHETIC_RUSTC)



def test_canonical_typed_proof_fixture_keeps_the_independent_literal_codepoints():
    pathProof = Path(__file__).resolve().parents[1] / "rust/vaibify-domain/src/operationJournal/journalProof.rs"
    sProof = pathProof.read_text(encoding="utf-8")
    listActual = [[int(sCodepoint.strip()) for sCodepoint in sVector.split(",")]
        for sVector in re.findall(r"PythonString \{ listCodepoints: alloc::vec!\[([0-9, ]+)\] \}", sProof)]
    saExpected = [
        "b", "a", "helper", "tb", "ta", "p", "f", "xb", "xa", "a",
    ]
    assert ["".join(chr(iCodepoint) for iCodepoint in iaValue) for iaValue in listActual] == saExpected
    assert "PythonString::fsCreateFromUnicode" not in sProof
    sFieldFixture = sProof.split("listFieldNames: alloc::vec![", 1)[1].split("],", 1)[0]
    assert re.findall(r"JournalRecordField::(\w+)", sFieldFixture) == [
        "State", "Kind", "Target", "PreparedIso", "InFlightIso", "DockerExecId", "HolderPid"]


@pytest.mark.skipif(sys.platform != "linux", reason="The fixed Kani child RLIMIT_AS contract is Linux-only")
@pytest.mark.parametrize("bLowerInherited", [False, True])
def test_real_linux_proof_child_caps_virtual_address_space_without_changing_parent(tmp_path, bLowerInherited):
    tParentBefore = resource.getrlimit(resource.RLIMIT_AS)
    tInherited = tParentBefore
    pathReceipt = tmp_path / "child-limit.json"
    sProbe = r"""import errno, json, mmap, resource, subprocess, sys
try:
    genericMapping = mmap.mmap(-1, 12884901888 + 4096, prot=0)
except OSError as errorMemory:
    iError = errorMemory.errno
else:
    genericMapping.close()
    raise AssertionError("A virtual mapping larger than the proof cap was accepted")
if iError != errno.ENOMEM:
    raise AssertionError("The over-cap mapping did not report ENOMEM")
with mmap.mmap(-1, 4096, prot=0):
    pass
sDescendant = "import json, resource; print(json.dumps(list(resource.getrlimit(resource.RLIMIT_AS))))"
processChild = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", sDescendant],
    check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5)
print(json.dumps({"listSelfLimits": list(resource.getrlimit(resource.RLIMIT_AS)),
    "listDescendantLimits": json.loads(processChild.stdout), "iAboveCapErrno": iError}))
"""
    listKaniArguments = [sys.executable, "-I", "-S", "-B", "-c", sProbe]
    listLaunchArguments = checkJournalTransitionProof.flistBuildProofChildArguments(listKaniArguments, pathReceipt)
    if bLowerInherited:
        iHard = 384 * 1024 * 1024 if tParentBefore[1] == resource.RLIM_INFINITY else min(tParentBefore[1], 384 * 1024 * 1024)
        iSoft = min(iHard, 256 * 1024 * 1024) if tParentBefore[0] == resource.RLIM_INFINITY else min(tParentBefore[0], iHard, 256 * 1024 * 1024)
        tInherited = (iSoft, iHard)
        sAncestor = r"""import os, resource, sys
resource.setrlimit(resource.RLIMIT_AS, (int(sys.argv[1]), int(sys.argv[2])))
os.execv(sys.argv[3], sys.argv[3:])
"""
        listLaunchArguments = [sys.executable, "-I", "-S", "-B", "-c", sAncestor,
                               str(iSoft), str(iHard), *listLaunchArguments]
    try:
        processResult = subprocess.run(listLaunchArguments, check=True, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, timeout=15)
    finally:
        assert resource.getrlimit(resource.RLIMIT_AS) == tParentBefore
    dictObserved = json.loads(processResult.stdout)
    dictReceipt = json.loads(pathReceipt.read_text(encoding="utf-8"))
    listActual = dictObserved["listSelfLimits"]
    assert dictReceipt["listInheritedLimits"] == list(tInherited)
    assert dictReceipt["listAppliedLimits"] == listActual == dictObserved["listDescendantLimits"]
    assert 0 < listActual[0] <= listActual[1] <= 12884901888
    assert dictReceipt["iConfiguredCapBytes"] == 12884901888 and dictReceipt["bMemoryUsageMeasured"] is False
    assert pathReceipt.stat().st_mode & 0o777 == 0o600
    assert dictObserved["iAboveCapErrno"] == errno.ENOMEM
    if bLowerInherited:
        assert listActual == list(tInherited)
    elif tInherited == (resource.RLIM_INFINITY, resource.RLIM_INFINITY):
        assert listActual == [12884901888, 12884901888]
    for iBefore, iAfter in zip(tInherited, listActual):
        assert iBefore == resource.RLIM_INFINITY or iAfter <= iBefore



@pytest.mark.parametrize("iCase", range(20))
@pytest.mark.parametrize("sMissing", ["entry-context", "result-end"])
def test_every_finite_case_requires_both_its_context_cover_and_its_meaningful_end(iCase, sMissing):
    dictExport = _fdictBuildSyntheticExport()
    sDescription = (_fsReadSyntheticContextCover(iCase) if sMissing == "entry-context"
        else "cancel-case-" + str(iCase).zfill(2) + "-preserved")
    dictExport["verification_results"]["results"][iCase % 4]["checks"].remove(
        _fdictFindSyntheticCheck(dictExport, sDescription))
    _fnRecountSyntheticProperties(dictExport)
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(),
            "baseline", _fbaBuildSyntheticLoopStatus(), S_SYNTHETIC_RUSTC)


def test_single_index_context_predicates_and_observed_counts_match_independent_literal_journals():
    pathProof = Path(__file__).resolve().parents[1] / "rust/vaibify-domain/src/operationJournal/journalProof.rs"
    sProof = pathProof.read_text(encoding="utf-8")
    listBodies = re.findall(r"fn fnCancelBaselineCase(\d{2})\(\) \{\n(.*?)\n\}", sProof, re.DOTALL)
    assert [int(sCase) for sCase, _ in listBodies] == list(range(20))
    dictStates = {"Prepared": 0, "InFlight": 1, "CancelRequested": 2, "NeedsReconciliation": 3}
    for (sCase, sBody), (iSelected, optionaliSibling) in zip(listBodies, TA_EXPECTED_CASES):
        listStates = re.findall(r"let (recordState|recordSiblingState) = RecordState::(\w+);", sBody)
        assert [(sName, dictStates[sState]) for sName, sState in listStates] == [
            ("recordState", iSelected), ("recordSiblingState", 0 if optionaliSibling is None else optionaliSibling)]
        assert re.findall(r"let bIncludeSibling = (true|false);", sBody) == ["false" if optionaliSibling is None else "true"]
        listCovers = re.findall(r'kani::cover!\(recordState == RecordState::(\w+)\s*'
            r'&& recordSiblingState == RecordState::(\w+) && (!?bIncludeSibling),\s*"([^"\n]+)"\);', sBody)
        assert len(listCovers) == 1
        sSelected, sSibling, sPresence, sLabel = listCovers[0]
        assert (dictStates[sSelected], dictStates[sSibling], sPresence) == (
            iSelected, 0 if optionaliSibling is None else optionaliSibling,
            "!bIncludeSibling" if optionaliSibling is None else "bIncludeSibling")
        assert sLabel == "cancel-case-" + sCase + "-entered:selected=" + str(iSelected) + ";sibling=" + (
            "none" if optionaliSibling is None else str(optionaliSibling)) + ";records=" + ("1" if optionaliSibling is None else "2")
        assert re.findall(r'kani::assert\(iObservedRecords == (\d+), "cancel-case-(\d+)-preserved"\);', sBody) == [
            ("1" if optionaliSibling is None else "2", sCase)]
        sPresenceArgument = "false" if optionaliSibling is None else "true"
        iSiblingArgument = 0 if optionaliSibling is None else optionaliSibling
        assert sBody.count("fiProveCancelCase::<" + str(iSelected) + ", " + str(iSiblingArgument) + ", "
            + sPresenceArgument + ", true>(usize::from(iCodepointIndex), usize::from(iFieldIndex))") == 1


@pytest.mark.parametrize("sWarning", [
    "WARNING: loop identifier stale.0 for non-existent function provided with unwindset",
    "WARNING: loop identifier stale.0 provided with unwindset does not match any loop",
    "WARNING: loop identifier stale.label provided with unwindset is ambiguous",
])
@pytest.mark.parametrize("sStream", ["stdout", "stderr"])
@pytest.mark.parametrize("sVariant", ["baseline", "mutant"])
def test_even_complete_export_cannot_hide_a_rejected_loop_override(sWarning, sStream, sVariant):
    baWarning = (sWarning + "\n").encode("utf-8")
    dictExport = _fdictBuildSyntheticExport() if sVariant == "baseline" else _fdictBuildSyntheticMutant()
    dictCapture = _fdictBuildSyntheticCapture()
    dictCapture["iExitCode"] = 0 if sVariant == "baseline" else 1
    baStdout = _fbaBuildSyntheticLoopStatus() if sVariant == "baseline" else _fbaBuildSyntheticPlayback()
    with pytest.raises(checkJournalTransitionProof.JournalProofError, match="Unknown or ambiguous"):
        checkJournalTransitionProof.fdictReadProof(dictExport, dictCapture, sVariant,
            baStdout + baWarning if sStream == "stdout" else baStdout, S_SYNTHETIC_RUSTC,
            baStderr=baWarning if sStream == "stderr" else b"")


@pytest.mark.parametrize("bCut", [False, True])
def test_four_loop_status_records_actual_cut_or_observed_no_cut(bCut):
    dictActual = checkJournalTransitionProof.fdictReadProof(_fdictBuildSyntheticExport(),
        _fdictBuildSyntheticCapture(), "baseline", _fbaBuildSyntheticLoopStatus(bCut), S_SYNTHETIC_RUSTC)
    dictEvidence = dictActual["dictLoopUnwindEvidence"]
    assert dictEvidence["iConfiguredDefaultUnwind"] == 16
    assert [dictRow["sHarness"] for dictRow in dictEvidence["listHarnesses"]] == list(SA_HARNESSES)
    for dictRow in dictEvidence["listHarnesses"]:
        assert [(dictLoop["iConfiguredBound"], dictLoop["iMaximumObservedIteration"], dictLoop["bEffectiveCutObserved"],
             dictLoop["sObservation"]) for dictLoop in dictRow["dictLoopUnwindEvidence"]["listLoops"]] == [
        (iBound, iBound if bCut else 1, bCut, "EFFECTIVE_CUT_AT_CONFIGURED_BOUND" if bCut else "TARGET_OBSERVED_NO_CUT")
        for iBound in (3, 3, 3, 5)]


@pytest.mark.parametrize("bOneTargetOnly", [False, True])
def test_absent_target_status_is_not_natural_exit_evidence(bOneTargetOnly):
    listRows = _fbaBuildSyntheticLoopStatus().splitlines(keepends=True)
    baStatus = b"".join(baRow for baRow in listRows if baRow.startswith((b"Checking harness ", b"Running with ")))
    if bOneTargetOnly:
        baStatus += next(baRow for baRow in listRows if baRow.startswith(b"Unwinding loop "))
    with pytest.raises(checkJournalTransitionProof.JournalProofError, match="All four targeted"):
        checkJournalTransitionProof.fdictReadProof(_fdictBuildSyntheticExport(), _fdictBuildSyntheticCapture(),
            "baseline", baStatus, S_SYNTHETIC_RUSTC)


@pytest.mark.parametrize("sPoison", ["wrong-id", "wrong-type", "wrong-source", "wrong-cut", "wrong-max", "unwind-at-cut", "past-cut", "malformed-target-status"])
def test_four_loop_override_cannot_claim_a_changed_or_unapplied_bound(sPoison):
    sStatus = _fbaBuildSyntheticLoopStatus(True).decode("utf-8")
    sIdentifier = TA_SYNTHETIC_LOOP_ROWS[0][0]
    sFunction = TA_SYNTHETIC_LOOP_ROWS[0][2]
    if sPoison == "wrong-id":
        sStatus = sStatus.replace(sIdentifier, "changed_compiler_symbol.0")
    elif sPoison == "wrong-type":
        sStatus = sStatus.replace(sFunction, "unrelated_type")
    elif sPoison == "wrong-source":
        sStatus = sStatus.replace("line 343", "line 344", 1)
    elif sPoison == "wrong-cut":
        sStatus = sStatus.replace("iteration 3", "iteration 2", 1)
    elif sPoison == "wrong-max":
        sStatus = sStatus.replace("iteration 3", "iteration 3 (16 max)", 1)
    elif sPoison == "unwind-at-cut":
        sStatus = sStatus.replace("Not unwinding", "Unwinding", 1)
    elif sPoison == "past-cut":
        sStatus = sStatus.replace("iteration 3", "iteration 16", 1)
    else:
        sStatus = sStatus.replace("column 1", "unknown-column", 1)
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadLoopBoundEvidence(sStatus.encode("utf-8"), b"")


def test_insufficient_four_loop_bound_never_turns_unwinding_failure_into_proof():
    dictExport = _fdictBuildSyntheticExport()
    dictExport["verification_results"]["results"][0]["checks"][0].update(
        status="Failure", category="unwind", description="unwinding assertion loop 0")
    _fnRecountSyntheticProperties(dictExport)
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(),
            "baseline", _fbaBuildSyntheticLoopStatus(True), S_SYNTHETIC_RUSTC)


def test_guard_mutant_retains_default_unwind_without_claiming_loop_cut_observations():
    dictCapture = _fdictBuildSyntheticCapture()
    dictCapture["iExitCode"] = 1
    dictActual = checkJournalTransitionProof.fdictReadProof(_fdictBuildSyntheticMutant(),
        dictCapture, "mutant", _fbaBuildSyntheticPlayback(), S_SYNTHETIC_RUSTC)
    dictEvidence = dictActual["dictLoopUnwindEvidence"]
    assert dictEvidence["iConfiguredDefaultUnwind"] == 16 and dictEvidence["listLoops"] == []
    assert dictActual["bNamedGuardMutationKilled"] is True


@pytest.mark.parametrize("iMissing", range(4))
def test_every_current_source_target_must_be_observed(iMissing):
    listRows = _fbaBuildSyntheticLoopStatus().splitlines(keepends=True)
    sIdentifier = TA_SYNTHETIC_LOOP_ROWS[iMissing][0]
    listRows = [baRow for baRow in listRows if sIdentifier.encode() not in baRow]
    with pytest.raises(checkJournalTransitionProof.JournalProofError, match="All four targeted"):
        checkJournalTransitionProof.fdictReadProof(_fdictBuildSyntheticExport(), _fdictBuildSyntheticCapture(),
            "baseline", b"".join(listRows), S_SYNTHETIC_RUSTC)


def test_optional_reported_maximum_is_checked_and_not_invented_when_absent():
    baStatus = _fbaBuildSyntheticLoopStatus(True).replace(b"iteration 3 file", b"iteration 3 (3 max) file", 1)
    dictActual = checkJournalTransitionProof.fdictReadLoopBoundEvidence(baStatus, b"")
    assert [dictLoop["optionaliReportedMaximum"] for dictLoop in dictActual["listLoops"]] == [3, None, None, None]
    dictWithout = checkJournalTransitionProof.fdictReadLoopBoundEvidence(_fbaBuildSyntheticLoopStatus(), b"")
    assert all(dictLoop["optionaliReportedMaximum"] is None for dictLoop in dictWithout["listLoops"])



@pytest.mark.parametrize("iCase,sPoison", [(iCase, sPoison) for iCase in range(20)
    for sPoison in ("missing-cover", "unreachable-cover", "unsatisfied-cover")]
    + [(0, sPoison) for sPoison in ("missing-assertion", "unreachable-assertion", "failed-assertion")])
def test_quantified_comparison_requires_its_independent_wrong_final_control(iCase, sPoison):
    dictExport = _fdictBuildSyntheticExport()
    sDescription = ("cancel-case-" + str(iCase).zfill(2) + "-comparison-index-12-entered"
        if sPoison.endswith("cover") else "cancel-comparison-rejects-wrong-final-codepoint")
    dictControl = _fdictFindSyntheticCheck(dictExport, sDescription)
    if sPoison.startswith("missing"):
        dictExport["verification_results"]["results"][iCase % 4]["checks"].remove(dictControl)
    else:
        dictControl["status"] = {"unreachable-cover": "Unreachable", "unsatisfied-cover": "Unsatisfiable",
            "unreachable-assertion": "Unreachable", "failed-assertion": "Failure"}[sPoison]
    _fnRecountSyntheticProperties(dictExport)
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(),
            "baseline", _fbaBuildSyntheticLoopStatus(), S_SYNTHETIC_RUSTC)


def test_proof_index_is_unrestricted_and_never_added_to_mutant_inputs():
    pathProof = Path(__file__).resolve().parents[1] / "rust/vaibify-domain/src/operationJournal/journalProof.rs"
    sProof = pathProof.read_text(encoding="utf-8")
    listBodies = re.findall(r"fn fnCancelBaselineCase\d{2}\(\) \{\n(.*?)\n\}", sProof, re.DOTALL)
    sMutant = sProof.split("fn fnCancelCase00() {", 1)[1].split("\n}\n", 1)[0]
    assert len(listBodies) == 20
    for sBaseline in listBodies:
        assert re.findall(r"let (\w+): u8 = kani::any\(\);", sBaseline) == ["iCodepointIndex", "iFieldIndex"]
        assert sBaseline.count("kani::any()") == 2 and ": usize = kani::any();" not in sBaseline
        assert "usize::from(iCodepointIndex), usize::from(iFieldIndex)" in sBaseline
        assert 'kani::cover!(iCodepointIndex == 12, "cancel-comparison-index-12-entered");' in sBaseline
        assert re.findall(r'kani::cover!\(iFieldIndex == (\d+), "cancel-field-index-(\d+)-entered"\);', sBaseline) == [
            (str(iField), str(iField)) for iField in range(7)]
        assert "kani::assume" not in sBaseline
    sComparison = sProof.split("fn fbProofStringEquals<const B_QUANTIFIED: bool>(", 1)[1].split("fn fnRequireWholeProofRecord<", 1)[0]
    assert 'if B_QUANTIFIED {\n        kani::assert(baExpected.len() <= 256, "cancel-comparison-domain-complete");\n        return iCodepointIndex >= listActual.len()' in sComparison
    assert sComparison.index("if listActual.len() != baExpected.len()") < sComparison.index("if B_QUANTIFIED")
    assert "while iIndex < baExpected.len()" in sComparison
    assert sMutant.count("kani::any()") == 1
    assert re.findall(r"kani::assume\(([^;]+)\);", sMutant) == ["iCase == 0"]
    assert "fiProveCancelCase::<0, 0, false, false>(0, 0)" in sMutant
    assert "sDockerExecId" != "sDockerExecIX" and len("sDockerExecId") == len("sDockerExecIX") == 13
    assert "sDockerExecId"[:12] == "sDockerExecIX"[:12] and "sDockerExecId"[12] != "sDockerExecIX"[12]


@pytest.mark.parametrize("sVariant", ["baseline", "mutant"])
@pytest.mark.parametrize("jsonObjectBits", [16, 8, 13, 12.0, "12", True, None])
def test_object_encoding_requires_exact_integer_twelve_for_both_variants(sVariant, jsonObjectBits):
    dictExport = _fdictBuildSyntheticExport() if sVariant == "baseline" else _fdictBuildSyntheticMutant()
    dictExport["cbmc"][0]["configuration"]["object_bits"] = jsonObjectBits
    dictCapture = _fdictBuildSyntheticCapture()
    if sVariant == "mutant":
        dictCapture["iExitCode"] = 1
    baStdout = _fbaBuildSyntheticLoopStatus() if sVariant == "baseline" else _fbaBuildSyntheticPlayback()
    with pytest.raises(checkJournalTransitionProof.JournalProofError, match="Unexpected CBMC version/configuration"):
        checkJournalTransitionProof.fdictReadProof(dictExport, dictCapture, sVariant, baStdout, S_SYNTHETIC_RUSTC)


@pytest.mark.parametrize("sVariant", ["baseline", "mutant"])
def test_synthetic_backend_capacity_error_without_checks_never_earns_credit(sVariant):
    dictExport = _fdictBuildSyntheticExport() if sVariant == "baseline" else _fdictBuildSyntheticMutant()
    dictCapture = _fdictBuildSyntheticCapture()
    dictCapture["iExitCode"] = 1
    dictExport["verification_results"]["summary"].update(successful=0, failed=1)
    dictResult = dictExport["verification_results"]["results"][0]
    dictResult.update(status="Failure", checks=[])
    dictExport["property_details"][0]["property_details"] = {
        sKey: None for sKey in dictExport["property_details"][0]["property_details"]}
    dictExport["error_details"][0].update(has_errors=True, error_type="unknown_failure",
        failed_properties_type="None", exit_status="exit_code_6")
    baStdout = _fbaBuildSyntheticLoopStatus() if sVariant == "baseline" else _fbaBuildSyntheticPlayback()
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, dictCapture, sVariant, baStdout, S_SYNTHETIC_RUSTC)


@pytest.mark.parametrize("sVariant", ["baseline", "mutant"])
@pytest.mark.parametrize("sStream", ["stdout", "stderr"])
@pytest.mark.parametrize("sPoison", ["missing", "stale-sixteen", "wrong-offset", "duplicate", "contradictory", "default"])
def test_actual_encoding_header_must_match_twelve_fifty_two_once(sVariant, sStream, sPoison):
    dictExport = _fdictBuildSyntheticExport() if sVariant == "baseline" else _fdictBuildSyntheticMutant()
    dictCapture = _fdictBuildSyntheticCapture()
    dictCapture["iExitCode"] = 0 if sVariant == "baseline" else 1
    baBody = _fbaBuildSyntheticLoopStatus() if sVariant == "baseline" else _fbaBuildSyntheticPlayback()
    baBody = baBody.replace(BA_SYNTHETIC_ENCODING_HEADER, b"", 1)
    dictHeaders = {
        "missing": b"",
        "stale-sixteen": b"Running with 16 object bits, 48 offset bits (user-specified)\n",
        "wrong-offset": b"Running with 12 object bits, 48 offset bits (user-specified)\n",
        "duplicate": BA_SYNTHETIC_ENCODING_HEADER * 2,
        "contradictory": BA_SYNTHETIC_ENCODING_HEADER + b"Running with 16 object bits, 48 offset bits (user-specified)\n",
        "default": b"Running with 12 object bits, 52 offset bits (default)\n",
    }
    baStdout = baBody + (dictHeaders[sPoison] if sStream == "stdout" else b"")
    baStderr = dictHeaders[sPoison] if sStream == "stderr" else b""
    with pytest.raises(checkJournalTransitionProof.JournalProofError, match="actual CBMC object/offset encoding header"):
        checkJournalTransitionProof.fdictReadProof(dictExport, dictCapture, sVariant,
            baStdout, S_SYNTHETIC_RUSTC, baStderr=baStderr)


@pytest.mark.parametrize("sVariant", ["baseline", "mutant"])
def test_actual_encoding_header_can_be_observed_in_stderr(sVariant):
    dictExport = _fdictBuildSyntheticExport() if sVariant == "baseline" else _fdictBuildSyntheticMutant()
    dictCapture = _fdictBuildSyntheticCapture()
    dictCapture["iExitCode"] = 0 if sVariant == "baseline" else 1
    baBody = _fbaBuildSyntheticLoopStatus() if sVariant == "baseline" else _fbaBuildSyntheticPlayback()
    listRows = baBody.splitlines(keepends=True)
    baSections = b"".join(baRow for baRow in listRows if baRow.startswith((b"Checking harness ", b"Running with ")))
    baBody = b"".join(baRow for baRow in listRows if not baRow.startswith((b"Checking harness ", b"Running with ")))
    if sVariant == "baseline":
        baSections, baBody = _fbaBuildSyntheticLoopStatus(), b""
    dictActual = checkJournalTransitionProof.fdictReadProof(dictExport, dictCapture, sVariant,
        baBody, S_SYNTHETIC_RUSTC, baStderr=baSections)
    assert dictActual["sOutcome"] == "PASS"
    assert dictActual["dictEncodingEvidence"] == {"iObjectBits": 12, "iOffsetBits": 52,
        "listHarnesses": [{"sHarness": sHarness, "sStream": "stderr",
            "sObservedHeader": "Running with 12 object bits, 52 offset bits (user-specified)"}
            for sHarness in (SA_HARNESSES if sVariant == "baseline" else (S_MUTANT_HARNESS,))]}



@pytest.mark.parametrize("iCase", range(4))
@pytest.mark.parametrize("sPoison", ["missing", "duplicate", "wrong-identity", "shifted", "unattributed"])
def test_each_encoding_header_must_belong_to_its_actual_harness(iCase, sPoison):
    baRaw = _fbaBuildSyntheticLoopStatus()
    baSection = ("Checking harness " + SA_HARNESSES[iCase] + "...\n").encode()
    if sPoison == "missing":
        baRaw = baRaw.replace(baSection + BA_SYNTHETIC_ENCODING_HEADER, baSection, 1)
    elif sPoison == "duplicate":
        baRaw = baRaw.replace(baSection, baSection * 2, 1)
    elif sPoison == "wrong-identity":
        baRaw = baRaw.replace(baSection, b"Checking harness unrelated::fnOther...\n", 1)
    elif sPoison == "shifted":
        baRaw = baRaw.replace(baSection + BA_SYNTHETIC_ENCODING_HEADER,
            baSection + ("Checking harness " + SA_DIAGNOSTIC_HARNESSES[0] + "...\n").encode()
            + BA_SYNTHETIC_ENCODING_HEADER, 1)
    else:
        baRaw = BA_SYNTHETIC_ENCODING_HEADER + baRaw
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(_fdictBuildSyntheticExport(),
            _fdictBuildSyntheticCapture(), "baseline", baRaw, S_SYNTHETIC_RUSTC)



def test_complete_encoding_sections_may_arrive_in_a_different_harness_order():
    """Legacy diagnostic sections refuse; four complete current sections may be reordered."""
    baHistorical = b"".join(("Checking harness " + sHarness + "...\n").encode()
        + BA_SYNTHETIC_ENCODING_HEADER for sHarness in reversed(SA_DIAGNOSTIC_HARNESSES))
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(_fdictBuildSyntheticExport(),
            _fdictBuildSyntheticCapture(), "baseline", baHistorical, S_SYNTHETIC_RUSTC)
    dictActual = checkJournalTransitionProof.fdictReadProof(_fdictBuildSyntheticExport(),
        _fdictBuildSyntheticCapture(), "baseline", _fbaBuildSyntheticLoopStatus(iaGroups=(3, 2, 1, 0)), S_SYNTHETIC_RUSTC)
    assert [dictRow["sHarness"] for dictRow in dictActual["dictEncodingEvidence"]["listHarnesses"]] == list(SA_HARNESSES)


def test_unordered_cross_stream_header_cannot_be_assigned_to_a_harness():
    baRaw = _fbaBuildSyntheticLoopStatus()
    baRaw = baRaw.replace(BA_SYNTHETIC_ENCODING_HEADER, b"", 1)
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(_fdictBuildSyntheticExport(),
            _fdictBuildSyntheticCapture(), "baseline", baRaw, S_SYNTHETIC_RUSTC,
            baStderr=BA_SYNTHETIC_ENCODING_HEADER)



@pytest.mark.parametrize("iCase", range(20))
@pytest.mark.parametrize("iField", range(7))
@pytest.mark.parametrize("sPoison", ["missing", "unreachable", "unsatisfiable", "solver-error", "unknown", "wrong-label", "wrong-source", "duplicate"])
def test_every_unrestricted_field_selector_requires_its_own_reachable_cover(iCase, iField, sPoison):
    dictExport = _fdictBuildSyntheticExport()
    listChecks = dictExport["verification_results"]["results"][iCase % 4]["checks"]
    dictCover = _fdictFindSyntheticCheck(dictExport,
        "cancel-case-" + str(iCase).zfill(2) + "-field-index-" + str(iField) + "-entered")
    if sPoison == "missing":
        listChecks.remove(dictCover)
    elif sPoison == "duplicate":
        listChecks.append({**copy.deepcopy(dictCover), "id": 999})
    elif sPoison == "wrong-label":
        dictCover["description"] = "cancel-case-" + str(iCase).zfill(2) + "-field-index-7-entered"
    elif sPoison == "wrong-source":
        dictCover["location"]["file"] = "different.rs"
    else:
        dictCover["status"] = {"unreachable": "Unreachable", "unsatisfiable": "Unsatisfiable",
            "solver-error": "Error", "unknown": "Unknown"}[sPoison]
    _fnRecountSyntheticProperties(dictExport)
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(),
            "baseline", _fbaBuildSyntheticLoopStatus(), S_SYNTHETIC_RUSTC)


@pytest.mark.parametrize("sVariant", ["baseline", "mutant"])
def test_named_predicates_never_accept_the_kani_runtime_message_placeholder(sVariant):
    dictExport = _fdictBuildSyntheticExport() if sVariant == "baseline" else _fdictBuildSyntheticMutant()
    dictCapture = _fdictBuildSyntheticCapture()
    baStdout = _fbaBuildSyntheticLoopStatus() if sVariant == "baseline" else _fbaBuildSyntheticPlayback()
    if sVariant == "mutant":
        dictCapture["iExitCode"] = 1
    for dictCheck in dictExport["verification_results"]["results"][0]["checks"]:
        if dictCheck["description"] == ("cancel-preserves-operation-identity" if sVariant == "baseline" else "cancel-requires-in-flight"):
            dictCheck["description"] = "This is a placeholder message; Kani doesn't support message formatted at runtime"
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, dictCapture, sVariant, baStdout, S_SYNTHETIC_RUSTC)


def test_fixed_proof_specializes_layout_and_comparison_without_replacing_the_actual_transition():
    pathProof = Path(__file__).resolve().parents[1] / "rust/vaibify-domain/src/operationJournal/journalProof.rs"
    sProof = pathProof.read_text(encoding="utf-8")
    assert "assert!(" not in sProof and "core::mem::forget" not in sProof and "ManuallyDrop" not in sProof
    sStateSelector = sProof.split("fn frecordChooseProofState(iState: u8) -> RecordState {", 1)[1].split("fn fjournalBuildProofJournal(", 1)[0]
    assert re.findall(r"([0-9]+) => RecordState::(\w+)", sStateSelector) == [
        ("0", "Prepared"), ("1", "InFlight"), ("2", "CancelRequested")]
    assert "_ => RecordState::NeedsReconciliation," in sStateSelector
    assert "        recordState,\n" in sProof and "recordState: frecordChooseProofState(I_STATE)," not in sProof
    sExpectedFields = sProof.split("let listExpectedFields = [", 1)[1].split("];", 1)[0]
    assert re.findall(r'"([^"\n]+)"', sExpectedFields) == [
        "sState", "sKind", "sTarget", "sPreparedIso", "sInFlightIso", "sDockerExecId", "iHolderPid"]
    assert 'kani::assert(recordOperation.flistBorrowFieldNames().len() == 7, "cancel-preserves-whole-field-set");' in sProof
    assert 'kani::assert(listExpectedFields.len() <= 256, "cancel-field-domain-complete");' in sProof
    _fnRequireLiteralFieldDispatchContract(sProof)
    assert "for (iIndex, sField) in listExpectedFields.iter().enumerate()" in sProof
    assert "if recordState == RecordState::InFlight {" in sProof
    assert "if B_QUANTIFIED && iCodepointIndex == 12 {" in sProof
    assert 'journalOriginal.flistBorrowOperations()[0].flistBorrowFieldNames()[5],' in sProof
    assert '"sDockerExecIX", iCodepointIndex,' in sProof
    assert sProof.count("journalOriginal.frecordApplyPureTransition(") == 1
    assert "&sOperationId, PureJournalTransition::RequestCancel," in sProof
    assert sProof.count("&journalOriginal, recordState, recordSiblingState, bIncludeSibling, iCodepointIndex, iFieldIndex,") == 1
    assert sProof.index("&journalOriginal, recordState, recordSiblingState, bIncludeSibling, iCodepointIndex, iFieldIndex,") > sProof.index(
        "let resultDecision = journalOriginal.frecordApplyPureTransition(")
    assert "&recordNext.journalNext, RecordState::CancelRequested, recordSiblingState, bIncludeSibling, iCodepointIndex, iFieldIndex," in sProof
    assert "alloc::vec![frecordBuildProofRecord::<false>(recordState), frecordBuildProofRecord::<true>(recordSiblingState)]" in _fsRestoreSelectedRecordConstruction(sProof)
    assert sProof.count("listOperations.push(") == 2
    assert sProof.count("alloc::vec::Vec::with_capacity(2)") == 1



def _ftBuildRealModelRetentionFiles(tmp_path, iCase=0):
    pathRoot = tmp_path.resolve()
    pathTarget = pathRoot / "model-target"
    pathModels = pathTarget / "observed-layout" / "objects"
    pathModels.mkdir(parents=True)
    pathCopy = pathRoot / "source-copy"
    pathCopy.mkdir()
    pathEvidence = pathRoot / "evidence"
    pathEvidence.mkdir(mode=0o700)
    pathModel = pathModels / "shared.basename.out"
    pathPrelink = pathModels / "shared.basename.symtab.out"
    pathMetadata = pathModels / "domain.kani-metadata.json"
    pathModel.write_bytes(b"opaque instrumented model fixture; not an executed GOTO model")
    pathPrelink.write_bytes(b"opaque prelink type fixture; not an executed GOTO model")
    dictMetadata = {"crate_name": "vaibify_domain", "proof_harnesses": [{
        "pretty_name": SA_HARNESSES[iCase], "mangled_name": "symbol_without_filename_assumption",
        "goto_file": str(pathPrelink)}]}
    pathMetadata.write_text(json.dumps(dictMetadata), encoding="utf-8")
    baStdout = ("Checking harness " + SA_HARNESSES[iCase] + "...\nReading GOTO program from file "
        + str(pathModel) + "\nSolver ran out of memory during propositional reduction.\nChecking harness "
        + SA_DIAGNOSTIC_HARNESSES[0] + "...\nReading GOTO program from file /unrelated/unstarted-model.out\n").encode()
    pathStdout = pathEvidence / "baseline.stdout.bin"
    pathStdout.write_bytes(baStdout)
    dictCapture = {"sCwd": str(pathCopy), "bDirectChildReaped": True, "bOwnedProcessGroupAbsent": True,
        "saCleanupErrors": [], "iExitCode": -15, "bTimedOut": True, "sCaptureError": "synthetic settled timeout",
        "dictStdoutPin": {"sPath": str(pathStdout), "iBytes": len(baStdout), "sSha256": hashlib.sha256(baStdout).hexdigest()}}
    (pathEvidence / "baseline.capture.json").write_text(json.dumps(dictCapture), encoding="utf-8")
    for sName in ("source-before.json", "actual-proof-tools.json", "journalProof.rs"):
        (pathEvidence / sName).write_bytes(b"synthetic retention provenance, never an actual proof receipt")
    return pathTarget, pathCopy, pathEvidence, dictCapture, pathModel, pathPrelink, pathMetadata


def test_model_retention_uses_actual_first_harness_and_tagged_prelink_conversion(tmp_path):
    pathTarget, pathCopy, pathEvidence, dictCapture, pathModel, pathPrelink, pathMetadata = _ftBuildRealModelRetentionFiles(tmp_path)
    dictActual = checkJournalTransitionProof.fdictRetainBaselineModel(pathTarget, pathCopy, pathEvidence, dictCapture, "INCONCLUSIVE")
    assert dictActual["sState"] == "CORE_MODEL_DATA_RETAINED" and dictActual["bManifestWritten"] is True
    assert dictActual["bProofCredit"] is False and dictActual["bRuntimeSsaCaptured"] is False
    assert dictActual["bMetadataIdentityVerified"] is True and dictActual["sMetadataState"] == "VERIFIED_UNIQUE_JOIN"
    assert dictActual["dictSelection"]["sHarness"] == SA_HARNESSES[0]
    assert dictActual["dictSelection"]["sPrelinkPath"] == str(pathPrelink) != str(pathModel)
    assert "fnCancelBaselineCase" not in pathModel.name
    assert len(dictActual["listFiles"]) == 7
    assert [dictFile["sState"] for dictFile in dictActual["listFiles"]] == ["RETAINED"] * 3 + ["MISSING"] * 4
    pathData = pathEvidence / "baseline.model-data"
    assert stat.S_IMODE(pathData.stat().st_mode) == 0o700
    for iIndex, pathOriginal in enumerate((pathModel, pathPrelink, pathMetadata)):
        pathSaved = pathData / (str(iIndex).zfill(3) + ".bin")
        assert pathSaved.read_bytes() == pathOriginal.read_bytes()
        assert stat.S_IMODE(pathSaved.stat().st_mode) == 0o600
    assert {pathEntry.name for pathEntry in pathData.iterdir()} == {"000.bin", "001.bin", "002.bin", "manifest.json"}
    dictManifest = json.loads((pathData / "manifest.json").read_text(encoding="utf-8"))
    assert dictManifest["sState"] == "CORE_MODEL_DATA_RETAINED" and dictManifest["bProofCredit"] is False
    assert sum(pathEntry.stat().st_size for pathEntry in pathData.iterdir()) <= 67108864


def test_model_retention_copies_existing_optional_maps_without_generating_them(tmp_path):
    pathTarget, pathCopy, pathEvidence, dictCapture, _, pathPrelink, _ = _ftBuildRealModelRetentionFiles(tmp_path)
    for sSuffix in ("symtab.json", "type_map.json", "pretty_name_map.json", "restrictions.json"):
        pathPrelink.with_suffix("").with_suffix("." + sSuffix).write_text('{"opaque":"fixture"}', encoding="utf-8")
    dictActual = checkJournalTransitionProof.fdictRetainBaselineModel(pathTarget, pathCopy, pathEvidence, dictCapture, "FAIL")
    assert dictActual["sState"] == "CORE_MODEL_DATA_RETAINED"
    assert [dictFile["sState"] for dictFile in dictActual["listFiles"]] == ["RETAINED"] * 7
    assert len(list((pathEvidence / "baseline.model-data").iterdir())) == 8


def test_model_metadata_may_be_an_ancestor_and_relative_to_capture_working_directory(tmp_path):
    pathTarget, _, pathEvidence, dictCapture, _, pathPrelink, pathMetadata = _ftBuildRealModelRetentionFiles(tmp_path)
    pathCopy = tmp_path.resolve()
    dictCapture["sCwd"] = str(pathCopy)
    (pathEvidence / "baseline.capture.json").write_text(json.dumps(dictCapture), encoding="utf-8")
    dictMetadata = json.loads(pathMetadata.read_text(encoding="utf-8"))
    dictMetadata["proof_harnesses"][0]["goto_file"] = str(pathPrelink.relative_to(pathCopy))
    pathMetadata.unlink()
    (pathTarget / "actual.kani-metadata.json").write_text(json.dumps(dictMetadata), encoding="utf-8")
    dictActual = checkJournalTransitionProof.fdictRetainBaselineModel(pathTarget, pathCopy, pathEvidence, dictCapture, "INCONCLUSIVE")
    assert dictActual["sState"] == "CORE_MODEL_DATA_RETAINED"
    assert dictActual["dictSelection"]["sPrelinkPath"] == str(pathPrelink)


@pytest.mark.parametrize("sPoison", ["direct-child", "group", "cleanup", "proved"])
def test_model_retention_does_nothing_without_settled_nonpass(tmp_path, sPoison):
    pathTarget, pathCopy, pathEvidence, dictCapture, _, _, _ = _ftBuildRealModelRetentionFiles(tmp_path)
    sOutcome = "INCONCLUSIVE"
    if sPoison == "direct-child":
        dictCapture["bDirectChildReaped"] = False
    elif sPoison == "group":
        dictCapture["bOwnedProcessGroupAbsent"] = False
    elif sPoison == "cleanup":
        dictCapture["saCleanupErrors"] = ["unresolved cleanup"]
    else:
        sOutcome = "PASS"
    dictActual = checkJournalTransitionProof.fdictRetainBaselineModel(pathTarget, pathCopy, pathEvidence, dictCapture, sOutcome)
    assert dictActual["sState"] == "MODEL_DATA_NOT_RETAINED" and dictActual["bProofCredit"] is False
    assert not (pathEvidence / "baseline.model-data").exists()


@pytest.mark.parametrize("sPoison", ["wrong-goto", "instrumented-as-prelink", "duplicate-row", "duplicate-metadata", "missing-metadata", "changed-stdout"])
def test_model_retention_refuses_unattributed_or_ambiguous_input(tmp_path, sPoison):
    pathTarget, pathCopy, pathEvidence, dictCapture, pathModel, _, pathMetadata = _ftBuildRealModelRetentionFiles(tmp_path)
    dictMetadata = json.loads(pathMetadata.read_text(encoding="utf-8"))
    if sPoison == "wrong-goto":
        dictMetadata["proof_harnesses"][0]["goto_file"] = str(pathModel.parent / "different.symtab.out")
    elif sPoison == "instrumented-as-prelink":
        dictMetadata["proof_harnesses"][0]["goto_file"] = str(pathModel)
    elif sPoison == "duplicate-row":
        dictMetadata["proof_harnesses"].append(dict(dictMetadata["proof_harnesses"][0]))
    pathMetadata.write_text(json.dumps(dictMetadata), encoding="utf-8")
    if sPoison == "duplicate-metadata":
        (pathTarget / "duplicate.kani-metadata.json").write_bytes(pathMetadata.read_bytes())
    elif sPoison == "missing-metadata":
        pathMetadata.unlink()
    elif sPoison == "changed-stdout":
        (pathEvidence / "baseline.stdout.bin").write_bytes(b"changed actual capture bytes")
    dictActual = checkJournalTransitionProof.fdictRetainBaselineModel(pathTarget, pathCopy, pathEvidence, dictCapture, "INCONCLUSIVE")
    assert dictActual["bManifestWritten"] is True and dictActual["bProofCredit"] is False
    pathData = pathEvidence / "baseline.model-data"
    if sPoison == "changed-stdout":
        assert dictActual["sState"] == "MODEL_DATA_NOT_RETAINED" and dictActual["listFiles"] == []
        assert {pathEntry.name for pathEntry in pathData.iterdir()} == {"manifest.json"}
    else:
        assert dictActual["sState"] == "PARTIAL_MODEL_DATA" and dictActual["bMetadataIdentityVerified"] is False
        assert dictActual["sMetadataState"] == "UNRESOLVED" and dictActual["sMetadataFailureReason"]
        assert [dictFile["sRole"] for dictFile in dictActual["listFiles"]] == ["instrumented-cbmc-input"]
        assert dictActual["listFiles"][0]["sState"] == "RETAINED"
        assert (pathData / "000.bin").read_bytes() == pathModel.read_bytes()
        assert {pathEntry.name for pathEntry in pathData.iterdir()} == {"000.bin", "manifest.json"}
        dictManifest = json.loads((pathData / "manifest.json").read_text(encoding="utf-8"))
        assert dictManifest["sMetadataFailureReason"] == dictActual["sMetadataFailureReason"]
        assert dictManifest["bMetadataIdentityVerified"] is False and dictManifest["bProofCredit"] is False


@pytest.mark.parametrize("sPoison", ["escape", "parent-symlink", "symlink", "hardlink", "directory", "fifo", "oversize"])
def test_model_data_reader_refuses_real_filesystem_boundary_faults(tmp_path, sPoison):
    pathRoot = tmp_path.resolve() / "confined"
    pathRoot.mkdir()
    pathFile = pathRoot / "input.bin"
    pathFile.write_bytes(b"unchanged model bytes")
    if sPoison == "escape":
        pathFile = tmp_path.resolve() / "outside.bin"
        pathFile.write_bytes(b"outside bytes")
    elif sPoison == "parent-symlink":
        pathOutside = tmp_path.resolve() / "outside"
        pathOutside.mkdir()
        (pathOutside / "input.bin").write_bytes(b"outside bytes")
        (pathRoot / "redirect").symlink_to(pathOutside, target_is_directory=True)
        pathFile = pathRoot / "redirect" / "input.bin"
    elif sPoison == "symlink":
        pathFile.unlink()
        pathFile.symlink_to(tmp_path.resolve() / "not-opened")
    elif sPoison == "hardlink":
        os.link(pathFile, tmp_path.resolve() / "second-link")
    elif sPoison in ("directory", "fifo"):
        pathFile.unlink()
        pathFile.mkdir() if sPoison == "directory" else os.mkfifo(pathFile)
    with pytest.raises((checkJournalTransitionProof.JournalProofError, OSError, OverflowError)):
        checkJournalTransitionProof.ftReadModelData(pathFile, pathRoot, 1 if sPoison == "oversize" else 4096)


def test_model_data_reader_detects_a_real_file_change_before_named_recheck(tmp_path, monkeypatch):
    pathRoot = tmp_path.resolve()
    pathFile = pathRoot / "changing.bin"
    pathFile.write_bytes(b"before")
    frecordOriginalStat = checkJournalTransitionProof.os.stat
    def frecordStatAfterMutation(sPath, *args, **kwargs):
        if sPath == pathFile.name and kwargs.get("dir_fd") is not None:
            pathFile.write_bytes(b"different bytes after descriptor read")
        return frecordOriginalStat(sPath, *args, **kwargs)
    monkeypatch.setattr(checkJournalTransitionProof.os, "stat", frecordStatAfterMutation)
    with pytest.raises(checkJournalTransitionProof.JournalProofError, match="changed during"):
        checkJournalTransitionProof.ftReadModelData(pathFile, pathRoot, 4096)
    assert pathFile.read_bytes() == b"different bytes after descriptor read"


def test_model_retention_keeps_a_manifest_when_a_core_file_is_missing(tmp_path):
    pathTarget, pathCopy, pathEvidence, dictCapture, _, pathPrelink, _ = _ftBuildRealModelRetentionFiles(tmp_path)
    pathPrelink.unlink()
    dictActual = checkJournalTransitionProof.fdictRetainBaselineModel(pathTarget, pathCopy, pathEvidence, dictCapture, "INCONCLUSIVE")
    assert dictActual["sState"] == "PARTIAL_MODEL_DATA" and dictActual["bManifestWritten"] is True
    assert [dictFile["sState"] for dictFile in dictActual["listFiles"][:3]] == ["RETAINED", "MISSING", "RETAINED"]


@pytest.mark.parametrize("sLimit", ["individual", "aggregate"])
def test_model_retention_limits_real_bytes_and_records_oversize(tmp_path, monkeypatch, sLimit):
    pathTarget, pathCopy, pathEvidence, dictCapture, pathModel, pathPrelink, pathMetadata = _ftBuildRealModelRetentionFiles(tmp_path)
    if sLimit == "individual":
        monkeypatch.setattr(checkJournalTransitionProof, "I_MAXIMUM_MODEL_FILE_BYTES", 32768)
        pathModel.write_bytes(b"x" * 32769)
    else:
        iCoreBytes = sum(pathFile.stat().st_size for pathFile in (pathModel, pathPrelink, pathMetadata))
        monkeypatch.setattr(checkJournalTransitionProof, "I_MAXIMUM_MODEL_BUNDLE_BYTES",
            checkJournalTransitionProof.I_MAXIMUM_MODEL_MANIFEST_BYTES + iCoreBytes - 1)
    dictActual = checkJournalTransitionProof.fdictRetainBaselineModel(pathTarget, pathCopy, pathEvidence, dictCapture, "INCONCLUSIVE")
    assert dictActual["sState"] == "PARTIAL_MODEL_DATA" and dictActual["bManifestWritten"] is True
    assert any(dictFile["sState"] == "OVERSIZE" for dictFile in dictActual["listFiles"])
    assert sum(pathEntry.stat().st_size for pathEntry in (pathEvidence / "baseline.model-data").iterdir()) <= checkJournalTransitionProof.I_MAXIMUM_MODEL_BUNDLE_BYTES


def test_model_retention_preserves_actual_partial_output_and_its_manifest(tmp_path, monkeypatch):
    pathTarget, pathCopy, pathEvidence, dictCapture, _, _, _ = _ftBuildRealModelRetentionFiles(tmp_path)
    fdictOriginalWrite = checkJournalTransitionProof.fdictWriteModelData
    def fdictWriteThenFail(pathDirectory, iDirectory, sName, baContent):
        if sName == "001.bin":
            iOutput = os.open(sName, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=iDirectory)
            try:
                os.write(iOutput, baContent[:5])
            finally:
                os.close(iOutput)
            raise OSError("injected failure after a real partial write")
        return fdictOriginalWrite(pathDirectory, iDirectory, sName, baContent)
    monkeypatch.setattr(checkJournalTransitionProof, "fdictWriteModelData", fdictWriteThenFail)
    dictActual = checkJournalTransitionProof.fdictRetainBaselineModel(pathTarget, pathCopy, pathEvidence, dictCapture, "INCONCLUSIVE")
    assert dictActual["sState"] == "PARTIAL_MODEL_DATA" and dictActual["bManifestWritten"] is True
    assert dictActual["listFiles"][1]["sState"] == "REFUSED_OR_COPY_ERROR"
    assert dictActual["listFiles"][1]["bWriteAttempted"] is True
    assert (pathEvidence / "baseline.model-data" / "001.bin").stat().st_size == 5
    dictManifest = json.loads((pathEvidence / "baseline.model-data" / "manifest.json").read_text(encoding="utf-8"))
    assert dictManifest["listFiles"][1]["bWriteAttempted"] is True and dictManifest["bProofCredit"] is False


def test_model_retention_never_reuses_an_occupied_destination(tmp_path):
    pathTarget, pathCopy, pathEvidence, dictCapture, _, _, _ = _ftBuildRealModelRetentionFiles(tmp_path)
    pathData = pathEvidence / "baseline.model-data"
    pathData.mkdir(mode=0o700)
    (pathData / "manifest.json").write_bytes(b"occupied original receipt")
    dictActual = checkJournalTransitionProof.fdictRetainBaselineModel(pathTarget, pathCopy, pathEvidence, dictCapture, "INCONCLUSIVE")
    assert dictActual["sState"] == "MODEL_DATA_NOT_RETAINED" and dictActual["bManifestWritten"] is False
    assert (pathData / "manifest.json").read_bytes() == b"occupied original receipt"
    assert len(list(pathData.iterdir())) == 1


@pytest.mark.parametrize("sVariant", ["baseline", "mutant"])
def test_absent_export_never_becomes_proof_through_diagnostic_retention(tmp_path, monkeypatch, sVariant):
    pathTarget, pathCopy, pathEvidence, dictCapture, _, _, _ = _ftBuildRealModelRetentionFiles(tmp_path)
    def fdictCaptureWithoutChild(*args, **kwargs):
        (pathEvidence / (sVariant + ".child-address-space.json")).write_text(json.dumps({
            "sResource": "RLIMIT_AS", "iConfiguredCapBytes": 12884901888, "listInheritedLimits": [-1, -1],
            "listAppliedLimits": [12884901888, 12884901888], "bMemoryUsageMeasured": False,
            "sScope": "Per-process virtual address space inherited by descendants; not aggregate job memory or RSS"}), encoding="utf-8")
        return dictCapture
    monkeypatch.setattr(checkJournalTransitionProof, "fdictCapture", fdictCaptureWithoutChild)
    monkeypatch.setattr(checkJournalTransitionProof.subprocess, "Popen", lambda *args, **kwargs: pytest.fail("No child invocation permitted by this retention control"))
    dictActual = checkJournalTransitionProof.fdictRunVariant(tmp_path / "unused-tool", pathCopy, pathTarget,
        pathEvidence, sVariant, {"sExpectedRustcVersion": S_SYNTHETIC_RUSTC})
    assert dictActual["sOutcome"] == "INCONCLUSIVE"
    assert dictActual["bFiniteBaselineProved"] is False and dictActual["bNamedGuardMutationKilled"] is False
    assert ("dictModelData" in dictActual) is (sVariant == "baseline")
    if sVariant == "baseline":
        assert dictActual["dictModelData"]["sState"] == "CORE_MODEL_DATA_RETAINED"
    else:
        assert not (pathEvidence / "baseline.model-data").exists()


def test_model_retention_cannot_substitute_its_payload_for_a_missing_proof(tmp_path, monkeypatch):
    pathTarget, pathCopy, pathEvidence, dictCapture, _, _, _ = _ftBuildRealModelRetentionFiles(tmp_path)
    def fdictCaptureWithoutChild(*args, **kwargs):
        return dictCapture
    monkeypatch.setattr(checkJournalTransitionProof, "fdictCapture", fdictCaptureWithoutChild)
    monkeypatch.setattr(checkJournalTransitionProof, "fdictRetainBaselineModel", lambda *args: {
        "sOutcome": "PASS", "bFiniteBaselineProved": True, "bNamedGuardMutationKilled": True})
    dictActual = checkJournalTransitionProof.fdictRunVariant(tmp_path / "unused-tool", pathCopy, pathTarget,
        pathEvidence, "baseline", {"sExpectedRustcVersion": S_SYNTHETIC_RUSTC})
    assert dictActual["sOutcome"] == "INCONCLUSIVE"
    assert dictActual["bFiniteBaselineProved"] is False and dictActual["bNamedGuardMutationKilled"] is False
    assert dictActual["dictModelData"]["sOutcome"] == "PASS"





def test_successful_complete_baseline_does_not_enter_diagnostic_retention(tmp_path, monkeypatch):
    pathTarget, pathCopy, pathEvidence, _, _, _, _ = _ftBuildRealModelRetentionFiles(tmp_path)
    def fdictCaptureWithCompleteSyntheticExport(*args, **kwargs):
        (pathEvidence / "baseline.child-address-space.json").write_text(json.dumps({
            "sResource": "RLIMIT_AS", "iConfiguredCapBytes": 12884901888, "listInheritedLimits": [-1, -1],
            "listAppliedLimits": [12884901888, 12884901888], "bMemoryUsageMeasured": False,
            "sScope": "Per-process virtual address space inherited by descendants; not aggregate job memory or RSS"}), encoding="utf-8")
        (pathEvidence / "baseline.kani.json").write_text(json.dumps(_fdictBuildSyntheticExport()), encoding="utf-8")
        (pathEvidence / "baseline.stdout.bin").write_bytes(_fbaBuildSyntheticLoopStatus())
        (pathEvidence / "baseline.stderr.bin").write_bytes(b"")
        return {**_fdictBuildSyntheticCapture(),
            "dictStdoutPin": checkJournalTransitionProof.fdictPin(pathEvidence / "baseline.stdout.bin"),
            "dictStderrPin": checkJournalTransitionProof.fdictPin(pathEvidence / "baseline.stderr.bin")}
    monkeypatch.setattr(checkJournalTransitionProof, "fdictCapture", fdictCaptureWithCompleteSyntheticExport)
    monkeypatch.setattr(checkJournalTransitionProof, "fdictRetainBaselineModel",
        lambda *args: pytest.fail("A completed successful baseline must not collect failure diagnostics"))
    dictActual = checkJournalTransitionProof.fdictRunVariant(tmp_path / "unused-tool", pathCopy, pathTarget,
        pathEvidence, "baseline", {"sExpectedRustcVersion": S_SYNTHETIC_RUSTC})
    assert dictActual["sOutcome"] == "PASS" and dictActual["bFiniteBaselineProved"] is True
    assert "dictModelData" not in dictActual and not (pathEvidence / "baseline.model-data").exists()


def test_model_metadata_discovery_is_bounded_without_guessing_cargo_layout(tmp_path, monkeypatch):
    pathTarget, pathCopy, pathEvidence, dictCapture, _, _, _ = _ftBuildRealModelRetentionFiles(tmp_path)
    monkeypatch.setattr(checkJournalTransitionProof, "I_MAXIMUM_MODEL_DIRECTORY_ENTRIES", 1)
    dictActual = checkJournalTransitionProof.fdictRetainBaselineModel(pathTarget, pathCopy, pathEvidence, dictCapture, "INCONCLUSIVE")
    assert dictActual["sState"] == "PARTIAL_MODEL_DATA" and dictActual["bManifestWritten"] is True
    assert "finite entry bound" in dictActual["sMetadataFailureReason"]
    assert dictActual["sMetadataState"] == "UNRESOLVED" and dictActual["bMetadataIdentityVerified"] is False
    assert dictActual["listFiles"][0]["sState"] == "RETAINED"


@pytest.mark.parametrize("sName", ["../escape.bin", "nested/000.bin", "000.bin"])
def test_private_model_writer_refuses_components_and_existing_names(tmp_path, sName):
    pathData = tmp_path.resolve() / "data"
    pathData.mkdir(mode=0o700)
    (pathData / "000.bin").write_bytes(b"keep original")
    iDirectory = os.open(pathData, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        with pytest.raises((checkJournalTransitionProof.JournalProofError, OSError)):
            checkJournalTransitionProof.fdictWriteModelData(pathData, iDirectory, sName, b"replacement")
    finally:
        os.close(iDirectory)
    assert (pathData / "000.bin").read_bytes() == b"keep original"
    assert not (tmp_path / "escape.bin").exists()


def test_builtin_loop_accepts_the_observed_columnless_grammar_without_inventing_a_cut():
    baObserved = b"Unwinding loop memcmp.0 iteration 1 file <builtin-library-memcmp> line 25 function memcmp thread 0\n"
    baOther = b"".join(baLine for baLine in _fbaBuildSyntheticLoopStatus().splitlines(keepends=True)
        if b"memcmp.0" not in baLine)
    dictActual = checkJournalTransitionProof.fdictReadLoopBoundEvidence(baOther + baObserved + baObserved, b"")
    dictBuiltin = next(dictLoop for dictLoop in dictActual["listLoops"] if dictLoop["sLoopId"] == "memcmp.0")
    assert dictBuiltin["iConfiguredBound"] == 5 and dictBuiltin["iObservedStatusRows"] == 2
    assert dictBuiltin["iMaximumObservedIteration"] == 1 and dictBuiltin["optionaliReportedMaximum"] is None
    assert dictBuiltin["sColumnPolicy"] == "ABSENT" and dictBuiltin["bEffectiveCutObserved"] is False
    assert dictBuiltin["sObservation"] == "TARGET_OBSERVED_NO_CUT"


@pytest.mark.parametrize("sPoison", ["wrong-id", "wrong-function", "wrong-source", "prefixed-source", "wrong-line", "column-present", "malformed-column", "wrong-bound", "zero-iteration", "past-bound", "unwind-at-bound", "old-cut"])
def test_builtin_loop_profile_refuses_mismatched_identity_location_and_bound(sPoison):
    baOther = b"".join(baLine for baLine in _fbaBuildSyntheticLoopStatus().splitlines(keepends=True)
        if b"memcmp.0" not in baLine)
    sBuiltin = "Unwinding loop memcmp.0 iteration 1 file <builtin-library-memcmp> line 25 function memcmp thread 0\n"
    if sPoison == "wrong-id":
        sBuiltin = sBuiltin.replace("memcmp.0", "memcmp.1")
    elif sPoison == "wrong-function":
        sBuiltin = sBuiltin.replace("function memcmp", "function another")
    elif sPoison == "wrong-source":
        sBuiltin = sBuiltin.replace("<builtin-library-memcmp>", "<builtin-library-memcpy>")
    elif sPoison == "prefixed-source":
        sBuiltin = sBuiltin.replace("<builtin-library-memcmp>", "/unrelated/<builtin-library-memcmp>")
    elif sPoison == "wrong-line":
        sBuiltin = sBuiltin.replace("line 25", "line 26")
    elif sPoison == "column-present":
        sBuiltin = sBuiltin.replace("line 25", "line 25 column 1")
    elif sPoison == "malformed-column":
        sBuiltin = sBuiltin.replace("line 25", "line 25 column unknown")
    elif sPoison == "wrong-bound":
        sBuiltin = sBuiltin.replace("iteration 1", "iteration 1 (16 max)")
    elif sPoison == "zero-iteration":
        sBuiltin = sBuiltin.replace("iteration 1", "iteration 0")
    elif sPoison == "past-bound":
        sBuiltin = sBuiltin.replace("iteration 1", "iteration 6")
    elif sPoison == "unwind-at-bound":
        sBuiltin = sBuiltin.replace("iteration 1", "iteration 5")
    else:
        sBuiltin = "Not unwinding loop memcmp.0 iteration 16 file <builtin-library-memcmp> line 25 function memcmp thread 0\n"
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadLoopBoundEvidence(baOther + sBuiltin.encode(), b"")


def test_builtin_column_exception_never_allows_a_columnless_rust_loop():
    baStatus = _fbaBuildSyntheticLoopStatus().replace(b" column 1 function ", b" function ", 1)
    with pytest.raises(checkJournalTransitionProof.JournalProofError, match="omit its source column"):
        checkJournalTransitionProof.fdictReadLoopBoundEvidence(baStatus, b"")


@pytest.mark.parametrize("sDuplicate", ["identifier", "function"])
def test_four_loop_profile_requires_unique_selector_and_function_rows(monkeypatch, sDuplicate):
    listBounds = list(checkJournalTransitionProof.TA_BASELINE_LOOP_BOUNDS)
    tLast = listBounds[-1]
    tDuplicate = tLast if sDuplicate == "identifier" else ("different.0", *tLast[1:])
    monkeypatch.setattr(checkJournalTransitionProof, "TA_BASELINE_LOOP_BOUNDS", tuple(listBounds + [tDuplicate]))
    with pytest.raises(checkJournalTransitionProof.JournalProofError, match="must be unique"):
        checkJournalTransitionProof.fdictReadLoopBoundEvidence(_fbaBuildSyntheticLoopStatus(), b"")




def test_model_retention_requires_the_same_actual_capture_receipt(tmp_path):
    pathTarget, pathCopy, pathEvidence, dictCapture, _, _, _ = _ftBuildRealModelRetentionFiles(tmp_path)
    dictReceipt = json.loads((pathEvidence / "baseline.capture.json").read_text(encoding="utf-8"))
    dictReceipt["iExitCode"] = 0
    (pathEvidence / "baseline.capture.json").write_text(json.dumps(dictReceipt), encoding="utf-8")
    dictActual = checkJournalTransitionProof.fdictRetainBaselineModel(pathTarget, pathCopy, pathEvidence, dictCapture, "INCONCLUSIVE")
    assert dictActual["sState"] == "MODEL_DATA_NOT_RETAINED" and dictActual["bManifestWritten"] is True
    assert "receipt and model-retention input differ" in dictActual["sReason"]
    assert dictActual["listFiles"] == []


def test_model_metadata_rejects_duplicate_json_keys_in_real_bytes(tmp_path):
    pathTarget, pathCopy, pathEvidence, dictCapture, _, _, pathMetadata = _ftBuildRealModelRetentionFiles(tmp_path)
    pathMetadata.write_bytes(b'{"crate_name":"vaibify_domain","crate_name":"other","proof_harnesses":[]}')
    dictActual = checkJournalTransitionProof.fdictRetainBaselineModel(pathTarget, pathCopy, pathEvidence, dictCapture, "INCONCLUSIVE")
    assert dictActual["sState"] == "PARTIAL_MODEL_DATA" and dictActual["bManifestWritten"] is True
    assert "Duplicate JSON evidence key" in dictActual["sMetadataFailureReason"]
    assert dictActual["sMetadataState"] == "UNRESOLVED" and dictActual["bMetadataIdentityVerified"] is False
    assert [dictFile["sState"] for dictFile in dictActual["listFiles"]] == ["RETAINED"]


def test_builtin_loop_records_only_a_synthetic_reported_five_cut():
    baStatus = _fbaBuildSyntheticLoopStatus(True, iaGroups=(0,)).replace(
        b"iteration 5 file <builtin-library-memcmp>", b"iteration 5 (5 max) file <builtin-library-memcmp>")
    dictActual = checkJournalTransitionProof.fdictReadLoopBoundEvidence(baStatus, b"")
    dictBuiltin = next(dictLoop for dictLoop in dictActual["listLoops"] if dictLoop["sLoopId"] == "memcmp.0")
    assert dictBuiltin["optionaliReportedMaximum"] == 5 and dictBuiltin["iMaximumObservedIteration"] == 5
    assert dictBuiltin["iObservedStatusRows"] == 1 and dictBuiltin["bEffectiveCutObserved"] is True


def test_observed_default_sixteen_builtin_rows_cannot_satisfy_the_selected_five():
    baObserved = (
        b'Unwinding loop memcmp.0 iteration 1 file <builtin-library-memcmp> line 25 function memcmp thread 0\n'
        b'Unwinding loop memcmp.0 iteration 2 file <builtin-library-memcmp> line 25 function memcmp thread 0\n'
        b'Unwinding loop memcmp.0 iteration 3 file <builtin-library-memcmp> line 25 function memcmp thread 0\n'
        b'Unwinding loop memcmp.0 iteration 4 file <builtin-library-memcmp> line 25 function memcmp thread 0\n'
        b'Unwinding loop memcmp.0 iteration 5 file <builtin-library-memcmp> line 25 function memcmp thread 0\n'
        b'Unwinding loop memcmp.0 iteration 6 file <builtin-library-memcmp> line 25 function memcmp thread 0\n'
        b'Unwinding loop memcmp.0 iteration 7 file <builtin-library-memcmp> line 25 function memcmp thread 0\n'
        b'Unwinding loop memcmp.0 iteration 8 file <builtin-library-memcmp> line 25 function memcmp thread 0\n'
        b'Unwinding loop memcmp.0 iteration 9 file <builtin-library-memcmp> line 25 function memcmp thread 0\n'
        b'Unwinding loop memcmp.0 iteration 10 file <builtin-library-memcmp> line 25 function memcmp thread 0\n'
        b'Unwinding loop memcmp.0 iteration 11 file <builtin-library-memcmp> line 25 function memcmp thread 0\n'
        b'Unwinding loop memcmp.0 iteration 12 file <builtin-library-memcmp> line 25 function memcmp thread 0\n'
        b'Unwinding loop memcmp.0 iteration 13 file <builtin-library-memcmp> line 25 function memcmp thread 0\n'
        b'Unwinding loop memcmp.0 iteration 14 file <builtin-library-memcmp> line 25 function memcmp thread 0\n'
        b'Unwinding loop memcmp.0 iteration 15 file <builtin-library-memcmp> line 25 function memcmp thread 0\n'
        b'Not unwinding loop memcmp.0 iteration 16 file <builtin-library-memcmp> line 25 function memcmp thread 0\n'
    )
    with pytest.raises(checkJournalTransitionProof.JournalProofError, match="configured override"):
        checkJournalTransitionProof.fdictReadLoopBoundEvidence(baObserved, b"")


@pytest.mark.parametrize("sPoison", ["malformed-json", "wrong-schema", "symlink", "hardlink", "oversize"])
def test_unresolved_metadata_keeps_only_the_actual_model_and_never_claims_core(tmp_path, monkeypatch, sPoison):
    pathTarget, pathCopy, pathEvidence, dictCapture, pathModel, _, pathMetadata = _ftBuildRealModelRetentionFiles(tmp_path)
    if sPoison == "malformed-json":
        pathMetadata.write_bytes(b'{"incomplete":')
    elif sPoison == "wrong-schema":
        pathMetadata.write_bytes(b'{"crate_name":"vaibify_domain","proof_harnesses":{}}')
    elif sPoison == "symlink":
        pathOutside = tmp_path.resolve() / "outside-metadata.json"
        pathOutside.write_bytes(pathMetadata.read_bytes())
        pathMetadata.unlink()
        pathMetadata.symlink_to(pathOutside)
    elif sPoison == "hardlink":
        os.link(pathMetadata, tmp_path.resolve() / "second-metadata-link")
    else:
        monkeypatch.setattr(checkJournalTransitionProof, "I_MAXIMUM_MODEL_FILE_BYTES", 8192)
        pathMetadata.write_bytes(b"x" * 8193)
    dictActual = checkJournalTransitionProof.fdictRetainBaselineModel(pathTarget, pathCopy, pathEvidence, dictCapture, "INCONCLUSIVE")
    assert dictActual["sState"] == "PARTIAL_MODEL_DATA" and dictActual["bManifestWritten"] is True
    assert dictActual["bMetadataIdentityVerified"] is False and dictActual["bProofCredit"] is False
    assert dictActual["sMetadataState"] == "UNRESOLVED" and dictActual["sMetadataFailureReason"]
    assert [dictFile["sRole"] for dictFile in dictActual["listFiles"]] == ["instrumented-cbmc-input"]
    assert dictActual["listFiles"][0]["sState"] == "RETAINED"
    pathData = pathEvidence / "baseline.model-data"
    assert (pathData / "000.bin").read_bytes() == pathModel.read_bytes()
    assert {pathEntry.name for pathEntry in pathData.iterdir()} == {"000.bin", "manifest.json"}
    assert "sPrelinkPath" not in dictActual["dictSelection"]


@pytest.mark.parametrize("sPoison", ["cwd", "first-harness", "no-read-path", "two-read-paths", "outside", "relative", "traversal", "parent-symlink", "model-symlink", "model-hardlink", "model-directory", "model-fifo"])
def test_invalid_trusted_model_selection_never_falls_back_to_any_model_bytes(tmp_path, sPoison):
    pathTarget, pathCopy, pathEvidence, dictCapture, pathModel, _, _ = _ftBuildRealModelRetentionFiles(tmp_path)
    pathStdout = pathEvidence / "baseline.stdout.bin"
    sStdout = pathStdout.read_text(encoding="utf-8")
    if sPoison == "cwd":
        dictCapture["sCwd"] = str(tmp_path.resolve())
    elif sPoison == "first-harness":
        sStdout = sStdout.replace(SA_HARNESSES[0], "unattributed::harness", 1)
    elif sPoison == "no-read-path":
        sStdout = sStdout.replace("Reading GOTO program from file " + str(pathModel) + "\n", "", 1)
    elif sPoison == "two-read-paths":
        sStdout = sStdout.replace(str(pathModel) + "\n", str(pathModel) + "\nReading GOTO program from file " + str(pathModel) + "\n", 1)
    elif sPoison in ("outside", "relative", "traversal", "parent-symlink"):
        if sPoison == "outside":
            pathOutside = tmp_path.resolve() / "outside-model.out"
            pathOutside.write_bytes(b"outside model must not be retained")
            sPath = str(pathOutside)
        elif sPoison == "relative":
            sPath = str(pathModel.relative_to(tmp_path.resolve()))
        elif sPoison == "traversal":
            sPath = str(pathModel.parent / ".." / pathModel.parent.name / pathModel.name)
        else:
            (pathTarget / "redirect").symlink_to(pathModel.parent, target_is_directory=True)
            sPath = str(pathTarget / "redirect" / pathModel.name)
        sStdout = sStdout.replace(str(pathModel), sPath, 1)
    elif sPoison == "model-hardlink":
        os.link(pathModel, tmp_path.resolve() / "second-model-link")
    else:
        pathModel.unlink()
        if sPoison == "model-symlink":
            pathOutside = tmp_path.resolve() / "outside-model.out"
            pathOutside.write_bytes(b"outside model must not be retained")
            pathModel.symlink_to(pathOutside)
        elif sPoison == "model-directory":
            pathModel.mkdir()
        else:
            os.mkfifo(pathModel)
    pathStdout.write_text(sStdout, encoding="utf-8")
    dictCapture["dictStdoutPin"] = checkJournalTransitionProof.fdictPin(pathStdout)
    (pathEvidence / "baseline.capture.json").write_text(json.dumps(dictCapture), encoding="utf-8")
    dictActual = checkJournalTransitionProof.fdictRetainBaselineModel(pathTarget, pathCopy, pathEvidence, dictCapture, "INCONCLUSIVE")
    assert dictActual["sState"] == "MODEL_DATA_NOT_RETAINED" and dictActual["bManifestWritten"] is True
    assert dictActual["listFiles"] == [] and dictActual["bProofCredit"] is False
    assert dictActual["sMetadataState"] == "NOT_ATTEMPTED" and dictActual["bMetadataIdentityVerified"] is False
    assert {pathEntry.name for pathEntry in (pathEvidence / "baseline.model-data").iterdir()} == {"manifest.json"}


def test_unresolved_metadata_does_not_bypass_the_real_model_size_limit(tmp_path, monkeypatch):
    pathTarget, pathCopy, pathEvidence, dictCapture, pathModel, _, pathMetadata = _ftBuildRealModelRetentionFiles(tmp_path)
    monkeypatch.setattr(checkJournalTransitionProof, "I_MAXIMUM_MODEL_FILE_BYTES", 32768)
    pathMetadata.unlink()
    pathModel.write_bytes(b"x" * 32769)
    dictActual = checkJournalTransitionProof.fdictRetainBaselineModel(pathTarget, pathCopy, pathEvidence, dictCapture, "INCONCLUSIVE")
    assert dictActual["sState"] == "MODEL_DATA_NOT_RETAINED" and dictActual["bManifestWritten"] is True
    assert dictActual["bMetadataIdentityVerified"] is False and dictActual["sMetadataState"] == "UNRESOLVED"
    assert [dictFile["sState"] for dictFile in dictActual["listFiles"]] == ["OVERSIZE"]
    assert {pathEntry.name for pathEntry in (pathEvidence / "baseline.model-data").iterdir()} == {"manifest.json"}


def test_field_tag_proof_compares_the_real_spelling_against_the_independent_whole_literal():
    pathProof = Path(__file__).resolve().parents[1] / "rust/vaibify-domain/src/operationJournal/journalProof.rs"
    sProof = pathProof.read_text(encoding="utf-8")
    sComparison = sProof.split("fn fbProofFieldNameEquals<const B_QUANTIFIED: bool>(", 1)[1].split("fn fnRequireWholeProofRecord<", 1)[0]
    assert "let baActual = recordField.fsReadName().as_bytes();" in sComparison
    assert "let baExpected = sExpected.as_bytes();" in sComparison
    assert sComparison.index("if baActual.len() != baExpected.len()") < sComparison.index("if B_QUANTIFIED")
    assert 'kani::assert(baExpected.len() <= 256, "cancel-comparison-domain-complete");' in sComparison
    assert "iCodepointIndex >= baActual.len()" in sComparison
    assert "u32::from(baActual[iCodepointIndex]) == u32::from(baExpected[iCodepointIndex])" in sComparison
    assert "while iIndex < baExpected.len()" in sComparison
    assert "u32::from(baActual[iIndex]) != u32::from(baExpected[iIndex])" in sComparison
    assert "kani::assume" not in sComparison and "JournalRecordField::" not in sComparison


def test_current_source_loop_candidates_never_claim_prior_run_observations():
    assert len(checkJournalTransitionProof.TA_BASELINE_LOOP_BOUNDS) == 4
    assert [tLoop[1] for tLoop in checkJournalTransitionProof.TA_BASELINE_LOOP_BOUNDS] == [3, 3, 3, 5]
    assert all(tLoop[5] == "UNOBSERVED_PARTITIONED_SOURCE_CANDIDATE"
        for tLoop in checkJournalTransitionProof.TA_BASELINE_LOOP_BOUNDS)
    dictEvidence = checkJournalTransitionProof.fdictReadLoopBoundEvidence(_fbaBuildSyntheticLoopStatus(iaGroups=(0,)), b"")
    assert all(dictLoop["sPreparationProvenance"] == "UNOBSERVED_PARTITIONED_SOURCE_CANDIDATE"
        for dictLoop in dictEvidence["listLoops"])
    assert all(dictLoop["iObservedStatusRows"] == 1 and dictLoop["sObservation"] == "TARGET_OBSERVED_NO_CUT"
        for dictLoop in dictEvidence["listLoops"])


def test_stale_find_closure_location_is_not_a_current_source_observation():
    baStatus = _fbaBuildSyntheticLoopStatus().replace(b":260:67: 260:84", b":253:67: 253:84")
    with pytest.raises(checkJournalTransitionProof.JournalProofError, match="ID/type differs"):
        checkJournalTransitionProof.fdictReadLoopBoundEvidence(baStatus, b"")


@pytest.mark.parametrize("sWarning", [
    "loop identifier retired_pythonstring.0 for non-existent function provided with unwindset",
    "loop identifier retired_pythonstring.0 provided with unwindset does not match any loop",
    "loop identifier retired_pythonstring.0 provided with unwindset is ambiguous",
])
def test_retiring_a_container_never_whitelists_unknown_loop_selector_warnings(sWarning):
    baStatus = _fbaBuildSyntheticLoopStatus() + sWarning.encode() + b"\n"
    with pytest.raises(checkJournalTransitionProof.JournalProofError, match="Unknown or ambiguous"):
        checkJournalTransitionProof.fdictReadLoopBoundEvidence(baStatus, b"")


def _fnRequireUniversalSourceContextContract(sProof):
    sMapping = sProof.split("fn ftReadUniversalProofContext(", 1)[1].split(
        "fn fnRequireUniversalContextCovers(", 1)[0]
    dictStates = {"Prepared": 0, "InFlight": 1, "CancelRequested": 2, "NeedsReconciliation": 3}
    listMapping = re.findall(r"(\d+) => \(RecordState::(\w+), RecordState::(\w+), (true|false)\),", sMapping)
    assert [(int(sIndex), dictStates[sSelected], dictStates[sSibling], sPresence)
        for sIndex, sSelected, sSibling, sPresence in listMapping] == [
            (iCase, iSelected, 0 if optionaliSibling is None else optionaliSibling,
                "false" if optionaliSibling is None else "true")
            for iCase, (iSelected, optionaliSibling) in enumerate(TA_EXPECTED_CASES)]
    sCovers = sProof.split("fn fnRequireUniversalContextCovers(", 1)[1].split(
        "#[kani::proof]", 1)[0]
    assert "let listOperations = journalOriginal.flistBorrowOperations();" in sCovers
    listPredicates = re.findall(r"let bCase(\d{2}) = (.*?);", sCovers, re.DOTALL)
    assert [int(sCase) for sCase, _ in listPredicates] == list(range(20))
    saStates = ("Prepared", "InFlight", "CancelRequested", "NeedsReconciliation")
    for (sCase, sPredicate), (iSelected, optionaliSibling) in zip(listPredicates, TA_EXPECTED_CASES):
        sExpected = ("listOperations.len() == " + ("1" if optionaliSibling is None else "2")
            + " && listOperations[0].frecordReadState() == RecordState::" + saStates[iSelected])
        if optionaliSibling is not None:
            sExpected += " && listOperations[1].frecordReadState() == RecordState::" + saStates[optionaliSibling]
        sExpected += " && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]"
        if optionaliSibling is not None:
            sExpected += " && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98]"
        assert "".join(sPredicate.split()) == "".join(sExpected.split()), sCase
        assert "iContext" not in sPredicate
    listCovers = re.findall(r'kani::cover!\((bCase\d{2})(?: && ([^,]+))?, "([^"\n]+)"\);', sCovers)
    listExpected = []
    for iCase in range(20):
        sCase = str(iCase).zfill(2)
        listExpected += [("bCase" + sCase, "", _fsReadSyntheticContextCover(iCase)),
            ("bCase" + sCase, "iCodepointIndex == 12",
                "cancel-case-" + sCase + "-comparison-index-12-entered")]
        listExpected += [("bCase" + sCase, "iFieldIndex == " + str(iField),
            "cancel-case-" + sCase + "-field-index-" + str(iField) + "-entered") for iField in range(7)]
    assert listCovers == listExpected and len(listCovers) == 180
    sUniversal = sProof.split("fn fnCancelBaselineUniversal() {", 1)[1].split("\n}\n", 1)[0]
    assert re.findall(r"let (\w+): u8 = kani::any\(\);", sUniversal) == [
        "iRawContext", "iCodepointIndex", "iFieldIndex"]
    assert sUniversal.count("kani::any()") == 3 and "kani::assume" not in sUniversal
    assert sUniversal.count("let iCodepointIndex") == sUniversal.count("let iFieldIndex") == 1
    assert "let iContext = if iRawContext < 20 { iRawContext } else { 19 };" in sUniversal
    assert "usize::from(iCodepointIndex), usize::from(iFieldIndex)," in sUniversal
    assert "fiProveCancelContext::<true, true>(" in sUniversal
    sConstructor = sProof.split("fn frecordBuildProofRecord<", 1)[1].split(
        "fn frecordChooseProofState(", 1)[0]
    assert ">(recordState: RecordState) -> JournalRecord {" in sConstructor
    assert sConstructor.count("        recordState,\n") == 1
    sCore = sProof.split("fn fiProveObservedCancelContext<", 1)[1].split("fn fiProveCancelCase<", 1)[0]
    assert sCore.count("journalOriginal.frecordApplyPureTransition(") == 1
    assert "fnObserveContext(&journalOriginal, iCodepointIndex, iFieldIndex);" in sCore
    _fsRestoreInitialOracleKernel(sProof)
    assert sCore.index("fnObserveContext(&journalOriginal") < sCore.index("journalOriginal.frecordApplyPureTransition")
    assert "if recordState == RecordState::InFlight {" in sCore
    assert "core::mem::forget" not in sCore and "ManuallyDrop" not in sCore


def test_universal_context_source_binds_every_cover_to_the_actual_initial_journal():
    pathProof = Path(__file__).resolve().parents[1] / "rust/vaibify-domain/src/operationJournal/journalProof.rs"
    _fnRequireUniversalSourceContextContract(pathProof.read_text(encoding="utf-8"))


@pytest.mark.parametrize("sPoison", [
    "missing-context", "duplicated-mapping", "wrong-constructor-state", "ordinal-only-cover",
    "wrong-cover-state", "reversed-identities", "missing-cover", "duplicate-cover",
    "narrowed-codepoint", "narrowed-field", "lost-surjection-context",
])
def test_universal_source_controls_refuse_lost_mapping_or_narrowed_selector(sPoison):
    """Source sensitivity only; no Kani execution or kill-confirmed claim."""
    pathProof = Path(__file__).resolve().parents[1] / "rust/vaibify-domain/src/operationJournal/journalProof.rs"
    sProof = pathProof.read_text(encoding="utf-8")
    if sPoison == "missing-context":
        sOld = "        19 => (RecordState::NeedsReconciliation, RecordState::NeedsReconciliation, true),\n"
        sNew = ""
    elif sPoison == "duplicated-mapping":
        sOld = "        5 => (RecordState::Prepared, RecordState::InFlight, true),"
        sNew = "        5 => (RecordState::Prepared, RecordState::Prepared, true),"
    elif sPoison == "wrong-constructor-state":
        sOld, sNew = "        recordState,\n", "        recordState: RecordState::Prepared,\n"
    elif sPoison == "ordinal-only-cover":
        sOld = "let bCase05 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::Prepared"
        sNew = "let bCase05 = listOperations.len() == 2 && iCodepointIndex < 256"
    elif sPoison == "wrong-cover-state":
        sOld = "let bCase05 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::Prepared"
        sNew = "let bCase05 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::InFlight"
    elif sPoison == "reversed-identities":
        sOld = "listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]"
        sNew = "listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98]"
    elif sPoison in ("missing-cover", "duplicate-cover"):
        sOld = '    kani::cover!(bCase05 && iFieldIndex == 6, "cancel-case-05-field-index-6-entered");\n'
        sNew = "" if sPoison == "missing-cover" else sOld * 2
    elif sPoison == "narrowed-codepoint":
        sOld, sNew = "let iCodepointIndex: u8 = kani::any();", "let iCodepointIndex: u8 = 0;"
    elif sPoison == "narrowed-field":
        sOld, sNew = "let iFieldIndex: u8 = kani::any();", "let iFieldIndex: u8 = 0;"
    else:
        sOld = "if iRawContext < 20 { iRawContext } else { 19 }"
        sNew = "if iRawContext < 19 { iRawContext } else { 18 }"
    if sPoison in ("narrowed-codepoint", "narrowed-field"):
        iUniversal = sProof.index("fn fnCancelBaselineUniversal() {")
        sProof = sProof[:iUniversal] + sProof[iUniversal:].replace(sOld, sNew, 1)
    else:
        assert sOld in sProof
        sProof = sProof.replace(sOld, sNew, 1)
    with pytest.raises(AssertionError):
        _fnRequireUniversalSourceContextContract(sProof)


@pytest.mark.parametrize("iCase", range(20))
@pytest.mark.parametrize("sPoison", ["missing-context", "wrong-constructor-context", "ambiguous-context"])
def test_universal_reader_never_credits_a_lost_or_ambiguous_actual_context(iCase, sPoison):
    """Synthetic reports of a lost context are NONPASS, not a real constructor kill."""
    dictExport = _fdictBuildSyntheticExport()
    listChecks = dictExport["verification_results"]["results"][iCase % 4]["checks"]
    sPrefix = "cancel-case-" + str(iCase).zfill(2) + "-"
    listSelected = [dictRow for dictRow in listChecks if dictRow["category"] == "cover" and dictRow["description"].startswith(sPrefix)]
    assert len(listSelected) == 9
    if sPoison == "missing-context":
        for dictRow in listSelected:
            listChecks.remove(dictRow)
    elif sPoison == "wrong-constructor-context":
        for dictRow in listSelected:
            dictRow["status"] = "Unsatisfiable"
    else:
        listChecks.append({**copy.deepcopy(listSelected[0]), "id": 999})
    _fnRecountSyntheticProperties(dictExport)
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(),
            "baseline", _fbaBuildSyntheticLoopStatus(), S_SYNTHETIC_RUSTC)


def test_universal_evidence_never_synthesizes_twenty_harness_durations():
    dictExport = _fdictBuildSyntheticExport()
    dictExport["verification_results"]["summary"].update(total_harnesses=20, executed=20, successful=20)
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(),
            "baseline", _fbaBuildSyntheticLoopStatus(), S_SYNTHETIC_RUSTC)


def _fnRequireLiteralFieldDispatchContract(sProof):
    sDispatch = sProof.split("let bFieldMatchesExpected = match iFieldIndex {", 1)[1].split("\n        };", 1)[0]
    saExpectedFields = ("sState", "sKind", "sTarget", "sPreparedIso", "sInFlightIso", "sDockerExecId", "iHolderPid")
    sExpected = "".join(
        str(iField) + " => fbProofFieldNameEquals::<B_QUANTIFIED>("
        + "recordOperation.flistBorrowFieldNames()[" + str(iField) + '], "' + sField + '", iCodepointIndex),'
        for iField, sField in enumerate(saExpectedFields)) + "_ => true,"
    assert tuple(re.findall(r'"([^"\n]*)"', sDispatch)) == saExpectedFields
    assert "".join(sDispatch.split()) == "".join(sExpected.split())
    assert 'kani::assert(bFieldMatchesExpected, "cancel-preserves-field-order");' in sProof
    assert 'kani::assert(recordOperation.flistBorrowFieldNames().len() == 7, "cancel-preserves-whole-field-set");' in sProof
    assert 'kani::assert(listExpectedFields.len() <= 256, "cancel-field-domain-complete");' in sProof
    assert "listExpectedFields[iFieldIndex]" not in sProof
    assert "recordOperation.flistBorrowFieldNames()[iFieldIndex]" not in sProof


@pytest.mark.parametrize("iField", range(7))
@pytest.mark.parametrize("sPoison", ["actual-index", "literal-spelling", "literal-whitespace", "selector", "codepoint", "missing-arm"])
def test_literal_field_dispatch_retains_each_independent_ordered_full_name(iField, sPoison):
    """Source sensitivity only; no Kani execution or kill-confirmed claim."""
    pathProof = Path(__file__).resolve().parents[1] / "rust/vaibify-domain/src/operationJournal/journalProof.rs"
    sProof = pathProof.read_text(encoding="utf-8")
    saExpectedFields = ("sState", "sKind", "sTarget", "sPreparedIso", "sInFlightIso", "sDockerExecId", "iHolderPid")
    sField = saExpectedFields[iField]
    sArm = ("            " + str(iField) + " => fbProofFieldNameEquals::<B_QUANTIFIED>(\n"
        + "                recordOperation.flistBorrowFieldNames()[" + str(iField) + '], "' + sField + '", iCodepointIndex),\n')
    assert sProof.count(sArm) == 1
    if sPoison == "actual-index":
        sNew = sArm.replace("[" + str(iField) + "]", "[" + str((iField + 1) % 7) + "]", 1)
    elif sPoison == "literal-spelling":
        sNew = sArm.replace('"' + sField + '"', '"' + sField[:-1] + 'X"', 1)
    elif sPoison == "literal-whitespace":
        sNew = sArm.replace('"' + sField + '"', '"' + sField[:1] + " " + sField[1:] + '"', 1)
    elif sPoison == "selector":
        sNew = sArm.replace(str(iField) + " =>", str((iField + 1) % 7) + " =>", 1)
    elif sPoison == "codepoint":
        sNew = sArm.replace("iCodepointIndex", "0", 1)
    else:
        sNew = ""
    with pytest.raises(AssertionError):
        _fnRequireLiteralFieldDispatchContract(sProof.replace(sArm, sNew, 1))


@pytest.mark.parametrize("sPoison", ["out-of-range-false", "lost-assertion", "ordinal-only-result"])
def test_literal_field_dispatch_refuses_domain_or_comparison_shortcuts(sPoison):
    """Source controls preserve the original out-of-range truth and comparison."""
    pathProof = Path(__file__).resolve().parents[1] / "rust/vaibify-domain/src/operationJournal/journalProof.rs"
    sProof = pathProof.read_text(encoding="utf-8")
    if sPoison == "out-of-range-false":
        sOld, sNew = "            _ => true,", "            _ => false,"
    elif sPoison == "lost-assertion":
        sOld = '        kani::assert(bFieldMatchesExpected, "cancel-preserves-field-order");'
        sNew = ""
    else:
        sOld = "let bFieldMatchesExpected = match iFieldIndex {"
        sNew = "let bFieldMatchesExpected = match 0 {"
    assert sProof.count(sOld) == 1
    with pytest.raises((AssertionError, IndexError)):
        _fnRequireLiteralFieldDispatchContract(sProof.replace(sOld, sNew, 1))




DICT_LOCAL_CONTEXT_ENTRY_DIGESTS = {
    'fnCancelBaselineGroupOne': 'bb6fdad77a46cd1ae0678a7ff0091e5f437716ea92901b6038c7ccdf2e25f82a',
    'fnCancelBaselineGroupThree': 'c47b38079352c8f6bc9b0397ef870c2fdc927a5d221e8db7b2d777a96fc9c318',
    'fnCancelBaselineGroupTwo': '4711963a354524f73a8c4f393e6082ccee845680cfd16df6a5f7a41763d2365f',
    'fnCancelBaselineGroupZero': '2f68bc5fe24411080e22d9d2c6820e22f109e6c67be254bf40ee098cfe4867c7',
}

DICT_ELISION_PRODUCTION_DIGESTS = {
    'rust/vaibify-domain/src/lib.rs': '20aadb188ccfd86f70d2a9690f959026a1e5a70ac5bbe38b896d87f2741f22d6',
    'rust/vaibify-domain/src/operationJournal.rs': 'ad7af38841d6b32d1ecee92fe13d07a3f2cc2726205390a1df991a2caf4ef9fa',
    'rust/vaibify-domain/src/operationJournal/decodedValues.rs': 'f27ede9000e88595540946e0d02d3862de77dc5eb97085e0a590f4c1863bac11',
    'rust/vaibify-domain/src/operationJournal/journalDecisions.rs': '74d0d61b67dd97106c9b833de2f79465ae75f50f7a7f8d8601f4b31fa16d92d8',
    'rust/vaibify-domain/src/operationJournal/journalTransitions.rs': '4e2dcdc36686caeaaa4d46fbb904ebfe4b2d9f08142c6de7b88bab753c7eb2b0',
    'rust/vaibify-domain/src/resourceIdentity.rs': '4757629e9b349b6b11d009abfd408b76be49b1ab2b6d0d91188d7ad5c1c267ea',
    'rust/vaibify-domain/src/truthDerivation.rs': '503ae9e38047e095c5ca8190830ae3971262bfe26df3b90b53d2bca2551d959b',
    'rust/vaibify-domain/src/unicodeUppercase.rs': 'd1a0b1fc066a826e23232304187e4acc6c13ad03b116edca94707fdae974ca7b',
}

DICT_ELISION_OBSERVER_DIGESTS = {
    'fnRequireGroupOneContextCovers': 'f61c3a83ad3066bafabbc7837f887d61f5f5b5e72e6d409568e767b8c8fe9e38',
    'fnRequireGroupThreeContextCovers': '569272390156ff9269dc510f4c0bddfc38d68e4624b59d2d7d15ffe270df994f',
    'fnRequireGroupTwoContextCovers': '33325aa5a09ca5f7851d4cf1b7f44fd060338608fc3160ed357ffc18aa92ade4',
    'fnRequireGroupZeroContextCovers': '2b424e5578b020273819b2531e851a26265b06085b7aab41fb30a801cd460ed0',
    'fnRequireUniversalContextCovers': '7dd2dc6817036158415972b6ae3abf7c8cec52a1e7b2882f90b7a26f8a7a3d36',
    'fiProveCancelContext': 'bd1f339b65d6152eb5d427195e2d5480c5c24f365072b10d295a6dfa38dd1b42',
}

def _fsReadRustProofFunction(sProof, sName):
    sStart = "fn " + sName
    assert sProof.count(sStart + "(") + sProof.count(sStart + "<") == 1
    return sStart + sProof.split(sStart, 1)[1].split("\n}\n", 1)[0] + "\n}\n"



def _fsRestoreSelectedRecordConstruction(sProof):
    sConstructor = _fsReadRustProofFunction(sProof, "fjournalBuildProofJournal")
    sSelected = "    let recordSelected = frecordBuildProofRecord::<false>(recordState);\n"
    sAllocation = '    let mut listOperations = alloc::vec::Vec::with_capacity(2);\n    listOperations.push(recordSelected);\n    if bIncludeSibling {\n        listOperations.push(frecordBuildProofRecord::<true>(recordSiblingState));\n    }\n'
    sPreviousAllocation = '    let listOperations = if bIncludeSibling {\n        alloc::vec![recordSelected, frecordBuildProofRecord::<true>(recordSiblingState)]\n    } else {\n        alloc::vec![recordSelected]\n    };\n'
    assert len(sConstructor.encode("utf-8")) == 458
    assert hashlib.sha256(sConstructor.encode("utf-8")).hexdigest() == '1aa7348ef42d4e1933a318b18b8a6ea83add188d6d6ae9e9b7e90d946dcd8acc'
    assert sConstructor.count(sSelected) == sConstructor.count(sAllocation) == 1
    assert sConstructor.count("frecordBuildProofRecord::<false>(recordState)") == 1
    assert sConstructor.count("alloc::vec::Vec::with_capacity(2)") == 1
    assert sConstructor.count("listOperations.push(") == 2
    sHoisted = sConstructor.replace(sAllocation, sPreviousAllocation, 1)
    assert len(sHoisted.encode("utf-8")) == 431
    assert hashlib.sha256(sHoisted.encode("utf-8")).hexdigest() == "1bb049bf2df19cf944a1fe0b0985bb69689805974b2fe63019f4eb7d82fcc060"
    sTwo = "alloc::vec![recordSelected, frecordBuildProofRecord::<true>(recordSiblingState)]"
    sOne = "alloc::vec![recordSelected]"
    sRestored = sHoisted.replace(sSelected, "", 1).replace(sTwo,
        "alloc::vec![frecordBuildProofRecord::<false>(recordState), frecordBuildProofRecord::<true>(recordSiblingState)]", 1).replace(sOne,
        "alloc::vec![frecordBuildProofRecord::<false>(recordState)]", 1)
    assert len(sRestored.encode("utf-8")) == 421
    assert hashlib.sha256(sRestored.encode("utf-8")).hexdigest() == DICT_RETAINED_PROOF_FUNCTION_DIGESTS["fjournalBuildProofJournal"]
    return sProof.replace(sConstructor, sRestored, 1)


def _fsRestoreInitialOracleKernel(sProof):
    sKernel = _fsReadRustProofFunction(sProof, "fiProveObservedCancelContext")
    sBlock = ("    fnRequireWholeProofJournal::<B_QUANTIFIED>(\n"
        "        &journalOriginal, recordState, recordSiblingState, bIncludeSibling, iCodepointIndex, iFieldIndex,\n"
        "    );\n")
    sConstructor = "    let journalOriginal = fjournalBuildProofJournal(recordState, recordSiblingState, bIncludeSibling);\n"
    assert len(sKernel.encode("utf-8")) == 2012
    assert hashlib.sha256(sKernel.encode("utf-8")).hexdigest() == "1eb0b0d5eb79f93af2c765aece80e096d88d0dcc9595daca3b8a5d61f3f794a4"
    assert sKernel.count(sBlock) == 1 and sKernel.endswith(sBlock + "    iObservedRecords\n}\n")
    assert sKernel.count(sConstructor) == 1 and sKernel.index(sConstructor) + len(sConstructor) == 396
    sRestored = sKernel.replace(sConstructor, sConstructor + sBlock, 1)
    assert len(sRestored.encode("utf-8")) == 2173
    assert hashlib.sha256(sRestored.encode("utf-8")).hexdigest() == "37e175f2f89c1a6d86443db5f6671c569e8b5b9e20fd9c5966a6ecd49782248d"
    return sRestored


def _fsRestoreReviewedOwnershipIdentityDeclaration(sSource):
    sDeclaration = "\npub mod ownershipIdentity;\n"
    if sDeclaration not in sSource:
        return sSource
    assert len(sSource.encode("utf-8")) == 414
    assert hashlib.sha256(sSource.encode("utf-8")).hexdigest() == "23c7b136dbfc74e235d11bc516378e415038a4746dfc759a7f0182131e2cc6b0"
    assert sSource.count(sDeclaration) == 1 and sSource.index(sDeclaration) == 257
    sRestored = sSource[:257] + sSource[257 + len(sDeclaration):]
    assert hashlib.sha256(sRestored.encode("utf-8")).hexdigest() == "2f148a45650e43980f734b406606a1ad431769f6c41533dbfe68ecdd5f9e3601"
    return sRestored


def _fnRequireInitialOracleElisionContract(sProof, dictSources):
    sProof = _fsRestoreSelectedRecordConstruction(sProof)
    _fsRestoreInitialOracleKernel(sProof)
    for sName in ("frecordBuildProofRecord", "fjournalBuildProofJournal", "fbProofStringEquals",
            "fbProofFieldNameEquals", "fnRequireWholeProofRecord", "fnRequireWholeProofJournal"):
        sFunction = _fsReadRustProofFunction(sProof, sName)
        assert hashlib.sha256(sFunction.encode("utf-8")).hexdigest() == DICT_RETAINED_PROOF_FUNCTION_DIGESTS[sName]
    for sName, sDigest in DICT_ELISION_OBSERVER_DIGESTS.items():
        assert hashlib.sha256(_fsReadRustProofFunction(sProof, sName).encode("utf-8")).hexdigest() == sDigest
    assert type(dictSources) is dict and set(dictSources) == set(DICT_ELISION_PRODUCTION_DIGESTS)
    for sPath, sDigest in DICT_ELISION_PRODUCTION_DIGESTS.items():
        sSource = dictSources[sPath]
        assert type(sSource) is str
        if sPath == "rust/vaibify-domain/src/resourceIdentity.rs":
            sGetter = "    pub fn fsBorrowSessionId(&self) -> &str { &self.0 }\n"
            if sGetter in sSource:
                assert hashlib.sha256(sSource.encode("utf-8")).hexdigest() == (
                    "fcfbc134db85e13b6061391b580def2b9cc76a82d98c611340467d23c10020cc"
                )
                sSource = sSource.replace(sGetter, "", 1)
        if sPath == "rust/vaibify-domain/src/lib.rs":
            sSource = _fsRestoreReviewedOwnershipIdentityDeclaration(sSource)
            sExitDeclaration = "\npub mod stepExitExplanation;\n"
            if sSource.endswith(sExitDeclaration):
                sSource = sSource[:-len(sExitDeclaration)]
                assert hashlib.sha256(sSource.encode("utf-8")).hexdigest() == "e70ed9bd41cf752b269486416c160564fc256152429f333b70307a6f269cc368"
            sWhitespaceDeclaration = "\npub mod pythonWhitespace;\n"
            if sSource.endswith(sWhitespaceDeclaration):
                sSource = sSource[:-len(sWhitespaceDeclaration)]
                assert hashlib.sha256(sSource.encode("utf-8")).hexdigest() == "d64eb675c228fae6641dcf25e6669c8b03e2527d9154e2b4f04e7a2d978cc101"
            for sDeclaration in ("\npub mod workflowDependencies;\n",
                    "\npub mod stepNames;\n", "\npub mod stepLabels;\n"):
                if sSource.endswith(sDeclaration):
                    sSource = sSource[:-len(sDeclaration)]
        assert hashlib.sha256(sSource.encode("utf-8")).hexdigest() == sDigest
    _fnRequirePartitionedSourceContextContract(sProof)


def _fnRequirePartitionedSourceContextContract(sProof):
    saStates = ("Prepared", "InFlight", "CancelRequested", "NeedsReconciliation")
    setUnion = set()
    for iGroup, sWord in enumerate(("Zero", "One", "Two", "Three")):
        iaCases = TA_GROUP_CASES[iGroup]
        sEntry = _fsReadRustProofFunction(sProof, "fnCancelBaselineGroup" + sWord)
        assert hashlib.sha256(sEntry.encode("utf-8")).hexdigest() == DICT_LOCAL_CONTEXT_ENTRY_DIGESTS["fnCancelBaselineGroup" + sWord]
        assert re.findall(r"let (\w+): u8 = kani::any\(\);", sEntry) == [
            "iRawContext", "iCodepointIndex", "iFieldIndex"]
        assert sEntry.count("kani::any()") == 3 and "kani::assume" not in sEntry
        assert "let iLocalContext = if iRawContext < 5 { iRawContext } else { 4 };" in sEntry
        sMapping = sEntry.split("let iContext = match iLocalContext {", 1)[1].split("};", 1)[0]
        listMapping = re.findall(r"(\d+|_) => (\d+),", sMapping)
        assert listMapping == [(str(iLocal), str(iCase)) for iLocal, iCase in enumerate(iaCases[:4])] + [("_", str(iaCases[4]))]
        sDomain = 'kani::assert(iLocalContext < 5 && iContext < 20, "cancel-context-domain-complete");'
        sSelection = "let recordState = match iLocalContext {"
        sCall = "fiProveObservedCancelContext::<true, true>("
        sChoice = "let iObservedRecords = if iLocalContext == 0 {"
        assert sEntry.count(sDomain) == sEntry.count(sSelection) == sEntry.count(sChoice) == 1
        assert sEntry.index(sDomain) < sEntry.index(sSelection) < sEntry.index("let iCodepointIndex") < sEntry.index("let iFieldIndex") < sEntry.index(sChoice)
        sStates = sEntry.split(sSelection, 1)[1].split("};", 1)[0]
        assert re.findall(r"(\d+|_) => RecordState::(\w+),", sStates) == [
            (str(iLocal) if iLocal < 4 else "_", TA_LITERAL_CONTEXT_ARGUMENTS[iCase][0])
            for iLocal, iCase in enumerate(iaCases)]
        sArguments = ("\n            usize::from(iCodepointIndex), usize::from(iFieldIndex),\n"
            "            fnRequireGroup" + sWord + "ContextCovers,\n        )")
        sSingleton = (sCall + "\n            RecordState::" + saStates[iGroup]
            + ", RecordState::Prepared, false," + sArguments)
        sDouble = (sCall + "\n            recordState, RecordState::" + saStates[iGroup]
            + ", true," + sArguments)
        sBranch = (sChoice + "\n        " + sSingleton + "\n    } else {\n        " + sDouble + "\n    };")
        assert sEntry.count(sBranch) == 1
        assert sEntry.count("fiProveObservedCancelContext::<") == 2
        assert "fjournalBuildProofJournal(" not in sEntry and "frecordApplyPureTransition(" not in sEntry
        assert sEntry.index(sChoice) < sEntry.index('"cancel-case-')
        assert "ftReadUniversalProofContext" not in sEntry and "fiProveCancelContext" not in sEntry
        assert re.findall(r'kani::assert\(iContext != (\d+) \|\| iObservedRecords == (\d+), "cancel-case-(\d{2})-preserved"\);', sEntry) == [
            (str(iCase), "1" if iCase < 4 else "2", str(iCase).zfill(2)) for iCase in iaCases]
        sObserver = _fsReadRustProofFunction(sProof, "fnRequireGroup" + sWord + "ContextCovers")
        assert "let listOperations = journalOriginal.flistBorrowOperations();" in sObserver
        assert "kani::any" not in sObserver and "kani::assume" not in sObserver
        assert "iContext" not in sObserver and "fjournalBuildProofJournal" not in sObserver
        assert sObserver.count("kani::cover!") == 45
        listPredicates = re.findall(r"let bCase(\d{2}) = (.*?);", sObserver, re.DOTALL)
        assert [int(sCase) for sCase, _ in listPredicates] == list(iaCases)
        listExpectedCovers = []
        for (sCase, sPredicate), iCase in zip(listPredicates, iaCases):
            iSelected, optionaliSibling = TA_EXPECTED_CASES[iCase]
            sExpected = ("listOperations.len() == " + ("1" if optionaliSibling is None else "2")
                + " && listOperations[0].frecordReadState() == RecordState::" + saStates[iSelected])
            if optionaliSibling is not None:
                sExpected += " && listOperations[1].frecordReadState() == RecordState::" + saStates[optionaliSibling]
            sExpected += " && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]"
            if optionaliSibling is not None:
                sExpected += " && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98]"
            assert "".join(sPredicate.split()) == "".join(sExpected.split())
            listExpectedCovers += [("bCase" + sCase, "", _fsReadSyntheticContextCover(iCase)),
                ("bCase" + sCase, "iCodepointIndex == 12", "cancel-case-" + sCase + "-comparison-index-12-entered")]
            listExpectedCovers += [("bCase" + sCase, "iFieldIndex == " + str(iField),
                "cancel-case-" + sCase + "-field-index-" + str(iField) + "-entered") for iField in range(7)]
        assert re.findall(r'kani::cover!\((bCase\d{2})(?: && ([^,]+))?, "([^"\n]+)"\);', sObserver) == listExpectedCovers
        setUnion.update(sDescription for _, _, sDescription in listExpectedCovers)
    assert len(setUnion) == 180
    sKernel = _fsReadRustProofFunction(sProof, "fiProveObservedCancelContext")
    assert "fnObserveContext: impl Fn(&JournalV1, usize, usize)," in sKernel
    assert sKernel.count("fnObserveContext(&journalOriginal, iCodepointIndex, iFieldIndex);") == 1
    assert sKernel.count("let journalOriginal = fjournalBuildProofJournal(") == 1
    assert sKernel.count("journalOriginal.frecordApplyPureTransition(") == 1
    _fsRestoreInitialOracleKernel(sProof)
    assert sKernel.index("fnObserveContext(&journalOriginal") < sKernel.index("cancel-comparison-rejects-wrong-final-codepoint") < sKernel.index("journalOriginal.frecordApplyPureTransition")
    sWrapper = _fsReadRustProofFunction(sProof, "fiProveCancelContext")
    assert "fiProveObservedCancelContext::<B_QUANTIFIED, B_CONTEXT_COVERS>(" in sWrapper
    assert "        fnRequireUniversalContextCovers," in sWrapper
    assert "unsafe" not in sKernel and "alloc::" not in sWrapper


def test_partitioned_source_observers_and_decoders_preserve_the_independent_twenty_context_image():
    pathProof = Path(__file__).resolve().parents[1] / "rust/vaibify-domain/src/operationJournal/journalProof.rs"
    _fnRequirePartitionedSourceContextContract(pathProof.read_text(encoding="utf-8"))


@pytest.mark.parametrize("iGroup", range(4))
@pytest.mark.parametrize("sPoison", ["lost-context", "duplicate-context", "foreign-context", "wrong-state", "wrong-sibling", "wrong-presence", "narrowed-field", "narrowed-codepoint", "baseline-assume", "wrong-observer", "decoy-journal"])
def test_partitioned_source_controls_refuse_changed_image_or_observer_ownership(iGroup, sPoison):
    """Source sensitivity only; no Kani execution or kill-confirmed claim."""
    pathProof = Path(__file__).resolve().parents[1] / "rust/vaibify-domain/src/operationJournal/journalProof.rs"
    sProof = pathProof.read_text(encoding="utf-8")
    sWord = ("Zero", "One", "Two", "Three")[iGroup]
    sEntry = _fsReadRustProofFunction(sProof, "fnCancelBaselineGroup" + sWord)
    if sPoison == "lost-context":
        sOld, sNew = "if iRawContext < 5 { iRawContext } else { 4 }", "if iRawContext < 4 { iRawContext } else { 3 }"
    elif sPoison in ("duplicate-context", "foreign-context"):
        sOld = "        1 => " + str(TA_GROUP_CASES[iGroup][1]) + ","
        sNew = "        1 => " + str(TA_GROUP_CASES[iGroup][0] if sPoison == "duplicate-context" else TA_GROUP_CASES[(iGroup + 1) % 4][1]) + ","
    elif sPoison == "narrowed-field":
        sOld, sNew = "let iFieldIndex: u8 = kani::any();", "let iFieldIndex: u8 = 0;"
    elif sPoison == "narrowed-codepoint":
        sOld, sNew = "let iCodepointIndex: u8 = kani::any();", "let iCodepointIndex: u8 = 0;"
    elif sPoison == "baseline-assume":
        sOld, sNew = "let iRawContext: u8 = kani::any();", "let iRawContext: u8 = kani::any(); kani::assume(iRawContext < 5);"
    elif sPoison in ("wrong-state", "decoy-journal"):
        iLocal = 2 if sPoison == "decoy-journal" else 1
        sSelected = TA_LITERAL_CONTEXT_ARGUMENTS[TA_GROUP_CASES[iGroup][iLocal]][0]
        sOld = "        " + str(iLocal) + " => RecordState::" + sSelected + ","
        sNew = "        " + str(iLocal) + " => RecordState::" + ("Prepared" if iLocal == 2 else "InFlight") + ","
    elif sPoison in ("wrong-sibling", "wrong-presence", "wrong-observer"):
        listCalls = re.findall(r"        fiProveObservedCancelContext::<true, true>\([\s\S]*?        \)\n", sEntry)
        assert len(listCalls) == 2
        sOld = listCalls[1]
        if sPoison == "wrong-sibling":
            sSibling = TA_LITERAL_CONTEXT_ARGUMENTS[TA_GROUP_CASES[iGroup][1]][1]
            sExpression = "RecordState::" + sSibling
            sChanged = "if iLocalContext == 1 { RecordState::" + ("InFlight" if sSibling == "Prepared" else "Prepared") + " } else { " + sExpression + " }"
            sNew = sOld.replace(", " + sExpression + ",", ", " + sChanged + ",", 1)
        elif sPoison == "wrong-presence":
            sNew = sOld.replace(", true,\n", ", iLocalContext > 1,\n", 1)
        else:
            sNew = sOld.replace("fnRequireGroup" + sWord + "ContextCovers,", "fnRequireUniversalContextCovers,", 1)
    assert sEntry.count(sOld) == 1 and sNew != sOld
    with pytest.raises(AssertionError):
        _fnRequirePartitionedSourceContextContract(sProof.replace(sEntry, sEntry.replace(sOld, sNew, 1), 1))


@pytest.mark.parametrize("iGroup", range(4))
@pytest.mark.parametrize("sPoison", ["wrong-predicate-state", "wrong-identity", "missing-cover", "duplicate-cover", "foreign-cover", "ordinal-only-cover"])
def test_partitioned_source_cover_controls_inspect_actual_initial_records(iGroup, sPoison):
    """Independent literal source controls; no actual reachability claim."""
    pathProof = Path(__file__).resolve().parents[1] / "rust/vaibify-domain/src/operationJournal/journalProof.rs"
    sProof = pathProof.read_text(encoding="utf-8")
    sWord = ("Zero", "One", "Two", "Three")[iGroup]
    sObserver = _fsReadRustProofFunction(sProof, "fnRequireGroup" + sWord + "ContextCovers")
    sCase = str(TA_GROUP_CASES[iGroup][1]).zfill(2)
    if sPoison == "wrong-predicate-state":
        sOld = "listOperations[0].frecordReadState() == RecordState::Prepared"
        sNew = "listOperations[0].frecordReadState() == RecordState::InFlight"
    elif sPoison == "wrong-identity":
        sOld, sNew = "flistBorrowCodepoints() == [97]", "flistBorrowCodepoints() == [98]"
    elif sPoison == "ordinal-only-cover":
        sOld, sNew = "listOperations.len() == 2", "iFieldIndex < 256"
    else:
        sOld = '    kani::cover!(bCase' + sCase + ' && iFieldIndex == 6, "cancel-case-' + sCase + '-field-index-6-entered");\n'
        sNew = "" if sPoison == "missing-cover" else (sOld * 2 if sPoison == "duplicate-cover" else sOld.replace(sCase, str(TA_GROUP_CASES[(iGroup + 1) % 4][1]).zfill(2)))
    assert sOld in sObserver
    with pytest.raises(AssertionError):
        _fnRequirePartitionedSourceContextContract(sProof.replace(sObserver, sObserver.replace(sOld, sNew, 1), 1))


@pytest.mark.parametrize("iGroup", range(4))
@pytest.mark.parametrize("sName", SA_ALL_ASSERTIONS + ("cancel-comparison-rejects-wrong-final-codepoint", "cancel-context-domain-complete"))
@pytest.mark.parametrize("sPoison", ["missing", "unreachable", "solver-error", "wrong-source-line", "wrong-source-column"])
def test_every_physical_group_requires_its_own_thirteen_named_success_rows(iGroup, sName, sPoison):
    dictExport = _fdictBuildSyntheticExport()
    listChecks = dictExport["verification_results"]["results"][iGroup]["checks"]
    dictCheck = next(dictRow for dictRow in listChecks if dictRow["description"] == sName)
    if sPoison == "missing":
        listChecks.remove(dictCheck)
    elif sPoison in ("wrong-source-line", "wrong-source-column"):
        sKey = "line" if sPoison == "wrong-source-line" else "column"
        dictCheck["location"][sKey] = str(int(dictCheck["location"][sKey]) + 1)
    else:
        dictCheck["status"] = "Unreachable" if sPoison == "unreachable" else "Error"
    _fnRecountSyntheticProperties(dictExport)
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(),
            "baseline", _fbaBuildSyntheticLoopStatus(), S_SYNTHETIC_RUSTC)


@pytest.mark.parametrize("iGroup", range(4))
@pytest.mark.parametrize("sPoison", ["duplicate-local-id", "foreign-context", "observer-source", "cover-line", "cover-column", "case-function", "case-line", "case-column", "domain-function", "domain-line"])
def test_physical_group_rows_refuse_property_and_source_transplants(iGroup, sPoison):
    dictExport = _fdictBuildSyntheticExport()
    listChecks = dictExport["verification_results"]["results"][iGroup]["checks"]
    dictCover = next(dictRow for dictRow in listChecks if dictRow["category"] == "cover")
    dictCase = next(dictRow for dictRow in listChecks if dictRow["description"].endswith("-preserved"))
    if sPoison == "duplicate-local-id":
        dictCover["id"] = listChecks[0]["id"]
    elif sPoison == "foreign-context":
        dictCover["description"] = _fsReadSyntheticContextCover(TA_GROUP_CASES[(iGroup + 1) % 4][0])
    elif sPoison == "observer-source":
        dictCover["function"] = "operationJournal::journalProof::fnRequireGroup" + ("Zero", "One", "Two", "Three")[(iGroup + 1) % 4] + "ContextCovers"
    elif sPoison.startswith("cover-"):
        sKey = "line" if sPoison == "cover-line" else "column"
        dictCover["location"][sKey] = str(int(dictCover["location"][sKey]) + 1)
    elif sPoison.startswith("case-"):
        if sPoison == "case-function":
            dictCase["function"] = SA_HARNESSES[(iGroup + 1) % 4]
        else:
            sKey = "line" if sPoison == "case-line" else "column"
            dictCase["location"][sKey] = str(int(dictCase["location"][sKey]) + 1)
    else:
        dictDomain = next(dictRow for dictRow in listChecks if dictRow["description"] == "cancel-context-domain-complete")
        if sPoison == "domain-function":
            dictDomain["function"] = SA_HARNESSES[(iGroup + 1) % 4]
        else:
            dictDomain["location"]["line"] = str(TA_SYNTHETIC_GROUP_SOURCES[(iGroup + 1) % 4][0])
    _fnRecountSyntheticProperties(dictExport)
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(),
            "baseline", _fbaBuildSyntheticLoopStatus(), S_SYNTHETIC_RUSTC)


@pytest.mark.parametrize("iGroup", range(4))
@pytest.mark.parametrize("sPoison", ["missing-one", "foreign-header", "cross-stream-rows", "cross-group-move", "transplanted-source", "transplanted-cut", "missing-encoding"])
def test_each_group_requires_encoding_and_all_four_loop_rows_from_its_own_stream(iGroup, sPoison):
    baSection = _fbaBuildSyntheticLoopStatus(iaGroups=(iGroup,))
    listRows = baSection.splitlines(keepends=True)
    listLoops = [baRow for baRow in listRows if baRow.startswith(b"Unwinding loop ")]
    baStderr = b""
    if sPoison in ("missing-one", "cross-stream-rows", "cross-group-move"):
        baChanged = baSection.replace(listLoops[0], b"", 1)
        if sPoison == "cross-stream-rows":
            baStderr = listLoops[0]
    elif sPoison == "foreign-header":
        baChanged = baSection.replace(SA_HARNESSES[iGroup].encode(), SA_DIAGNOSTIC_HARNESSES[iGroup].encode(), 1)
    elif sPoison == "transplanted-source":
        baChanged = baSection.replace(b"line 343", b"line 344", 1)
    elif sPoison == "transplanted-cut":
        baChanged = baSection.replace(b"iteration 1", b"iteration 3", 1)
    else:
        baChanged = baSection.replace(BA_SYNTHETIC_ENCODING_HEADER, b"", 1)
    baRaw = _fbaBuildSyntheticLoopStatus().replace(baSection, baChanged, 1)
    if sPoison == "cross-group-move":
        iRecipient = (iGroup + 1) % 4
        baRecipient = _fbaBuildSyntheticLoopStatus(iaGroups=(iRecipient,))
        baRaw = baRaw.replace(baRecipient, baRecipient + listLoops[0], 1)
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(_fdictBuildSyntheticExport(), _fdictBuildSyntheticCapture(),
            "baseline", baRaw, S_SYNTHETIC_RUSTC, baStderr=baStderr)


@pytest.mark.parametrize("sPoison", ["missing-result", "empty-checks", "solver-error", "unsatisfiable-cover", "missing-raw-section", "incomplete-summary"])
def test_three_complete_groups_cannot_rescue_an_incomplete_fourth_group(sPoison):
    dictExport = _fdictBuildSyntheticExport()
    baRaw = _fbaBuildSyntheticLoopStatus()
    if sPoison == "missing-result":
        dictExport["verification_results"]["results"].pop()
    elif sPoison == "empty-checks":
        dictExport["verification_results"]["results"][3]["checks"] = []
    elif sPoison in ("solver-error", "unsatisfiable-cover"):
        dictCheck = next(dictRow for dictRow in dictExport["verification_results"]["results"][3]["checks"] if dictRow["category"] == "cover")
        dictCheck["status"] = "Error" if sPoison == "solver-error" else "Unsatisfiable"
        _fnRecountSyntheticProperties(dictExport)
    elif sPoison == "missing-raw-section":
        baRaw = _fbaBuildSyntheticLoopStatus(iaGroups=(0, 1, 2))
    else:
        dictExport["verification_results"]["summary"].update(executed=3, successful=3, status="incomplete")
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(),
            "baseline", baRaw, S_SYNTHETIC_RUSTC)


def test_local_numeric_property_ids_are_owned_by_the_physical_harness():
    dictActual = checkJournalTransitionProof.fdictReadProof(_fdictBuildSyntheticExport(),
        _fdictBuildSyntheticCapture(), "baseline", _fbaBuildSyntheticLoopStatus(), S_SYNTHETIC_RUSTC)
    listFirstCovers = [dictRow["listCaseEvidence"][0]["listCoverProperties"][0] for dictRow in dictActual["listHarnesses"]]
    assert len({dictRow["iPropertyId"] for dictRow in listFirstCovers}) == 1
    assert len({(dictRow["dictPropertyIdentity"]["sHarness"], dictRow["iPropertyId"]) for dictRow in listFirstCovers}) == 4


DICT_RETAINED_PROOF_FUNCTION_DIGESTS = {
    'frecordBuildProofRecord': '63df1526d0242a94972014a2340ac93862ddbf559117cafaf4ad457d80a2e07b',
    'frecordChooseProofState': 'b444ecd0a14d61b8baca5884b924ae9da8ef257e8248a2010ed5fe1c536033b5',
    'fjournalBuildProofJournal': '30fef9e6d178611b06ec110cc4532b573b8f3212ffa5a8761098aabe56ff884e',
    'fbProofStringEquals': '5078ff7e70f29737e5c9c6cbf3ceadd71f390afb5b2a03dd774607abeeb47099',
    'fbProofFieldNameEquals': '6432bc73540905ffd15d9603a1c7dcc05bb2da7e6eb55865a7d3caa0c0057584',
    'fnRequireWholeProofRecord': '37bc0ef410546664b57ba67a1fb6f2bcd6060b1019bd78f866f2396d1708f9a1',
    'fnRequireWholeProofJournal': '0029a601f29b39b126f0e67849d0f15df588742d708bba48783ae3dedf6b996e',
    'fiProveCancelCase': 'b0e2ba394f4a5520a94f50c0b205348bf03c96131c4c9904d84c5138ee7ca82d',
    'fnCancelBaselineCase00': '04e3d40924d37fef5ea73a7d09c358fb5534d340789f4370feda0637550236b1',
    'fnCancelBaselineCase01': '4f27c84b668e85ce751314929c8506ec876822f2395ed1bb7c221c6b2b26c630',
    'fnCancelBaselineCase02': 'ad6250ed08134034a12c69131e2d2aedef96c63b665b6a1fdfc54b52bd11d676',
    'fnCancelBaselineCase03': '13b95d3ffb3440ec9e053ad519fb501c9188725bf123786a7ff684a5789077d9',
    'fnCancelBaselineCase04': 'e2803d1753804e79f50f32f8eee8a6af15f5c142986a4330ba365770ff41f1aa',
    'fnCancelBaselineCase05': 'b53a03461b1550c475121b6910183aa16db89d474ea9b7c8a160fa66833eef42',
    'fnCancelBaselineCase06': 'de770d40f281f431f8c7501219b7e2b19a5245c2ddf20f8b9b77701b4359d2ee',
    'fnCancelBaselineCase07': 'fd60ff63f46ae32997624f6299620b8423a2bd0326714378f71a844120b82282',
    'fnCancelBaselineCase08': '4dee5c0bb6b2c81fbb4dca815aa6d57eeed7734b3f09d3bbc88fe789c66d04f5',
    'fnCancelBaselineCase09': 'ad82b9ba79ba581f528d577f456163d8cc683aa47551d7bbcc4a07d5bd4bfd79',
    'fnCancelBaselineCase10': '275de0f396cfe6fca01ae73f0b76f3c7bf891ac3af6b0f677618f4dcd056d3d6',
    'fnCancelBaselineCase11': '3ee74a5a2308842d63460749f6d7eefc87d7bed2359ca62b148a55439232f338',
    'fnCancelBaselineCase12': '61efba8151898cb10bf1254d002673e9a54d5132ccf5ba7d39669d50464358f3',
    'fnCancelBaselineCase13': '0ce1d1c785a49774118abdd471b2d2706b1d40f0ec5d4603fe9a7bf11047bf68',
    'fnCancelBaselineCase14': '18599313078d0286df0d73ef2de08b677e6082b3c09233ecfd34c00388c5a3bd',
    'fnCancelBaselineCase15': '03bb929f62b462caa64deb20e2a0ca049b5e852d007243649b64ea7536d097f2',
    'fnCancelBaselineCase16': '7007223e491fea53203277e63211ba173f0652535edb7a09e4f3c84344b5f24d',
    'fnCancelBaselineCase17': 'bd3863d2cb445a671b3136217719552c242f44f9a4fa9a0dc52abf26933246ae',
    'fnCancelBaselineCase18': '32a8e340141604fd85cb9f6f77b934bfa501d2eecc65ced278567ef5bb11f48a',
    'fnCancelBaselineCase19': 'f780a0d1b324d5a56e134f12e49501a3b11e5def69cd0e92b12c1276ffa5b0da',
    'fnCancelCase00': 'a7b3652119086a3a98e9968113a192c985c87043a74d2f708fcfa8467a881382',
    'ftReadUniversalProofContext': 'f14769a6459bdf69941d024be183eedca6037e1a5c02d7203d8d75205021124c',
    'fnRequireUniversalContextCovers': '7dd2dc6817036158415972b6ae3abf7c8cec52a1e7b2882f90b7a26f8a7a3d36',
    'fnCancelBaselineUniversal': '59b64ab16e8fb75bf1fa5084963704f74aa6ede7e06fc72ee6cdcfa122fa14e6',
}


def test_dynamic_codepoint_encoding_retains_legacy_functions_exactly():
    pathProof = Path(__file__).resolve().parents[1] / "rust/vaibify-domain/src/operationJournal/journalProof.rs"
    sProof = pathProof.read_text(encoding="utf-8")
    sProof = _fsRestoreSelectedRecordConstruction(sProof)
    for sName, sDigest in DICT_RETAINED_PROOF_FUNCTION_DIGESTS.items():
        sFunction = (_fsRequireOriginalCodepointComparison(sProof, sName)
            if sName in DICT_CODEPOINT_COMPARISON_EXPRESSIONS else _fsReadRustProofFunction(sProof, sName))
        assert hashlib.sha256(sFunction.encode("utf-8")).hexdigest() == sDigest


def test_partitioned_kernel_reinsertion_recovers_the_original_body():
    pathRoot = Path(__file__).resolve().parents[1]
    sProof = (pathRoot / "rust/vaibify-domain/src/operationJournal/journalProof.rs").read_text(encoding="utf-8")
    dictSources = {sPath: (pathRoot / sPath).read_text(encoding="utf-8")
        for sPath in DICT_ELISION_PRODUCTION_DIGESTS}
    _fnRequireInitialOracleElisionContract(sProof, dictSources)
    sRestored = _fsRestoreInitialOracleKernel(sProof)
    sBody = sRestored.split(") -> usize {", 1)[1]
    sNew = "fnObserveContext(&journalOriginal, iCodepointIndex, iFieldIndex);"
    sOld = "fnRequireUniversalContextCovers(&journalOriginal, iCodepointIndex, iFieldIndex);"
    assert sBody.count(sNew) == 1 and sOld not in sBody
    assert hashlib.sha256(sBody.replace(sNew, sOld, 1).encode("utf-8")).hexdigest() == 'deb660003b28e7f4d185e3e51913d50e6b1ee693223ff99fc3c5d75a81cee8b0'


@pytest.mark.parametrize("sRegistrationSuffix", ["", "\npub mod stepLabels;\n",
    "\npub mod stepNames;\n", "\npub mod stepLabels;\n\npub mod stepNames;\n",
    "\npub mod workflowDependencies;\n",
    "\npub mod stepLabels;\n\npub mod workflowDependencies;\n",
    "\npub mod stepNames;\n\npub mod workflowDependencies;\n",
    "\npub mod stepLabels;\n\npub mod stepNames;\n\npub mod workflowDependencies;\n"])
def test_initial_oracle_elision_accepts_reviewed_pure_module_registration_suffixes(sRegistrationSuffix):
    pathRoot = Path(__file__).resolve().parents[1]
    sProof = (pathRoot / "rust/vaibify-domain/src/operationJournal/journalProof.rs").read_text(encoding="utf-8")
    dictSources = {sPath: (pathRoot / sPath).read_text(encoding="utf-8")
        for sPath in DICT_ELISION_PRODUCTION_DIGESTS}
    sCratePath = "rust/vaibify-domain/src/lib.rs"
    sOriginalCrate = dictSources[sCratePath][:257]
    assert hashlib.sha256(sOriginalCrate.encode("utf-8")).hexdigest() == DICT_ELISION_PRODUCTION_DIGESTS[sCratePath]
    dictSources[sCratePath] = sOriginalCrate + sRegistrationSuffix
    _fnRequireInitialOracleElisionContract(sProof, dictSources)


@pytest.mark.parametrize("sPoison", ["unknown-module", "duplicate-labels", "duplicate-names",
    "reversed-order", "non-suffix", "changed-declaration", "attached-code", "trailing-whitespace",
    "unsafe-policy", "no-std", "journal-declaration", "other-source",
    "duplicate-dependencies",
    "dependencies-before-labels",
    "dependencies-before-names",
    "dependencies-mixed-order",
    "dependencies-non-suffix",
    "dependencies-changed-declaration",
    "dependencies-attached-code",
    "dependencies-trailing-whitespace"])
def test_initial_oracle_elision_refuses_changes_beyond_reviewed_module_registration_suffixes(sPoison):
    pathRoot = Path(__file__).resolve().parents[1]
    sProof = (pathRoot / "rust/vaibify-domain/src/operationJournal/journalProof.rs").read_text(encoding="utf-8")
    dictSources = {sPath: (pathRoot / sPath).read_text(encoding="utf-8")
        for sPath in DICT_ELISION_PRODUCTION_DIGESTS}
    sCratePath = "rust/vaibify-domain/src/lib.rs"
    sOriginalCrate = dictSources[sCratePath][:257]
    assert hashlib.sha256(sOriginalCrate.encode("utf-8")).hexdigest() == DICT_ELISION_PRODUCTION_DIGESTS[sCratePath]
    sLabelsDeclaration = "\npub mod stepLabels;\n"
    sNamesDeclaration = "\npub mod stepNames;\n"
    sDependenciesDeclaration = "\npub mod workflowDependencies;\n"
    sChanged = sOriginalCrate + sLabelsDeclaration
    if sPoison == "unknown-module":
        sChanged = sOriginalCrate + "\npub mod unreviewedModule;\n" + sLabelsDeclaration
    elif sPoison == "duplicate-labels":
        sChanged += sLabelsDeclaration
    elif sPoison == "duplicate-names":
        sChanged = sOriginalCrate + sNamesDeclaration * 2
    elif sPoison == "reversed-order":
        sChanged = sOriginalCrate + sNamesDeclaration + sLabelsDeclaration
    elif sPoison == "non-suffix":
        sChanged = sOriginalCrate.replace("pub mod operationJournal;", sLabelsDeclaration + "pub mod operationJournal;", 1)
    elif sPoison == "changed-declaration":
        sChanged = sOriginalCrate + "\npub(crate) mod stepLabels;\n"
    elif sPoison == "attached-code":
        sChanged += "pub const B_UNREVIEWED: bool = true;\n"
    elif sPoison == "trailing-whitespace":
        sChanged += "\n"
    elif sPoison == "unsafe-policy":
        sChanged = sChanged.replace("#![forbid(unsafe_code)]", "#![allow(unsafe_code)]", 1)
    elif sPoison == "no-std":
        sChanged = sChanged.replace("#![no_std]\n", "", 1)
    elif sPoison == "journal-declaration":
        sChanged = sChanged.replace("pub mod operationJournal;", "pub mod differentJournal;", 1)
    elif sPoison == "duplicate-dependencies":
        sChanged = sOriginalCrate + sDependenciesDeclaration * 2
    elif sPoison == "dependencies-before-labels":
        sChanged = sOriginalCrate + sDependenciesDeclaration + sLabelsDeclaration
    elif sPoison == "dependencies-before-names":
        sChanged = sOriginalCrate + sDependenciesDeclaration + sNamesDeclaration
    elif sPoison == "dependencies-mixed-order":
        sChanged = sOriginalCrate + sLabelsDeclaration + sDependenciesDeclaration + sNamesDeclaration
    elif sPoison == "dependencies-non-suffix":
        sChanged = sOriginalCrate.replace("pub mod operationJournal;", sDependenciesDeclaration + "pub mod operationJournal;", 1)
    elif sPoison == "dependencies-changed-declaration":
        sChanged = sOriginalCrate + "\npub(crate) mod workflowDependencies;\n"
    elif sPoison == "dependencies-attached-code":
        sChanged = sOriginalCrate + sDependenciesDeclaration + "pub const B_UNREVIEWED: bool = true;\n"
    elif sPoison == "dependencies-trailing-whitespace":
        sChanged = sOriginalCrate + sDependenciesDeclaration + "\n"
    else:
        dictSources["rust/vaibify-domain/src/resourceIdentity.rs"] += "\n"
    dictSources[sCratePath] = sChanged
    with pytest.raises(AssertionError):
        _fnRequireInitialOracleElisionContract(sProof, dictSources)


@pytest.mark.parametrize("sKey", ["line", "column"])
def test_named_guard_mutant_failure_requires_the_actual_refusal_assertion_site(sKey):
    dictExport = _fdictBuildSyntheticMutant()
    dictCheck = dictExport["verification_results"]["results"][0]["checks"][9]
    dictCheck["location"][sKey] = str(int(dictCheck["location"][sKey]) + 1)
    dictCapture = _fdictBuildSyntheticCapture()
    dictCapture["iExitCode"] = 1
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, dictCapture,
            "mutant", _fbaBuildSyntheticPlayback(), S_SYNTHETIC_RUSTC)



DICT_CODEPOINT_COMPARISON_EXPRESSIONS = {
    "fbProofStringEquals": ("listActual", "listActual[{iIndex}] == u32::from(baExpected[{iIndex}])"),
    "fbProofFieldNameEquals": ("baActual", "u32::from(baActual[{iIndex}]) == u32::from(baExpected[{iIndex}])"),
}


def _fsRequireOriginalCodepointComparison(sProof, sName):
    sFunction = _fsReadRustProofFunction(sProof, sName)
    sActual, sExpression = DICT_CODEPOINT_COMPARISON_EXPRESSIONS[sName]
    sDynamic = sExpression.format(iIndex="iCodepointIndex")
    sOriginal = ("        return iCodepointIndex >= " + sActual + ".len()\n"
        + "            || " + sDynamic + ";")
    assert sFunction.count(sOriginal) == 1
    assert hashlib.sha256(sFunction.encode("utf-8")).hexdigest() == DICT_RETAINED_PROOF_FUNCTION_DIGESTS[sName]
    return sFunction


def test_dynamic_codepoint_comparisons_retain_both_complete_original_functions():
    """Source identity check only; no Rust execution or Kani proof claim."""
    pathProof = Path(__file__).resolve().parents[1] / "rust/vaibify-domain/src/operationJournal/journalProof.rs"
    sProof = pathProof.read_text(encoding="utf-8")
    for sName in DICT_CODEPOINT_COMPARISON_EXPRESSIONS:
        sOriginal = _fsRequireOriginalCodepointComparison(sProof, sName)
        assert 'kani::assert(baExpected.len() <= 256, "cancel-comparison-domain-complete");' in sOriginal
        assert "while iIndex < baExpected.len()" in sOriginal


@pytest.mark.parametrize("sName", ["fbProofStringEquals", "fbProofFieldNameEquals"])
@pytest.mark.parametrize("iLiteral", range(13))
@pytest.mark.parametrize("sPoison", ["selector", "actual-index", "expected-index", "actual-operand", "actual-cast", "expected-cast"])
def test_each_dynamic_codepoint_witness_retains_its_index_operands_and_casts(sName, iLiteral, sPoison):
    """Source sensitivity controls, not behavioral mutation kills."""
    pathProof = Path(__file__).resolve().parents[1] / "rust/vaibify-domain/src/operationJournal/journalProof.rs"
    sProof = pathProof.read_text(encoding="utf-8")
    sFunction = _fsReadRustProofFunction(sProof, sName)
    sActual, sExpression = DICT_CODEPOINT_COMPARISON_EXPRESSIONS[sName]
    sDynamic = sExpression.format(iIndex="iCodepointIndex")
    sNextIndex = str((iLiteral + 1) % 13)
    sActualAccess = sActual + "[iCodepointIndex]"
    if sPoison == "selector":
        sPoisoned = sExpression.format(iIndex=sNextIndex)
    elif sPoison == "actual-index":
        sPoisoned = sDynamic.replace(sActualAccess, sActual + "[" + sNextIndex + "]", 1)
    elif sPoison == "expected-index":
        sPoisoned = sDynamic.replace("baExpected[iCodepointIndex]", "baExpected[" + sNextIndex + "]", 1)
    elif sPoison == "actual-operand":
        sPoisoned = sDynamic.replace(sActualAccess,
            "baExpected[iCodepointIndex]" if sActual == "baActual" else "u32::from(baExpected[iCodepointIndex])", 1)
    elif sPoison == "actual-cast":
        sPoisoned = (sDynamic.replace("u32::from(" + sActualAccess + ")", sActualAccess, 1)
            if sActual == "baActual" else sDynamic.replace(sActualAccess, "u32::from(" + sActualAccess + ")", 1))
    else:
        sPoisoned = sDynamic.replace("u32::from(baExpected[iCodepointIndex])", "baExpected[iCodepointIndex]", 1)
    sOld = "            || " + sDynamic + ";"
    sNew = ("            || (if iCodepointIndex == " + str(iLiteral) + " { "
        + sPoisoned + " } else { " + sDynamic + " });")
    assert sFunction.count(sOld) == 1 and sPoisoned != sDynamic and sNew != sOld
    with pytest.raises(AssertionError):
        _fsRequireOriginalCodepointComparison(sProof.replace(sFunction, sFunction.replace(sOld, sNew, 1), 1), sName)


@pytest.mark.parametrize("sName,sPoison", [
    (sName, sPoison) for sName in ("fbProofStringEquals", "fbProofFieldNameEquals")
    for sPoison in ("high-index-lost", "high-index-true", "high-index-zero", "high-index-cast", "selector-clamp",
        "guard-lost", "guard-inverted", "guard-and", "length-guard-lost", "domain-lost", "domain-narrowed",
        "domain-after-comparison", "nonquantified-loop", "low-index-zero")
] + [("fbProofFieldNameEquals", "wrong-actual-getter")])
def test_dynamic_codepoint_comparison_refuses_domain_guard_and_body_changes(sName, sPoison):
    """Preserve the all-usize source identity through adversarial source changes."""
    pathProof = Path(__file__).resolve().parents[1] / "rust/vaibify-domain/src/operationJournal/journalProof.rs"
    sProof = pathProof.read_text(encoding="utf-8")
    sFunction = _fsReadRustProofFunction(sProof, sName)
    sActual, sExpression = DICT_CODEPOINT_COMPARISON_EXPRESSIONS[sName]
    sDynamic = sExpression.format(iIndex="iCodepointIndex")
    sComparison = "            || " + sDynamic + ";"
    if sPoison in ("high-index-lost", "high-index-true", "high-index-zero", "high-index-cast", "low-index-zero"):
        if sPoison == "high-index-lost":
            sChangedExpression = "(iCodepointIndex < 13 && " + sDynamic + ")"
        elif sPoison == "high-index-true":
            sChangedExpression = "(iCodepointIndex >= 13 || " + sDynamic + ")"
        else:
            sPoisoned = (sDynamic.replace("u32::from(baExpected[iCodepointIndex])", "baExpected[iCodepointIndex]", 1)
                if sPoison == "high-index-cast" else sExpression.format(iIndex=0))
            sCondition = "iCodepointIndex <= 12" if sPoison == "low-index-zero" else "iCodepointIndex >= 13"
            sChangedExpression = "(if " + sCondition + " { " + sPoisoned + " } else { " + sDynamic + " })"
        sOld, sNew = sComparison, "            || " + sChangedExpression + ";"
        assert sFunction.count(sOld) == 1 and sNew != sOld
        sChanged = sFunction.replace(sOld, sNew, 1)
    elif sPoison == "domain-after-comparison":
        sDomain = '        kani::assert(baExpected.len() <= 256, "cancel-comparison-domain-complete");'
        assert sFunction.count(sDomain) == 1 and sFunction.count(sComparison) == 1
        sChanged = sFunction.replace(sDomain + "\n", "", 1).replace(sComparison, sComparison + "\n" + sDomain, 1)
    else:
        if sPoison == "selector-clamp":
            sOld, sNew = sComparison, "            || " + sExpression.format(iIndex="iCodepointIndex.min(12)") + ";"
        elif sPoison == "guard-and":
            sOld, sNew = sComparison, "            && " + sDynamic + ";"
        elif sPoison in ("guard-lost", "guard-inverted"):
            sOld = "return iCodepointIndex >= " + sActual + ".len()"
            sNew = "return false" if sPoison == "guard-lost" else "return iCodepointIndex < " + sActual + ".len()"
        elif sPoison == "length-guard-lost":
            sOld, sNew = "if " + sActual + ".len() != baExpected.len() {", "if false {"
        elif sPoison in ("domain-lost", "domain-narrowed"):
            sOld = '        kani::assert(baExpected.len() <= 256, "cancel-comparison-domain-complete");'
            sNew = "" if sPoison == "domain-lost" else sOld.replace("<= 256", "<= 13", 1)
        elif sPoison == "nonquantified-loop":
            sOld, sNew = "while iIndex < baExpected.len()", "while iIndex < 1"
        else:
            sOld = "recordField.fsReadName().as_bytes()"
            sNew = "JournalRecordField::State.fsReadName().as_bytes()"
        assert sFunction.count(sOld) == 1 and sNew != sOld
        sChanged = sFunction.replace(sOld, sNew, 1)
    with pytest.raises(AssertionError):
        _fsRequireOriginalCodepointComparison(sProof.replace(sFunction, sChanged, 1), sName)


@pytest.mark.parametrize("iCase", range(20))
@pytest.mark.parametrize("sPoison", ["selected", "sibling", "presence", "callback", "codepoint", "field", "selector", "generics", "return", "context", "case-end"])
def test_each_local_context_preserves_its_operative_arguments(iCase, sPoison):
    """Check actual arm operands; unused singleton sibling checks are source-only."""
    pathProof = Path(__file__).resolve().parents[1] / "rust/vaibify-domain/src/operationJournal/journalProof.rs"
    sProof = pathProof.read_text(encoding="utf-8")
    iGroup = next(iGroup for iGroup, iaCases in enumerate(TA_GROUP_CASES) if iCase in iaCases)
    iLocal = TA_GROUP_CASES[iGroup].index(iCase)
    sWord = ("Zero", "One", "Two", "Three")[iGroup]
    sEntry = _fsReadRustProofFunction(sProof, "fnCancelBaselineGroup" + sWord)
    sSelector = str(iLocal) if iLocal < 4 else "_"
    sSelected, sSibling, bInclude = TA_LITERAL_CONTEXT_ARGUMENTS[iCase]
    listCalls = re.findall(r"        fiProveObservedCancelContext::<true, true>\([\s\S]*?        \)\n", sEntry)
    assert len(listCalls) == 2
    sCall = listCalls[1 if bInclude else 0]
    if sPoison == "selected":
        if bInclude:
            sOld = "        " + sSelector + " => RecordState::" + sSelected + ",\n"
            sNew = sOld.replace("RecordState::" + sSelected, "RecordState::" + ("InFlight" if sSelected == "Prepared" else "Prepared"), 1)
        else:
            sOld = sCall
            sNew = sOld.replace("            RecordState::" + sSelected + ",", "            RecordState::" + ("InFlight" if sSelected == "Prepared" else "Prepared") + ",", 1)
    elif sPoison == "selector":
        sOld = ("        " + sSelector + " => RecordState::" + sSelected + ",\n" if bInclude
            else "let iObservedRecords = if iLocalContext == 0 {")
        sNew = (sOld.replace(sSelector + " =>", (str((iLocal + 1) % 4) if iLocal < 4 else "4") + " =>", 1) if bInclude
            else sOld.replace("== 0", "== 1", 1))
    elif sPoison == "sibling":
        sOld = sCall
        sExpression = "RecordState::" + sSibling
        sChanged = "RecordState::" + ("InFlight" if sSibling == "Prepared" else "Prepared")
        if bInclude:
            sChanged = "if iLocalContext == " + str(iLocal) + " { " + sChanged + " } else { " + sExpression + " }"
        sNew = sOld.replace(", " + sExpression + ",", ", " + sChanged + ",", 1)
    elif sPoison == "presence":
        sOld = sCall
        sPresence = "if iLocalContext == " + str(iLocal) + " { false } else { true }" if bInclude else "true"
        sNew = sOld.replace(", " + str(bInclude).lower() + ",\n", ", " + sPresence + ",\n", 1)
    elif sPoison == "callback":
        sOld = sCall
        sNew = sOld.replace("fnRequireGroup" + sWord + "ContextCovers,", "fnRequireUniversalContextCovers,", 1)
    elif sPoison in ("codepoint", "field"):
        sOld = sCall
        sIndex = "usize::from(" + ("iCodepointIndex" if sPoison == "codepoint" else "iFieldIndex") + ")"
        sNew = sOld.replace(sIndex, "if iLocalContext == " + str(iLocal) + " { 0 } else { " + sIndex + " }", 1)
    elif sPoison == "generics":
        sOld, sNew = sCall, sCall.replace("::<true, true>", "::<false, true>", 1)
    elif sPoison == "context":
        sOld = "        " + sSelector + " => " + str(iCase) + ",\n"
        sNew = "        " + sSelector + " => " + str((iCase + 1) % 20) + ",\n"
    elif sPoison == "case-end":
        sOld = '    kani::assert(iContext != ' + str(iCase) + ' || iObservedRecords == ' + ("1" if iCase < 4 else "2") + ', "cancel-case-' + str(iCase).zfill(2) + '-preserved");\n'
        sNew = sOld.replace("iObservedRecords == " + ("1" if iCase < 4 else "2"), "iObservedRecords == 0", 1)
    else:
        sOld, sNew = sCall, "        0\n"
    assert sEntry.count(sOld) == 1 and sNew != sOld
    with pytest.raises(AssertionError):
        _fnRequirePartitionedSourceContextContract(sProof.replace(sEntry, sEntry.replace(sOld, sNew, 1), 1))


@pytest.mark.parametrize("iGroup", range(4))
@pytest.mark.parametrize("sPoison", ["missing-arm", "duplicate-arm", "missing-default", "dispatch-selector", "eager-call", "missing-end", "duplicate-end", "foreign-end", "lost-domain", "late-domain", "dead-decoder",
    "missing-double-call", "duplicate-double-call",
    "reversed-branch", "merged-symbolic-length", "outside-construction", "early-joined-return"])
def test_local_context_dispatch_refuses_incomplete_or_extra_execution(iGroup, sPoison):
    """Preserve both arm-local calls, the complete decoder and all case ends."""
    pathProof = Path(__file__).resolve().parents[1] / "rust/vaibify-domain/src/operationJournal/journalProof.rs"
    sProof = pathProof.read_text(encoding="utf-8")
    sWord = ("Zero", "One", "Two", "Three")[iGroup]
    sEntry = _fsReadRustProofFunction(sProof, "fnCancelBaselineGroup" + sWord)
    sArm = re.search(r"        _ => RecordState::\w+,\n", sEntry).group(0)
    sDomain = '    kani::assert(iLocalContext < 5 && iContext < 20, "cancel-context-domain-complete");\n'
    sEnd = re.search(r'    kani::assert\(iContext != \d+ \|\| iObservedRecords == \d, "cancel-case-\d{2}-preserved"\);\n', sEntry).group(0)
    sSelection = "    let recordState = match iLocalContext {"
    if sPoison == "missing-default":
        sOld, sNew = sArm, ""
    elif sPoison == "dispatch-selector":
        sOld, sNew = sSelection, "    let recordState = match iLocalContext.min(3) {"
    elif sPoison == "eager-call":
        sOld = re.search(r"    let iObservedRecords = if iLocalContext == 0 \{[\s\S]*?    \};\n", sEntry).group(0)
        sNew = sOld.replace("let iObservedRecords", "let iUnusedRecords", 1) + sOld
    elif sPoison in ("missing-arm", "duplicate-arm", "missing-double-call", "duplicate-double-call"):
        listCalls = re.findall(r"        fiProveObservedCancelContext::<true, true>\([\s\S]*?        \)\n", sEntry)
        assert len(listCalls) == 2
        sOld = listCalls[1 if "double" in sPoison else 0]
        sNew = "        0\n" if sPoison.startswith("missing") else sOld.rstrip("\n") + ";\n" + sOld
    elif sPoison == "reversed-branch":
        sOld, sNew = "let iObservedRecords = if iLocalContext == 0 {", "let iObservedRecords = if iLocalContext != 0 {"
    elif sPoison in ("merged-symbolic-length", "outside-construction", "early-joined-return"):
        sOld = re.search(r"    let iObservedRecords = if iLocalContext == 0 \{[\s\S]*?    \};\n", sEntry).group(0)
        if sPoison == "merged-symbolic-length":
            sSibling = ("Prepared", "InFlight", "CancelRequested", "NeedsReconciliation")[iGroup]
            sNew = ("    let iObservedRecords = fiProveObservedCancelContext::<true, true>(\n"
                "        recordState, if iLocalContext == 0 { RecordState::Prepared } else { RecordState::" + sSibling + " }, iLocalContext != 0,\n"
                "        usize::from(iCodepointIndex), usize::from(iFieldIndex),\n"
                "        fnRequireGroup" + sWord + "ContextCovers,\n    );\n")
        else:
            sNew = ("    let journalUnused = fjournalBuildProofJournal(recordState, RecordState::Prepared, false);\n" if sPoison == "outside-construction"
                else "    return;\n") + sOld
    elif sPoison in ("missing-end", "duplicate-end", "foreign-end"):
        sOld = sEnd
        sNew = ("" if sPoison == "missing-end" else sEnd * 2 if sPoison == "duplicate-end" else
            sEnd.replace("cancel-case-" + str(TA_GROUP_CASES[iGroup][0]).zfill(2), "cancel-case-" + str(TA_GROUP_CASES[(iGroup + 1) % 4][0]).zfill(2), 1))
    elif sPoison == "lost-domain":
        sOld, sNew = sDomain, ""
    elif sPoison == "late-domain":
        sOld, sNew = sEntry, sEntry.replace(sDomain, "", 1).replace(sEnd, sDomain + sEnd, 1)
    else:
        sOld, sNew = sSelection, "    let recordUnusedState = RecordState::Prepared;\n" + sSelection
    assert sEntry.count(sOld) == 1 and sNew != sOld
    with pytest.raises(AssertionError):
        _fnRequirePartitionedSourceContextContract(sProof.replace(sEntry, sEntry.replace(sOld, sNew, 1), 1))

@pytest.mark.parametrize("sPoison", ["missing-final", "missing-next", "final-next", "final-state",
    "initial-present", "wrong-elision-site", "duplicate-final", "canary", "transition", "early-return",
    "foreign-observer", "observer-predicate", "constructor", "string-index", "field-source",
    "mutable-field", "getter-projection", "custom-drop", "production-guard", "unsafe-policy"])
def test_initial_oracle_elision_requires_its_exact_retained_obligations_and_dependencies(sPoison):
    """Defend the closed elision premises with source sensitivity, not behavioral kills."""
    pathRoot = Path(__file__).resolve().parents[1]
    sProof = (pathRoot / "rust/vaibify-domain/src/operationJournal/journalProof.rs").read_text(encoding="utf-8")
    dictSources = {sPath: (pathRoot / sPath).read_text(encoding="utf-8")
        for sPath in DICT_ELISION_PRODUCTION_DIGESTS}
    _fnRequireInitialOracleElisionContract(sProof, dictSources)
    sBlock = ("    fnRequireWholeProofJournal::<B_QUANTIFIED>(\n"
        "        &journalOriginal, recordState, recordSiblingState, bIncludeSibling, iCodepointIndex, iFieldIndex,\n"
        "    );\n")
    sChangedProof = sProof
    dictChangedSources = dict(dictSources)
    if sPoison in ("mutable-field", "getter-projection", "custom-drop", "production-guard", "unsafe-policy"):
        sPath = ("rust/vaibify-domain/src/operationJournal/journalTransitions.rs" if sPoison == "production-guard"
            else "rust/vaibify-domain/src/operationJournal.rs")
        sSource = dictSources[sPath]
        if sPoison == "mutable-field":
            sOld, sNew = "pub struct JournalV1 {\n    listOperations: Vec<JournalRecord>,\n}", "pub struct JournalV1 {\n    listOperations: core::cell::RefCell<Vec<JournalRecord>>,\n}"
        elif sPoison == "getter-projection":
            sOld, sNew = "pub fn flistBorrowOperations(&self) -> &[JournalRecord] {\n        &self.listOperations", "pub fn flistBorrowOperations(&self) -> &[JournalRecord] {\n        &[]"
        elif sPoison == "custom-drop":
            sOld = "pub struct JournalV1 {\n    listOperations: Vec<JournalRecord>,\n}"
            sNew = sOld + "\nimpl Drop for JournalV1 { fn drop(&mut self) {} }"
        elif sPoison == "production-guard":
            sOld = "fn fnRequireCancelInFlight(recordOperation: &JournalRecord) -> Result<(), JournalMutationRefusal> {\n        if recordOperation.recordState != RecordState::InFlight"
            sNew = sOld.replace("recordOperation.recordState != RecordState::InFlight", "false", 1)
        else:
            sOld, sNew = "#![forbid(unsafe_code)]", "#![allow(unsafe_code)]"
        assert sSource.count(sOld) == 1 and sNew != sOld
        dictChangedSources[sPath] = sSource.replace(sOld, sNew, 1)
    else:
        sName = ("fnCancelBaselineGroupZero" if sPoison == "foreign-observer" else
            "fnRequireGroupZeroContextCovers" if sPoison == "observer-predicate" else
            "frecordBuildProofRecord" if sPoison == "constructor" else
            "fbProofStringEquals" if sPoison == "string-index" else
            "fbProofFieldNameEquals" if sPoison == "field-source" else "fiProveObservedCancelContext")
        sFunction = _fsReadRustProofFunction(sProof, sName)
        if sPoison == "wrong-elision-site":
            sOld = sFunction
            sNew = sFunction.replace(sBlock, "", 1).replace("    if B_CONTEXT_COVERS {", sBlock + "    if B_CONTEXT_COVERS {", 1)
        elif sPoison in ("missing-final", "duplicate-final", "final-next", "final-state"):
            sOld = sBlock
            sNew = ("" if sPoison == "missing-final" else sBlock * 2 if sPoison == "duplicate-final" else
                sBlock.replace("&journalOriginal", "&recordNext.journalNext", 1) if sPoison == "final-next" else
                sBlock.replace("recordState,", "RecordState::CancelRequested,", 1))
        elif sPoison == "missing-next":
            sOld = ("        fnRequireWholeProofJournal::<B_QUANTIFIED>(\n"
                "            &recordNext.journalNext, RecordState::CancelRequested, recordSiblingState, bIncludeSibling, iCodepointIndex, iFieldIndex,\n"
                "        );\n")
            sNew = ""
        elif sPoison == "initial-present":
            sOld = "    if B_CONTEXT_COVERS {"
            sNew = sBlock + sOld
        elif sPoison == "canary":
            sOld, sNew = '"sDockerExecIX"', '"sDockerExecId"'
        elif sPoison == "transition":
            sOld, sNew = "journalOriginal.frecordApplyPureTransition(", "journalDecoy.frecordApplyPureTransition("
        elif sPoison == "early-return":
            sOld, sNew = "    if B_CONTEXT_COVERS {", "    return 1;\n    if B_CONTEXT_COVERS {"
        elif sPoison == "foreign-observer":
            sOld = "            fnRequireGroupZeroContextCovers,\n        )\n    } else {"
            sNew = sOld.replace("fnRequireGroupZeroContextCovers,", "fnRequireUniversalContextCovers,", 1)
        elif sPoison == "observer-predicate":
            sOld, sNew = "let bCase00 = listOperations.len() == 1", "let bCase00 = listOperations.len() == 2"
        elif sPoison == "constructor":
            sOld, sNew = "alloc::vec![97]", "alloc::vec![98]"
        elif sPoison == "string-index":
            sOld, sNew = "listActual[iCodepointIndex]", "listActual[0]"
        else:
            sOld, sNew = "recordField.fsReadName().as_bytes()", "JournalRecordField::State.fsReadName().as_bytes()"
        assert sFunction.count(sOld) == 1 and sNew != sOld
        sChangedProof = sProof.replace(sFunction, sFunction.replace(sOld, sNew, 1), 1)
    with pytest.raises(AssertionError):
        _fnRequireInitialOracleElisionContract(sChangedProof, dictChangedSources)


@pytest.mark.parametrize("sPoison,sOld,sNew", [
    ('selected-role', '    let recordSelected = frecordBuildProofRecord::<false>(recordState);\n',
        '    let recordSelected = frecordBuildProofRecord::<true>(recordState);\n'),
    ('selected-state', '    let recordSelected = frecordBuildProofRecord::<false>(recordState);\n',
        '    let recordSelected = frecordBuildProofRecord::<false>(recordSiblingState);\n'),
    ('sibling-role', '        listOperations.push(frecordBuildProofRecord::<true>(recordSiblingState));', '        listOperations.push(frecordBuildProofRecord::<false>(recordSiblingState));'),
    ('sibling-state', '        listOperations.push(frecordBuildProofRecord::<true>(recordSiblingState));', '        listOperations.push(frecordBuildProofRecord::<true>(recordState));'),
    ('record-order', '    listOperations.push(recordSelected);\n    if bIncludeSibling {\n        listOperations.push(frecordBuildProofRecord::<true>(recordSiblingState));\n    }', '    if bIncludeSibling {\n        listOperations.push(frecordBuildProofRecord::<true>(recordSiblingState));\n    }\n    listOperations.push(recordSelected);'),
    ('clone-instead-of-move', '    listOperations.push(recordSelected);', '    listOperations.push(recordSelected.clone());'),
    ('selected-omitted', '    listOperations.push(recordSelected);', '    core::mem::drop(recordSelected);'),
    ('selected-used-twice', '    listOperations.push(recordSelected);', '    listOperations.push(recordSelected);\n    listOperations.push(recordSelected);'),
    ('include-inverted', '    if bIncludeSibling {', '    if !bIncludeSibling {'),
    ('extra-selected-construction', '    let recordSelected = frecordBuildProofRecord::<false>(recordState);\n',
        '    let recordSelected = frecordBuildProofRecord::<false>(recordState);\n    let recordDuplicate = frecordBuildProofRecord::<false>(recordState);\n'),
    ('unconditional-sibling', '    let recordSelected = frecordBuildProofRecord::<false>(recordState);\n',
        '    let recordSelected = frecordBuildProofRecord::<false>(recordState);\n    let recordUnusedSibling = frecordBuildProofRecord::<true>(recordSiblingState);\n'),
    ('decoy-return', '    JournalV1 { listOperations }',
        '    JournalV1 { listOperations: alloc::vec![] }'),
    ('early-return', '    let recordSelected = frecordBuildProofRecord::<false>(recordState);\n',
        '    let recordSelected = frecordBuildProofRecord::<false>(recordState);\n    return JournalV1 { listOperations: alloc::vec![] };\n'),
    ('selector-assumption', '    let recordSelected = frecordBuildProofRecord::<false>(recordState);\n',
        '    let recordSelected = frecordBuildProofRecord::<false>(recordState);\n    kani::assume(bIncludeSibling);\n'),
    ('ownership-bypass', '    let recordSelected = frecordBuildProofRecord::<false>(recordState);\n',
        '    let recordSelected = frecordBuildProofRecord::<false>(recordState);\n    core::mem::forget(recordSelected);\n'),
    ('unsafe-construction', '    let recordSelected = frecordBuildProofRecord::<false>(recordState);\n',
        '    let recordSelected = unsafe { frecordBuildProofRecord::<false>(recordState) };\n'),
    ('capacity-one', 'alloc::vec::Vec::with_capacity(2)', 'alloc::vec::Vec::with_capacity(1)'),
    ('capacity-three', 'alloc::vec::Vec::with_capacity(2)', 'alloc::vec::Vec::with_capacity(3)'),
    ('second-allocation', '    let mut listOperations = alloc::vec::Vec::with_capacity(2);\n', '    let mut listOperations = alloc::vec::Vec::with_capacity(2);\n    let listUnused = alloc::vec::Vec::<JournalRecord>::with_capacity(2);\n'),
])
def test_selected_record_hoist_preserves_owned_construction_and_its_exact_inverse(sPoison, sOld, sNew):
    """Keep constructor source sensitivity separate from behavioral mutation kills."""
    pathProof = Path(__file__).resolve().parents[1] / "rust/vaibify-domain/src/operationJournal/journalProof.rs"
    sProof = pathProof.read_text(encoding="utf-8")
    sRestored = _fsRestoreSelectedRecordConstruction(sProof)
    sOriginal = _fsReadRustProofFunction(sRestored, "fjournalBuildProofJournal")
    assert hashlib.sha256(sOriginal.encode("utf-8")).hexdigest() == DICT_RETAINED_PROOF_FUNCTION_DIGESTS["fjournalBuildProofJournal"]
    sConstructor = _fsReadRustProofFunction(sProof, "fjournalBuildProofJournal")
    assert sConstructor.count(sOld) == 1 and sNew != sOld, sPoison
    sChanged = sProof.replace(sConstructor, sConstructor.replace(sOld, sNew, 1), 1)
    with pytest.raises(AssertionError):
        _fsRestoreSelectedRecordConstruction(sChanged)



def _fsRestoreReviewedOwnershipRegistryTail(sSource):
    assert type(sSource) is str
    sDeclaration = "\npub mod ownershipRegistry;\n"
    if sSource.endswith(sDeclaration):
        assert len(sSource.encode("utf-8")) == 400
        assert hashlib.sha256(sSource.encode("utf-8")).hexdigest() == "50f6d3bbed59f602601428d5b5cb191ad76abb888b17b61a56988f491eb1f2d6"
        sSource = sSource[:-len(sDeclaration)]
        assert len(sSource.encode("utf-8")) == 372
        assert hashlib.sha256(sSource.encode("utf-8")).hexdigest() == "04278133252e9359aa6a97864a162501e7c206f914e72e327d01b0026cd92f75"
    return sSource


def _fsRestoreReviewedSaveProjectionTail(sSource):
    assert type(sSource) is str
    sSource = _fsRestoreReviewedOwnershipRegistryTail(sSource)
    sDeclaration = "\npub mod workflowSaveProjection;\n"
    if sSource.endswith(sDeclaration):
        sSource = sSource[:-len(sDeclaration)]
        assert hashlib.sha256(sSource.encode("utf-8")).hexdigest() == "c1de234aeccb393cb10ca28e84673dec47d27caae6cfdcea1278709855baf2d8"
    return sSource


def _fnRequireReviewedRuntimeModuleTail(sSource):
    assert type(sSource) is str
    sSource = _fsRestoreReviewedSaveProjectionTail(sSource)
    sFieldDeclaration = "\npub mod workflowFieldTypes;\n"
    if sSource.endswith(sFieldDeclaration):
        sSource = sSource[:-len(sFieldDeclaration)]
        assert hashlib.sha256(sSource.encode("utf-8")).hexdigest() == "85e178eb74df0e20e093103946a504e0ea0a3e385484675b2b7bdd382c88f730"
    sDeclaration = "\npub mod workflowPlanning;\n"
    if sSource.endswith(sDeclaration):
        sSource = sSource[:-len(sDeclaration)]
    assert len(sSource.encode("utf-8")) == 283
    assert hashlib.sha256(sSource.encode("utf-8")).hexdigest() == "d9920612116ca1861be22dc1c2c96ada042ab6881286e21db821b6c21dec8c66"


@pytest.mark.parametrize("bWithRegistration", [False, True])
def test_initial_oracle_elision_accepts_only_the_reviewed_workflow_planning_runtime_tail(bWithRegistration):
    """Check the runtime source separately from the frozen domain proof inputs."""
    pathRoot = Path(__file__).resolve().parents[1]
    sCurrentCrate = (pathRoot / "rust/vaibify-runtime/src/lib.rs").read_text(encoding="utf-8")
    _fnRequireReviewedRuntimeModuleTail(sCurrentCrate)
    sOriginalCrate = sCurrentCrate[:283]
    sChanged = sOriginalCrate + ("\npub mod workflowPlanning;\n" if bWithRegistration else "")
    _fnRequireReviewedRuntimeModuleTail(sChanged)


@pytest.mark.parametrize("sPoison", ["unknown-module", "duplicate", "changed-declaration", "attached-code",
    "trailing-whitespace", "non-suffix", "unsafe-policy", "journal-declaration"])
def test_initial_oracle_elision_refuses_other_runtime_module_changes(sPoison):
    pathRoot = Path(__file__).resolve().parents[1]
    sCurrentCrate = (pathRoot / "rust/vaibify-runtime/src/lib.rs").read_text(encoding="utf-8")
    _fnRequireReviewedRuntimeModuleTail(sCurrentCrate)
    sOriginalCrate = sCurrentCrate[:283]
    sDeclaration = "\npub mod workflowPlanning;\n"
    dictSuffixes = {"unknown-module": "\npub mod unreviewedModule;\n",
        "duplicate": sDeclaration * 2, "changed-declaration": "\npub(crate) mod workflowPlanning;\n",
        "attached-code": sDeclaration + "pub const B_UNREVIEWED: bool = true;\n",
        "trailing-whitespace": sDeclaration + "\n"}
    sChanged = sOriginalCrate + dictSuffixes.get(sPoison, sDeclaration)
    if sPoison == "non-suffix":
        sChanged = sOriginalCrate.replace("pub mod journalBridge;", sDeclaration + "pub mod journalBridge;", 1)
    elif sPoison == "unsafe-policy":
        sChanged = sChanged.replace("#![forbid(unsafe_code)]", "#![allow(unsafe_code)]", 1)
    elif sPoison == "journal-declaration":
        sChanged = sChanged.replace("pub mod journalBridge;", "pub mod otherBridge;", 1)
    with pytest.raises(AssertionError):
        _fnRequireReviewedRuntimeModuleTail(sChanged)



@pytest.mark.parametrize("bWithWhitespace", [False, True])
def test_initial_oracle_elision_accepts_the_exact_shared_whitespace_domain_tail(bWithWhitespace):
    pathRoot = Path(__file__).resolve().parents[1]
    sProof = (pathRoot / "rust/vaibify-domain/src/operationJournal/journalProof.rs").read_text(encoding="utf-8")
    dictSources = {sPath: (pathRoot / sPath).read_text(encoding="utf-8")
        for sPath in DICT_ELISION_PRODUCTION_DIGESTS}
    sCratePath = "rust/vaibify-domain/src/lib.rs"
    dictSources[sCratePath] = _fsRestoreReviewedOwnershipIdentityDeclaration(dictSources[sCratePath])
    sCurrentCrate = dictSources[sCratePath][:329]
    assert hashlib.sha256(sCurrentCrate.encode("utf-8")).hexdigest() == "d64eb675c228fae6641dcf25e6669c8b03e2527d9154e2b4f04e7a2d978cc101"
    dictSources[sCratePath] = sCurrentCrate + ("\npub mod pythonWhitespace;\n" if bWithWhitespace else "")
    _fnRequireInitialOracleElisionContract(sProof, dictSources)


@pytest.mark.parametrize("sPoison", ["duplicate", "unknown-module", "changed-declaration", "attached-code",
    "trailing-whitespace", "wrong-order", "unsafe-policy", "journal-declaration"])
def test_initial_oracle_elision_refuses_other_shared_whitespace_tail_changes(sPoison):
    pathRoot = Path(__file__).resolve().parents[1]
    sProof = (pathRoot / "rust/vaibify-domain/src/operationJournal/journalProof.rs").read_text(encoding="utf-8")
    dictSources = {sPath: (pathRoot / sPath).read_text(encoding="utf-8")
        for sPath in DICT_ELISION_PRODUCTION_DIGESTS}
    sCratePath = "rust/vaibify-domain/src/lib.rs"
    dictSources[sCratePath] = _fsRestoreReviewedOwnershipIdentityDeclaration(dictSources[sCratePath])
    sCurrentCrate = dictSources[sCratePath][:329]
    assert hashlib.sha256(sCurrentCrate.encode("utf-8")).hexdigest() == "d64eb675c228fae6641dcf25e6669c8b03e2527d9154e2b4f04e7a2d978cc101"
    sDeclaration = "\npub mod pythonWhitespace;\n"
    dictSuffixes = {"duplicate": sDeclaration * 2, "unknown-module": "\npub mod unreviewedModule;\n",
        "changed-declaration": "\npub(crate) mod pythonWhitespace;\n",
        "attached-code": sDeclaration + "pub const B_UNREVIEWED: bool = true;\n",
        "trailing-whitespace": sDeclaration + "\n"}
    sChanged = sCurrentCrate + dictSuffixes.get(sPoison, sDeclaration)
    if sPoison == "wrong-order":
        sChanged = sCurrentCrate.replace("\npub mod workflowDependencies;\n", sDeclaration + "\npub mod workflowDependencies;\n", 1)
    elif sPoison == "unsafe-policy":
        sChanged = sChanged.replace("#![forbid(unsafe_code)]", "#![allow(unsafe_code)]", 1)
    elif sPoison == "journal-declaration":
        sChanged = sChanged.replace("pub mod operationJournal;", "pub mod otherJournal;", 1)
    dictSources[sCratePath] = sChanged
    with pytest.raises(AssertionError):
        _fnRequireInitialOracleElisionContract(sProof, dictSources)


@pytest.mark.parametrize("bWithExplanation", [False, True])
def test_initial_oracle_elision_accepts_the_exact_exit_explanation_domain_tail(bWithExplanation):
    pathRoot = Path(__file__).resolve().parents[1]
    sProof = (pathRoot / "rust/vaibify-domain/src/operationJournal/journalProof.rs").read_text(encoding="utf-8")
    dictSources = {sPath: (pathRoot / sPath).read_text(encoding="utf-8")
        for sPath in DICT_ELISION_PRODUCTION_DIGESTS}
    sCratePath = "rust/vaibify-domain/src/lib.rs"
    dictSources[sCratePath] = _fsRestoreReviewedOwnershipIdentityDeclaration(dictSources[sCratePath])
    sOriginalCrate = dictSources[sCratePath][:356]
    assert hashlib.sha256(sOriginalCrate.encode("utf-8")).hexdigest() == "e70ed9bd41cf752b269486416c160564fc256152429f333b70307a6f269cc368"
    sDeclaration = "\npub mod stepExitExplanation;\n"
    assert dictSources[sCratePath] == sOriginalCrate + sDeclaration
    dictSources[sCratePath] = sOriginalCrate + (sDeclaration if bWithExplanation else "")
    _fnRequireInitialOracleElisionContract(sProof, dictSources)


@pytest.mark.parametrize("sPoison", ["duplicate", "unknown-module", "changed-declaration", "attached-code",
    "trailing-whitespace", "wrong-order", "unsafe-policy", "journal-declaration"])
def test_initial_oracle_elision_refuses_other_exit_explanation_tail_changes(sPoison):
    pathRoot = Path(__file__).resolve().parents[1]
    sProof = (pathRoot / "rust/vaibify-domain/src/operationJournal/journalProof.rs").read_text(encoding="utf-8")
    dictSources = {sPath: (pathRoot / sPath).read_text(encoding="utf-8")
        for sPath in DICT_ELISION_PRODUCTION_DIGESTS}
    sCratePath = "rust/vaibify-domain/src/lib.rs"
    dictSources[sCratePath] = _fsRestoreReviewedOwnershipIdentityDeclaration(dictSources[sCratePath])
    sOriginalCrate = dictSources[sCratePath][:356]
    assert hashlib.sha256(sOriginalCrate.encode("utf-8")).hexdigest() == "e70ed9bd41cf752b269486416c160564fc256152429f333b70307a6f269cc368"
    sDeclaration = "\npub mod stepExitExplanation;\n"
    assert dictSources[sCratePath] == sOriginalCrate + sDeclaration
    dictSuffixes = {"duplicate": sDeclaration * 2, "unknown-module": "\npub mod unreviewedModule;\n",
        "changed-declaration": "\npub(crate) mod stepExitExplanation;\n",
        "attached-code": sDeclaration + "pub const B_UNREVIEWED: bool = true;\n",
        "trailing-whitespace": sDeclaration + "\n"}
    sChanged = sOriginalCrate + dictSuffixes.get(sPoison, sDeclaration)
    if sPoison == "wrong-order":
        sChanged = sOriginalCrate.replace("\npub mod pythonWhitespace;\n", sDeclaration + "\npub mod pythonWhitespace;\n", 1)
    elif sPoison == "unsafe-policy":
        sChanged = sChanged.replace("#![forbid(unsafe_code)]", "#![allow(unsafe_code)]", 1)
    elif sPoison == "journal-declaration":
        sChanged = sChanged.replace("pub mod operationJournal;", "pub mod otherJournal;", 1)
    dictSources[sCratePath] = sChanged
    with pytest.raises(AssertionError):
        _fnRequireInitialOracleElisionContract(sProof, dictSources)


@pytest.mark.parametrize("bWithFieldTypes", [False, True])
def test_runtime_source_accepts_the_exact_field_type_module_tail(bWithFieldTypes):
    pathRoot = Path(__file__).resolve().parents[1]
    sCurrentCrate = _fsRestoreReviewedSaveProjectionTail(
        (pathRoot / "rust/vaibify-runtime/src/lib.rs").read_text(encoding="utf-8"))
    sOriginalCrate = sCurrentCrate[:310]
    assert hashlib.sha256(sOriginalCrate.encode("utf-8")).hexdigest() == "85e178eb74df0e20e093103946a504e0ea0a3e385484675b2b7bdd382c88f730"
    sDeclaration = "\npub mod workflowFieldTypes;\n"
    assert sCurrentCrate == sOriginalCrate + sDeclaration
    _fnRequireReviewedRuntimeModuleTail(sOriginalCrate + (sDeclaration if bWithFieldTypes else ""))


@pytest.mark.parametrize("sPoison", ["duplicate", "unknown-module", "changed-declaration", "attached-code",
    "trailing-whitespace", "wrong-order", "unsafe-policy", "journal-declaration"])
def test_runtime_source_refuses_other_field_type_module_tail_changes(sPoison):
    pathRoot = Path(__file__).resolve().parents[1]
    sCurrentCrate = _fsRestoreReviewedSaveProjectionTail(
        (pathRoot / "rust/vaibify-runtime/src/lib.rs").read_text(encoding="utf-8"))
    sOriginalCrate = sCurrentCrate[:310]
    assert hashlib.sha256(sOriginalCrate.encode("utf-8")).hexdigest() == "85e178eb74df0e20e093103946a504e0ea0a3e385484675b2b7bdd382c88f730"
    sDeclaration = "\npub mod workflowFieldTypes;\n"
    assert sCurrentCrate == sOriginalCrate + sDeclaration
    dictSuffixes = {"duplicate": sDeclaration * 2, "unknown-module": "\npub mod unreviewedModule;\n",
        "changed-declaration": "\npub(crate) mod workflowFieldTypes;\n",
        "attached-code": sDeclaration + "pub const B_UNREVIEWED: bool = true;\n",
        "trailing-whitespace": sDeclaration + "\n"}
    sChanged = sOriginalCrate + dictSuffixes.get(sPoison, sDeclaration)
    if sPoison == "wrong-order":
        sChanged = sOriginalCrate.replace("\npub mod workflowPlanning;\n", sDeclaration + "\npub mod workflowPlanning;\n", 1)
    elif sPoison == "unsafe-policy":
        sChanged = sChanged.replace("#![forbid(unsafe_code)]", "#![allow(unsafe_code)]", 1)
    elif sPoison == "journal-declaration":
        sChanged = sChanged.replace("pub mod journalBridge;", "pub mod otherBridge;", 1)
    with pytest.raises(AssertionError):
        _fnRequireReviewedRuntimeModuleTail(sChanged)


@pytest.mark.parametrize("bWithSaveProjection", [False, True])
def test_runtime_source_accepts_the_exact_save_projection_module_tail(bWithSaveProjection):
    pathRoot = Path(__file__).resolve().parents[1]
    sCurrentCrate = _fsRestoreReviewedOwnershipRegistryTail(
        (pathRoot / "rust/vaibify-runtime/src/lib.rs").read_text(encoding="utf-8"))
    sOriginalCrate = sCurrentCrate[:339]
    assert hashlib.sha256(sOriginalCrate.encode("utf-8")).hexdigest() == "c1de234aeccb393cb10ca28e84673dec47d27caae6cfdcea1278709855baf2d8"
    sDeclaration = "\npub mod workflowSaveProjection;\n"
    assert sCurrentCrate == sOriginalCrate + sDeclaration
    _fnRequireReviewedRuntimeModuleTail(sOriginalCrate + (sDeclaration if bWithSaveProjection else ""))


@pytest.mark.parametrize("sPoison", ["duplicate", "unknown-module", "changed-declaration", "attached-code",
    "trailing-whitespace", "wrong-order", "unsafe-policy", "journal-declaration"])
def test_runtime_source_refuses_other_save_projection_module_tail_changes(sPoison):
    pathRoot = Path(__file__).resolve().parents[1]
    sCurrentCrate = _fsRestoreReviewedOwnershipRegistryTail(
        (pathRoot / "rust/vaibify-runtime/src/lib.rs").read_text(encoding="utf-8"))
    sOriginalCrate = sCurrentCrate[:339]
    assert hashlib.sha256(sOriginalCrate.encode("utf-8")).hexdigest() == "c1de234aeccb393cb10ca28e84673dec47d27caae6cfdcea1278709855baf2d8"
    sDeclaration = "\npub mod workflowSaveProjection;\n"
    assert sCurrentCrate == sOriginalCrate + sDeclaration
    dictSuffixes = {"duplicate": sDeclaration * 2, "unknown-module": "\npub mod unreviewedModule;\n",
        "changed-declaration": "\npub(crate) mod workflowSaveProjection;\n",
        "attached-code": sDeclaration + "pub const B_UNREVIEWED: bool = true;\n",
        "trailing-whitespace": sDeclaration + "\n"}
    sChanged = sOriginalCrate + dictSuffixes.get(sPoison, sDeclaration)
    if sPoison == "wrong-order":
        sChanged = sOriginalCrate.replace("\npub mod workflowFieldTypes;\n", sDeclaration + "\npub mod workflowFieldTypes;\n", 1)
    elif sPoison == "unsafe-policy":
        sChanged = sChanged.replace("#![forbid(unsafe_code)]", "#![allow(unsafe_code)]", 1)
    elif sPoison == "journal-declaration":
        sChanged = sChanged.replace("pub mod journalBridge;", "pub mod otherBridge;", 1)
    with pytest.raises(AssertionError):
        _fnRequireReviewedRuntimeModuleTail(sChanged)


@pytest.mark.parametrize("sPoison", ["current", "historical", "duplicate", "unknown-module",
    "private-declaration", "wrong-position", "attached-code", "trailing-whitespace",
    "unsafe-policy", "no-std", "journal-declaration", "other-module"])
def testInitialOracleElisionKeepsExactReviewedOwnershipRegistrationBoundary(sPoison):
    pathRoot = Path(__file__).resolve().parents[1]
    sProof = (pathRoot / "rust/vaibify-domain/src/operationJournal/journalProof.rs").read_text(encoding="utf-8")
    dictSources = {sPath: (pathRoot / sPath).read_text(encoding="utf-8")
        for sPath in DICT_ELISION_PRODUCTION_DIGESTS}
    sCratePath = "rust/vaibify-domain/src/lib.rs"
    sCurrent = dictSources[sCratePath]
    sDeclaration = "\npub mod ownershipIdentity;\n"
    assert sCurrent.count(sDeclaration) == 1 and sCurrent.index(sDeclaration) == 257
    dictChanged = {
        "current": sCurrent,
        "historical": sCurrent.replace(sDeclaration, "", 1),
        "duplicate": sCurrent.replace(sDeclaration, sDeclaration * 2, 1),
        "unknown-module": sCurrent.replace(sDeclaration, "\npub mod unreviewedModule;\n", 1),
        "private-declaration": sCurrent.replace(sDeclaration, "\npub(crate) mod ownershipIdentity;\n", 1),
        "wrong-position": sCurrent.replace(sDeclaration, "", 1) + sDeclaration,
        "attached-code": sCurrent.replace(sDeclaration, sDeclaration + "pub const B_UNREVIEWED: bool = true;\n", 1),
        "trailing-whitespace": sCurrent + "\n",
        "unsafe-policy": sCurrent.replace("#![forbid(unsafe_code)]", "#![allow(unsafe_code)]", 1),
        "no-std": sCurrent.replace("#![no_std]\n", "", 1),
        "journal-declaration": sCurrent.replace("pub mod operationJournal;", "pub mod otherJournal;", 1),
        "other-module": sCurrent.replace("pub mod resourceIdentity;", "pub mod otherIdentity;", 1),
    }
    dictSources[sCratePath] = dictChanged[sPoison]
    if sPoison in {"current", "historical"}:
        _fnRequireInitialOracleElisionContract(sProof, dictSources)
    else:
        with pytest.raises(AssertionError):
            _fnRequireInitialOracleElisionContract(sProof, dictSources)



def testRetainOnlyTheReviewedBrowserSessionGetter():
    pathRoot = Path(__file__).resolve().parents[1]
    sProof = (pathRoot / "rust/vaibify-domain/src/operationJournal/journalProof.rs").read_text(encoding="utf-8")
    dictSources = {sPath: (pathRoot / sPath).read_text(encoding="utf-8")
        for sPath in DICT_ELISION_PRODUCTION_DIGESTS}
    sPath = "rust/vaibify-domain/src/resourceIdentity.rs"
    sCurrent = dictSources[sPath]
    sGetter = "    pub fn fsBorrowSessionId(&self) -> &str { &self.0 }\n"
    assert sCurrent.count(sGetter) == 1
    sOriginal = sCurrent.replace(sGetter, "", 1)
    assert hashlib.sha256(sOriginal.encode("utf-8")).hexdigest() == DICT_ELISION_PRODUCTION_DIGESTS[sPath]
    _fnRequireInitialOracleElisionContract(sProof, dictSources)
    dictSources[sPath] = sOriginal
    _fnRequireInitialOracleElisionContract(sProof, dictSources)
    for sChanged in (
        sCurrent.replace(sGetter, sGetter.replace("&self.0", '""'), 1),
        sOriginal + sGetter,
        sCurrent + sGetter,
        sCurrent.replace("BrowserSessionIdentity(String)", "BrowserSessionIdentity(u64)", 1),
    ):
        dictSources[sPath] = sChanged
        with pytest.raises(AssertionError):
            _fnRequireInitialOracleElisionContract(sProof, dictSources)


def test_runtime_source_restores_the_exact_ownership_registry_tail():
    pathRoot = Path(__file__).resolve().parents[1]
    sCurrentCrate = (pathRoot / "rust/vaibify-runtime/src/lib.rs").read_text(encoding="utf-8")
    assert len(sCurrentCrate.encode("utf-8")) == 400
    assert hashlib.sha256(sCurrentCrate.encode("utf-8")).hexdigest() == "50f6d3bbed59f602601428d5b5cb191ad76abb888b17b61a56988f491eb1f2d6"
    sHistoricalCrate = _fsRestoreReviewedOwnershipRegistryTail(sCurrentCrate)
    assert sHistoricalCrate == sCurrentCrate[:372]
    assert len(sHistoricalCrate.encode("utf-8")) == 372
    assert hashlib.sha256(sHistoricalCrate.encode("utf-8")).hexdigest() == "04278133252e9359aa6a97864a162501e7c206f914e72e327d01b0026cd92f75"
    assert _fsRestoreReviewedSaveProjectionTail(sCurrentCrate) == sCurrentCrate[:339]
    assert len(sCurrentCrate[:283].encode("utf-8")) == 283
    assert hashlib.sha256(sCurrentCrate[:283].encode("utf-8")).hexdigest() == "d9920612116ca1861be22dc1c2c96ada042ab6881286e21db821b6c21dec8c66"
    for iLength in (283, 310, 339, 372, 400):
        _fnRequireReviewedRuntimeModuleTail(sCurrentCrate[:iLength])


def test_runtime_source_refuses_unreviewed_ownership_registry_tails():
    pathRoot = Path(__file__).resolve().parents[1]
    sCurrentCrate = (pathRoot / "rust/vaibify-runtime/src/lib.rs").read_text(encoding="utf-8")
    sDeclaration = "\npub mod ownershipRegistry;\n"
    dictChanged = {
        "duplicate": sCurrentCrate + sDeclaration,
        "unknown-module": sCurrentCrate.replace(sDeclaration, "\npub mod unreviewedModule;\n", 1),
        "private-declaration": sCurrentCrate.replace(sDeclaration, "\npub(crate) mod ownershipRegistry;\n", 1),
        "wrong-position": sCurrentCrate[:339] + sDeclaration + "\npub mod workflowSaveProjection;\n",
        "attached-code": sCurrentCrate + "pub const B_UNREVIEWED: bool = true;\n",
        "trailing-whitespace": sCurrentCrate + "\n",
        "missing-planning": sCurrentCrate.replace("\npub mod workflowPlanning;\n", "", 1),
        "unsafe-policy": sCurrentCrate.replace("#![forbid(unsafe_code)]", "#![allow(unsafe_code)]", 1),
        "journal-declaration": sCurrentCrate.replace("pub mod journalBridge;", "pub mod otherBridge;", 1),
    }
    for sChanged in dictChanged.values():
        with pytest.raises(AssertionError):
            _fnRequireReviewedRuntimeModuleTail(sChanged)
