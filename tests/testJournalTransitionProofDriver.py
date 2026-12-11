"""Independent synthetic twenty-harness controls, never actual Kani proofs."""
import copy
import errno
import json
import re
import resource
import subprocess
import sys
from pathlib import Path

import pytest

from tools import checkJournalTransitionProof

S_EXPECTED_LOOP_UNWINDSET = "_RINvXs2J_NtNtCs8xvirJzNMvV_4core5slice4iterINtB7_4IterNtNtCskHxFLrtx9TZ_14vaibify_domain16operationJournal13JournalRecordENtNtNtNtBb_4iter6traits8iterator8Iterator4findNCNvMs5_NtBS_18journalTransitionsNtBS_9JournalV126frecordApplyPureTransition0EBU_.0:3,_RINvXNvMNtCs6xMQmN1AWUs_5alloc5sliceSp9to_vec_inNtNtCskHxFLrtx9TZ_14vaibify_domain16operationJournal13JournalRecordNtB3_10ConvertVec6to_vecNtNtB8_5alloc6GlobalEBO_.0:3,_RINvXNvMNtCs6xMQmN1AWUs_5alloc5sliceSp9to_vec_inNtNtCskHxFLrtx9TZ_14vaibify_domain16operationJournal12PythonStringNtB3_10ConvertVec6to_vecNtNtB8_5alloc6GlobalEBO_.0:8,_RINvNtCs8xvirJzNMvV_4core3ptr9drop_glueSNtNtCskHxFLrtx9TZ_14vaibify_domain16operationJournal13JournalRecordEBG_.0:3,_RINvNtCs8xvirJzNMvV_4core3ptr9drop_glueSNtNtCskHxFLrtx9TZ_14vaibify_domain16operationJournal12PythonStringEBG_.0:8"

TA_SYNTHETIC_LOOP_ROWS = (
    ("_RINvXs2J_NtNtCs8xvirJzNMvV_4core5slice4iterINtB7_4IterNtNtCskHxFLrtx9TZ_14vaibify_domain16operationJournal13JournalRecordENtNtNtNtBb_4iter6traits8iterator8Iterator4findNCNvMs5_NtBS_18journalTransitionsNtBS_9JournalV126frecordApplyPureTransition0EBU_.0", 3, "<core::slice::Iter<'_, operationJournal::JournalRecord> as core::iter::Iterator>::find::<{closure@rust/vaibify-domain/src/operationJournal/journalTransitions.rs:253:67: 253:84}>", "/core/src/slice/iter/macros.rs", 343),
    ("_RINvXNvMNtCs6xMQmN1AWUs_5alloc5sliceSp9to_vec_inNtNtCskHxFLrtx9TZ_14vaibify_domain16operationJournal13JournalRecordNtB3_10ConvertVec6to_vecNtNtB8_5alloc6GlobalEBO_.0", 3, "<operationJournal::JournalRecord as alloc::slice::<impl [T]>::to_vec_in::ConvertVec>::to_vec::<alloc::alloc::Global>", "/alloc/src/slice.rs", 430),
    ("_RINvXNvMNtCs6xMQmN1AWUs_5alloc5sliceSp9to_vec_inNtNtCskHxFLrtx9TZ_14vaibify_domain16operationJournal12PythonStringNtB3_10ConvertVec6to_vecNtNtB8_5alloc6GlobalEBO_.0", 8, "<operationJournal::PythonString as alloc::slice::<impl [T]>::to_vec_in::ConvertVec>::to_vec::<alloc::alloc::Global>", "/alloc/src/slice.rs", 430),
    ("_RINvNtCs8xvirJzNMvV_4core3ptr9drop_glueSNtNtCskHxFLrtx9TZ_14vaibify_domain16operationJournal13JournalRecordEBG_.0", 3, "core::ptr::drop_glue::<[operationJournal::JournalRecord]>", "/core/src/ptr/mod.rs", 848),
    ("_RINvNtCs8xvirJzNMvV_4core3ptr9drop_glueSNtNtCskHxFLrtx9TZ_14vaibify_domain16operationJournal12PythonStringEBG_.0", 8, "core::ptr::drop_glue::<[operationJournal::PythonString]>", "/core/src/ptr/mod.rs", 848),
)

S_SYNTHETIC_RUSTC = "synthetic nightly compiler, not an installed-tool observation"
BA_SYNTHETIC_ENCODING_HEADER = b"Running with 12 object bits, 52 offset bits (user-specified)\n"
SA_HARNESSES = tuple("operationJournal::journalProof::fnCancelBaselineCase" + str(iCase).zfill(2)
    for iCase in range(20))
S_MUTANT_HARNESS = "operationJournal::journalProof::fnCancelCase00"
BA_SYNTHETIC_MUTANT_ENCODING = ("Checking harness " + S_MUTANT_HARNESS + "...\n").encode() + BA_SYNTHETIC_ENCODING_HEADER
TA_EXPECTED_CASES = (
    (0, None), (1, None), (2, None), (3, None),
    (0, 0), (0, 1), (0, 2), (0, 3),
    (1, 0), (1, 1), (1, 2), (1, 3),
    (2, 0), (2, 1), (2, 2), (2, 3),
    (3, 0), (3, 1), (3, 2), (3, 3),
)
SA_PRESERVATION = (
    "cancel-preserves-operation-identity", "cancel-preserves-record-state",
    "cancel-preserves-required-metadata", "cancel-preserves-optional-metadata",
    "cancel-preserves-holder-identity", "cancel-preserves-absent-holder-fields",
    "cancel-preserves-whole-field-set", "cancel-preserves-field-order", "cancel-preserves-record-count",
)
SA_ALL_ASSERTIONS = SA_PRESERVATION + ("cancel-preserves-write-intent", "cancel-requires-in-flight")


def _fbaBuildSyntheticLoopStatus(bCut=False):
    listRows = []
    for sIdentifier, iBound, sFunction, sSuffix, iLine in TA_SYNTHETIC_LOOP_ROWS:
        listRows.append(("Not unwinding" if bCut else "Unwinding") + " loop " + sIdentifier
            + " iteration " + str(iBound if bCut else 1)
            + " file /toolchain/lib/rustlib/src/rust/library" + sSuffix + " line " + str(iLine)
            + " column 1 function " + sFunction + " thread 0\n")
    baSections = b"".join(("Checking harness " + sHarness + "...\n").encode()
        + BA_SYNTHETIC_ENCODING_HEADER for sHarness in SA_HARNESSES)
    return baSections + "".join(listRows).encode("utf-8")


def _fdictBuildSyntheticExport():
    dictLocation = {"file": "rust/vaibify-domain/src/operationJournal/journalProof.rs", "line": "99", "column": "5"}
    dictExport = {
        "metadata": {"version": "1.0", "kani_version": "0.68.0", "target": "x86_64-unknown-linux-gnu"},
        "project": {"crate_name": ["vaibify_domain"], "workspace_root": "/owned/fixture"},
        "tools": {"kani": "0.68.0", "rustc": S_SYNTHETIC_RUSTC, "cbmc": "6.11.0"},
        "harness_metadata": [], "error_details": [], "property_details": [], "cbmc": [],
        "verification_results": {"summary": {"total_harnesses": 20, "executed": 20, "status": "completed",
            "successful": 20, "failed": 0, "duration_ms": 530}, "results": []},
        "coverage": {"enabled": False},
    }
    for iCase, tContext in enumerate(TA_EXPECTED_CASES):
        sHarness = SA_HARNESSES[iCase]
        sStateAssertion = "cancel-preserves-write-intent" if tContext[0] == 1 else "cancel-requires-in-flight"
        listChecks = [{"id": iIndex, "status": "Success", "description": sName,
            "category": "assertion", "location": dict(dictLocation)}
            for iIndex, sName in enumerate(SA_PRESERVATION + (sStateAssertion,), 1)]
        sContext = ("selected=" + str(tContext[0]) + ";sibling=" + ("none" if tContext[1] is None else str(tContext[1]))
            + ";records=" + ("1" if tContext[1] is None else "2"))
        listChecks += [
            {"id": 11, "status": "Success", "description": "cancel-case-" + str(iCase).zfill(2) + "-preserved",
             "category": "assertion", "location": dict(dictLocation)},
            {"id": 12, "status": "Satisfied", "description": "cancel-case-" + str(iCase).zfill(2) + "-entered:" + sContext,
             "category": "cover", "location": dict(dictLocation)},
            {"id": 13, "status": "Success", "description": "cancel-comparison-rejects-wrong-final-codepoint",
             "category": "assertion", "location": dict(dictLocation)},
            {"id": 14, "status": "Satisfied", "description": "cancel-comparison-index-12-entered",
             "category": "cover", "location": dict(dictLocation)},
        ]
        listChecks += [{"id": 15 + iField, "status": "Satisfied",
            "description": "cancel-field-index-" + str(iField) + "-entered",
            "category": "cover", "location": dict(dictLocation)} for iField in range(7)]
        dictExport["harness_metadata"].append({"pretty_name": sHarness, "crate_name": "vaibify_domain",
            "attributes": {"kind": "Proof", "should_panic": False}, "source": dict(dictLocation)})
        dictExport["error_details"].append({"harness_id": sHarness, "has_errors": False})
        dictExport["property_details"].append({"harness_id": sHarness, "property_details": {
            "total_properties": 21, "passed": 12, "failed": 0, "unreachable": 0, "undetermined": 0,
            "solver_error": 0, "satisfied": 9, "unsatisfiable": 0, "covered": 0, "uncovered": 0}})
        dictExport["cbmc"].append({"harness_id": sHarness, "cbmc_metadata": {"version": "6.11.0"},
            "configuration": {"object_bits": 12, "solver": "cadical"}})
        dictExport["verification_results"]["results"].append({"harness_id": sHarness,
            "status": "Success", "duration_ms": 17 + iCase, "checks": listChecks})
    return dictExport


def _fdictBuildSyntheticCapture():
    return {"iExitCode": 0, "bTimedOut": False, "sCaptureError": "",
            "bDirectChildReaped": True, "bOwnedProcessGroupAbsent": True}


def _fdictBuildSyntheticCaseZeroExport():
    dictExport = _fdictBuildSyntheticExport()
    dictLocation = {"file": "rust/vaibify-domain/src/operationJournal/journalProof.rs", "line": "199", "column": "5"}
    listChecks = [{"id": iIndex, "status": "Success", "description": sName,
        "category": "assertion", "location": dict(dictLocation)}
        for iIndex, sName in enumerate(SA_PRESERVATION + ("cancel-requires-in-flight",), 1)]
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
    dictExport["verification_results"]["results"][0].update(harness_id=S_MUTANT_HARNESS, checks=listChecks)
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
    assert dictActual["iProperties"] == 420 and dictActual["listConcreteInputs"] == []
    assert [dictCase["iCase"] for dictCase in dictActual["listCases"]] == list(range(20))
    assert dictActual["listHarnesses"] == [{"sHarness": sHarness, "bFailed": False,
        "dictCaseContext": {"iCase": iCase, "iSelectedState": tContext[0], "iSiblingState": tContext[1],
            "bIncludeSibling": tContext[1] is not None, "iRecords": 1 if tContext[1] is None else 2},
        "iProperties": 21, "iMeasuredDurationMilliseconds": 17 + iCase}
        for iCase, (sHarness, tContext) in enumerate(zip(SA_HARNESSES, TA_EXPECTED_CASES))]
    assert all("bFailed" not in dictCase and "iMeasuredDurationMilliseconds" not in dictCase
               for dictCase in dictActual["listCases"])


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
        dictExport["property_details"][0]["property_details"].update(passed=11, unreachable=1)
    elif sPoison == "unwind-failure":
        listChecks[9].update(status="Failure", category="unwind", description="unwinding assertion loop 0")
        dictExport["property_details"][0]["property_details"].update(passed=11, failed=1)
    elif sPoison == "unknown-property":
        listChecks[9]["status"] = "Unknown"
        dictExport["property_details"][0]["property_details"].update(passed=11, undetermined=1)
    elif sPoison == "missing-checks":
        listChecks.clear()
    elif sPoison == "count-mismatch":
        dictExport["property_details"][0]["property_details"]["passed"] = 11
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
        ("16", "fnCancelBaselineCase" + str(iCase).zfill(2)) for iCase in range(20)] + [("16", "fnCancelCase00")]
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


@pytest.mark.parametrize("iCase,sMissing", [(iCase, sName)
    for iCase, tContext in enumerate(TA_EXPECTED_CASES)
    for sName in SA_PRESERVATION + (("cancel-preserves-write-intent" if tContext[0] == 1
                                   else "cancel-requires-in-flight"),)])
def test_synthetic_typed_proof_requires_each_independent_literal_property(iCase, sMissing):
    dictExport = _fdictBuildSyntheticExport()
    for dictCheck in dictExport["verification_results"]["results"][iCase]["checks"]:
        if dictCheck["description"] == sMissing:
            dictCheck["description"] = "unrelated successful property"
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(), "baseline", _fbaBuildSyntheticLoopStatus(), S_SYNTHETIC_RUSTC)


@pytest.mark.parametrize("iCase", range(20))
def test_every_case_individually_requires_its_exact_selected_sibling_and_presence_context(iCase):
    dictExport = _fdictBuildSyntheticExport()
    dictCover = dictExport["verification_results"]["results"][iCase]["checks"][11]
    dictCover["description"] = dictCover["description"].replace(";records=", ";wrong-records=")
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(), "baseline", _fbaBuildSyntheticLoopStatus(), S_SYNTHETIC_RUSTC)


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
    listChecks = dictExport["verification_results"]["results"][iCase]["checks"]
    dictCounts = dictExport["property_details"][iCase]["property_details"]
    dictCover = listChecks[11]
    dictCase = listChecks[10]
    if sPoison == "missing-cover":
        listChecks.remove(dictCover)
        dictCounts.update(total_properties=20, satisfied=8)
    elif sPoison == "duplicate-cover":
        listChecks.append({**dictCover, "id": 54})
        dictCounts.update(total_properties=22, satisfied=10)
    elif sPoison == "extra-cover":
        listChecks.append({**dictCover, "id": 54, "description": "cancel-case-20-entered"})
        dictCounts.update(total_properties=22, satisfied=10)
    elif sPoison == "wrong-cover-class":
        dictCover["category"] = "assertion"
    elif sPoison == "unsatisfied-cover":
        dictCover["status"] = "Unsatisfiable"
        dictCounts.update(satisfied=8, unsatisfiable=1)
    elif sPoison == "unreachable-cover":
        dictCover["status"] = "Unreachable"
        dictCounts.update(satisfied=8, unreachable=1)
    elif sPoison == "wrong-cover-source":
        dictCover["location"]["file"] = "unrelated.rs"
    elif sPoison == "missing-case-assertion":
        listChecks.remove(dictCase)
        dictCounts.update(total_properties=20, passed=11)
    elif sPoison == "unreachable-case-assertion":
        dictCase["status"] = "Unreachable"
        dictCounts.update(passed=11, unreachable=1)
    elif sPoison == "wrong-case-source":
        dictCase["location"]["file"] = "unrelated.rs"
    elif sPoison == "wrong-case-label":
        dictCase["description"] = "cancel-case-20-preserved"
    else:
        for dictCheck in listChecks:
            if dictCheck["category"] == "assertion":
                dictCheck["status"] = "Unreachable"
        dictCounts.update(passed=0, unreachable=12)
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(), "baseline", _fbaBuildSyntheticLoopStatus(), S_SYNTHETIC_RUSTC)


@pytest.mark.parametrize("sRows", ["harness_metadata", "error_details", "property_details", "cbmc", "results"])
@pytest.mark.parametrize("sPoison", ["missing", "duplicate", "extra", "wrong-identity"])
def test_every_export_family_requires_the_exact_single_baseline_harness_identity(sRows, sPoison):
    dictExport = _fdictBuildSyntheticExport()
    listRows = dictExport["verification_results"]["results"] if sRows == "results" else dictExport[sRows]
    sKey = "pretty_name" if sRows == "harness_metadata" else "harness_id"
    if sPoison == "missing":
        listRows.pop()
    elif sPoison == "duplicate":
        listRows.append(copy.deepcopy(listRows[0]))
    elif sPoison == "extra":
        listRows.append({**copy.deepcopy(listRows[0]), sKey: "unrelated::fnOther"})
    else:
        listRows[-1][sKey] = "unrelated::fnOther"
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
    assert len(dictActual["listHarnesses"]) == 20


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
        "b", "a", "helper", "tb", "ta", "p", "f", "xb", "xa",
        "sState", "sKind", "sTarget", "sPreparedIso", "sInFlightIso", "sDockerExecId", "iHolderPid", "a",
    ]
    assert ["".join(chr(iCodepoint) for iCodepoint in iaValue) for iaValue in listActual] == saExpected
    assert "PythonString::fsCreateFromUnicode" not in sProof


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
    listChecks = dictExport["verification_results"]["results"][iCase]["checks"]
    iIndex = 11 if sMissing == "entry-context" else 10
    listChecks.pop(iIndex)
    dictCounts = dictExport["property_details"][iCase]["property_details"]
    dictCounts["total_properties"] -= 1
    dictCounts["satisfied" if sMissing == "entry-context" else "passed"] -= 1
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(), "baseline", _fbaBuildSyntheticLoopStatus(), S_SYNTHETIC_RUSTC)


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
def test_five_loop_status_records_actual_cut_or_observed_no_cut(bCut):
    dictActual = checkJournalTransitionProof.fdictReadProof(_fdictBuildSyntheticExport(),
        _fdictBuildSyntheticCapture(), "baseline", _fbaBuildSyntheticLoopStatus(bCut), S_SYNTHETIC_RUSTC)
    dictEvidence = dictActual["dictLoopUnwindEvidence"]
    assert dictEvidence["iConfiguredDefaultUnwind"] == 16
    assert [(dictLoop["iConfiguredBound"], dictLoop["iMaximumObservedIteration"], dictLoop["bEffectiveCutObserved"],
             dictLoop["sObservation"]) for dictLoop in dictEvidence["listLoops"]] == [
        (iBound, iBound if bCut else 1, bCut, "EFFECTIVE_CUT_AT_CONFIGURED_BOUND" if bCut else "TARGET_OBSERVED_NO_CUT")
        for iBound in (3, 3, 8, 3, 8)]


@pytest.mark.parametrize("bOneTargetOnly", [False, True])
def test_absent_target_status_is_not_natural_exit_evidence(bOneTargetOnly):
    listRows = _fbaBuildSyntheticLoopStatus().splitlines(keepends=True)
    baStatus = b"".join(baRow for baRow in listRows if baRow.startswith((b"Checking harness ", b"Running with ")))
    if bOneTargetOnly:
        baStatus += next(baRow for baRow in listRows if baRow.startswith(b"Unwinding loop "))
    with pytest.raises(checkJournalTransitionProof.JournalProofError, match="All five targeted"):
        checkJournalTransitionProof.fdictReadProof(_fdictBuildSyntheticExport(), _fdictBuildSyntheticCapture(),
            "baseline", baStatus, S_SYNTHETIC_RUSTC)


@pytest.mark.parametrize("sPoison", ["wrong-id", "wrong-type", "wrong-source", "wrong-cut", "wrong-max", "unwind-at-cut", "past-cut", "malformed-target-status"])
def test_five_loop_override_cannot_claim_a_changed_or_unapplied_bound(sPoison):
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


def test_insufficient_five_loop_bound_never_turns_unwinding_failure_into_proof():
    dictExport = _fdictBuildSyntheticExport()
    dictExport["verification_results"]["results"][0]["checks"][0].update(
        status="Failure", category="unwind", description="unwinding assertion loop 0")
    dictExport["property_details"][0]["property_details"].update(passed=11, failed=1)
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


@pytest.mark.parametrize("iMissing", range(5))
def test_every_target_including_both_provisional_drops_must_be_observed(iMissing):
    listRows = _fbaBuildSyntheticLoopStatus().splitlines(keepends=True)
    sIdentifier = TA_SYNTHETIC_LOOP_ROWS[iMissing][0]
    listRows = [baRow for baRow in listRows if sIdentifier.encode() not in baRow]
    with pytest.raises(checkJournalTransitionProof.JournalProofError, match="All five targeted"):
        checkJournalTransitionProof.fdictReadProof(_fdictBuildSyntheticExport(), _fdictBuildSyntheticCapture(),
            "baseline", b"".join(listRows), S_SYNTHETIC_RUSTC)


def test_optional_reported_maximum_is_checked_and_not_invented_when_absent():
    baStatus = _fbaBuildSyntheticLoopStatus(True).replace(b"iteration 3 file", b"iteration 3 (3 max) file", 1)
    dictActual = checkJournalTransitionProof.fdictReadLoopBoundEvidence(baStatus, b"")
    assert [dictLoop["optionaliReportedMaximum"] for dictLoop in dictActual["listLoops"]] == [3, None, None, None, None]
    dictWithout = checkJournalTransitionProof.fdictReadLoopBoundEvidence(_fbaBuildSyntheticLoopStatus(), b"")
    assert all(dictLoop["optionaliReportedMaximum"] is None for dictLoop in dictWithout["listLoops"])


@pytest.mark.parametrize("iCase", range(20))
@pytest.mark.parametrize("sPoison", ["missing-cover", "unreachable-cover", "unsatisfied-cover", "missing-assertion", "unreachable-assertion", "failed-assertion"])
def test_quantified_comparison_requires_its_independent_wrong_final_control(iCase, sPoison):
    dictExport = _fdictBuildSyntheticExport()
    listChecks = dictExport["verification_results"]["results"][iCase]["checks"]
    dictCounts = dictExport["property_details"][iCase]["property_details"]
    dictControl = listChecks[13] if sPoison.endswith("cover") else listChecks[12]
    if sPoison.startswith("missing"):
        listChecks.remove(dictControl)
        dictCounts["total_properties"] -= 1
        dictCounts["satisfied" if sPoison.endswith("cover") else "passed"] -= 1
    elif sPoison == "unreachable-cover":
        dictControl["status"] = "Unreachable"
        dictCounts.update(satisfied=8, unreachable=1)
    elif sPoison == "unsatisfied-cover":
        dictControl["status"] = "Unsatisfiable"
        dictCounts.update(satisfied=8, unsatisfiable=1)
    elif sPoison == "unreachable-assertion":
        dictControl["status"] = "Unreachable"
        dictCounts.update(passed=11, unreachable=1)
    else:
        dictControl["status"] = "Failure"
        dictCounts.update(passed=11, failed=1)
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(),
            "baseline", _fbaBuildSyntheticLoopStatus(), S_SYNTHETIC_RUSTC)


def test_proof_index_is_unrestricted_and_never_added_to_mutant_inputs():
    pathProof = Path(__file__).resolve().parents[1] / "rust/vaibify-domain/src/operationJournal/journalProof.rs"
    sProof = pathProof.read_text(encoding="utf-8")
    listBodies = re.findall(r"fn fnCancelBaselineCase\d{2}\(\) \{\n(.*?)\n\}", sProof, re.DOTALL)
    sMutant = sProof.split("fn fnCancelCase00() {", 1)[1]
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
    dictActual = checkJournalTransitionProof.fdictReadProof(dictExport, dictCapture, sVariant,
        baBody, S_SYNTHETIC_RUSTC, baStderr=baSections)
    assert dictActual["sOutcome"] == "PASS"
    assert dictActual["dictEncodingEvidence"] == {"iObjectBits": 12, "iOffsetBits": 52,
        "listHarnesses": [{"sHarness": sHarness, "sStream": "stderr",
            "sObservedHeader": "Running with 12 object bits, 52 offset bits (user-specified)"}
            for sHarness in (SA_HARNESSES if sVariant == "baseline" else (S_MUTANT_HARNESS,))]}


@pytest.mark.parametrize("iCase", range(20))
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
        baRaw = baRaw.replace(baSection + BA_SYNTHETIC_ENCODING_HEADER, baSection, 1)
        baOtherSection = ("Checking harness " + SA_HARNESSES[(iCase + 1) % 20] + "...\n").encode()
        baRaw = baRaw.replace(baOtherSection + BA_SYNTHETIC_ENCODING_HEADER,
            baOtherSection + BA_SYNTHETIC_ENCODING_HEADER * 2, 1)
    else:
        baRaw = BA_SYNTHETIC_ENCODING_HEADER + baRaw
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(_fdictBuildSyntheticExport(),
            _fdictBuildSyntheticCapture(), "baseline", baRaw, S_SYNTHETIC_RUSTC)


def test_complete_encoding_sections_may_arrive_in_a_different_harness_order():
    baSections = b"".join(("Checking harness " + sHarness + "...\n").encode()
        + BA_SYNTHETIC_ENCODING_HEADER for sHarness in reversed(SA_HARNESSES))
    baLoops = b"".join(baRow for baRow in _fbaBuildSyntheticLoopStatus().splitlines(keepends=True)
        if baRow.startswith(b"Unwinding loop "))
    dictActual = checkJournalTransitionProof.fdictReadProof(_fdictBuildSyntheticExport(),
        _fdictBuildSyntheticCapture(), "baseline", baSections + baLoops, S_SYNTHETIC_RUSTC)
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
    listChecks = dictExport["verification_results"]["results"][iCase]["checks"]
    dictCover = listChecks[14 + iField]
    if sPoison == "missing":
        listChecks.remove(dictCover)
    elif sPoison == "duplicate":
        listChecks.append({**dictCover, "id": 90})
    elif sPoison == "wrong-label":
        dictCover["description"] = "cancel-field-index-7-entered"
    elif sPoison == "wrong-source":
        dictCover["location"]["file"] = "different.rs"
    else:
        dictCover["status"] = {"unreachable": "Unreachable", "unsatisfiable": "Unsatisfiable",
            "solver-error": "Error", "unknown": "Unknown"}[sPoison]
    dictCounts = dictExport["property_details"][iCase]["property_details"]
    dictCounts.update(total_properties=len(listChecks), passed=0, satisfied=0, unreachable=0,
        unsatisfiable=0, solver_error=0, undetermined=0)
    dictNames = {"Success": "passed", "Satisfied": "satisfied", "Unreachable": "unreachable",
        "Unsatisfiable": "unsatisfiable", "Error": "solver_error", "Unknown": "undetermined"}
    for dictCheck in listChecks:
        dictCounts[dictNames[dictCheck["status"]]] += 1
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
    sStateSelector = sProof.split("fn frecordChooseProofState(iState: u8) -> RecordState {", 1)[1].split("fn fjournalBuildProofJournal<", 1)[0]
    assert re.findall(r"([0-9]+) => RecordState::(\w+)", sStateSelector) == [
        ("0", "Prepared"), ("1", "InFlight"), ("2", "CancelRequested")]
    assert "_ => RecordState::NeedsReconciliation," in sStateSelector
    assert "recordState: frecordChooseProofState(I_STATE)," in sProof
    sExpectedFields = sProof.split("let listExpectedFields = [", 1)[1].split("];", 1)[0]
    assert re.findall(r'"([^"\n]+)"', sExpectedFields) == [
        "sState", "sKind", "sTarget", "sPreparedIso", "sInFlightIso", "sDockerExecId", "iHolderPid"]
    assert 'kani::assert(recordOperation.flistBorrowFieldNames().len() == 7, "cancel-preserves-whole-field-set");' in sProof
    assert 'kani::assert(listExpectedFields.len() <= 256, "cancel-field-domain-complete");' in sProof
    assert "iFieldIndex >= listExpectedFields.len() || fbProofStringEquals::<B_QUANTIFIED>(" in sProof
    assert "for (iIndex, sField) in listExpectedFields.iter().enumerate()" in sProof
    assert "if I_STATE == 1 {" in sProof
    assert "if B_QUANTIFIED && iCodepointIndex == 12 {" in sProof
    assert '&journalOriginal.flistBorrowOperations()[0].flistBorrowFieldNames()[5],' in sProof
    assert '"sDockerExecIX", iCodepointIndex,' in sProof
    assert sProof.count("journalOriginal.frecordApplyPureTransition(") == 1
    assert "&sOperationId, PureJournalTransition::RequestCancel," in sProof
    assert sProof.count("&journalOriginal, recordState, recordSiblingState, iCodepointIndex, iFieldIndex,") == 2
    assert "&recordNext.journalNext, RecordState::CancelRequested, recordSiblingState, iCodepointIndex, iFieldIndex," in sProof
    assert "alloc::vec![frecordBuildProofRecord::<I_STATE, false>(), frecordBuildProofRecord::<I_SIBLING_STATE, true>()]" in sProof
    assert "listOperations.push(" not in sProof
