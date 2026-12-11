"""Independent synthetic universal-context controls, never actual Kani proofs."""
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
SA_HARNESSES = ("operationJournal::journalProof::fnCancelBaselineUniversal",)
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
            + " file " + (sSuffix if sIdentifier == "memcmp.0" else "/toolchain/lib/rustlib/src/rust/library" + sSuffix)
            + " line " + str(iLine) + (" function " if sIdentifier == "memcmp.0" else " column 1 function ")
            + sFunction + " thread 0\n")
    baSections = b"".join(("Checking harness " + sHarness + "...\n").encode()
        + BA_SYNTHETIC_ENCODING_HEADER for sHarness in SA_HARNESSES)
    return baSections + "".join(listRows).encode("utf-8")



def _fdictBuildSyntheticExport():
    dictLocation = {"file": "rust/vaibify-domain/src/operationJournal/journalProof.rs", "line": "99", "column": "5"}
    listChecks = [{"id": iIndex, "status": "Success", "description": sName,
        "category": "assertion", "location": dict(dictLocation)}
        for iIndex, sName in enumerate(SA_ALL_ASSERTIONS + (
            "cancel-comparison-rejects-wrong-final-codepoint", "cancel-context-domain-complete"), 1)]
    for iCase, tContext in enumerate(TA_EXPECTED_CASES):
        sCase = str(iCase).zfill(2)
        sContext = ("selected=" + str(tContext[0]) + ";sibling="
            + ("none" if tContext[1] is None else str(tContext[1]))
            + ";records=" + ("1" if tContext[1] is None else "2"))
        listChecks.append({"id": len(listChecks) + 1, "status": "Success",
            "description": "cancel-case-" + sCase + "-preserved",
            "category": "assertion", "location": dict(dictLocation)})
        listCovers = ["cancel-case-" + sCase + "-entered:" + sContext,
            "cancel-case-" + sCase + "-comparison-index-12-entered"]
        listCovers += ["cancel-case-" + sCase + "-field-index-" + str(iField) + "-entered"
            for iField in range(7)]
        for sCover in listCovers:
            listChecks.append({"id": len(listChecks) + 1, "status": "Satisfied",
                "description": sCover, "category": "cover", "location": dict(dictLocation)})
    sHarness = SA_HARNESSES[0]
    dictExport = {
        "metadata": {"version": "1.0", "kani_version": "0.68.0", "target": "x86_64-unknown-linux-gnu"},
        "project": {"crate_name": ["vaibify_domain"], "workspace_root": "/owned/fixture"},
        "tools": {"kani": "0.68.0", "rustc": S_SYNTHETIC_RUSTC, "cbmc": "6.11.0"},
        "harness_metadata": [{"pretty_name": sHarness, "crate_name": "vaibify_domain",
            "attributes": {"kind": "Proof", "should_panic": False}, "source": dict(dictLocation)}],
        "error_details": [{"harness_id": sHarness, "has_errors": False}],
        "property_details": [{"harness_id": sHarness, "property_details": {}}],
        "cbmc": [{"harness_id": sHarness, "cbmc_metadata": {"version": "6.11.0"},
            "configuration": {"object_bits": 12, "solver": "cadical"}}],
        "verification_results": {
            "summary": {"total_harnesses": 1, "executed": 1, "status": "completed",
                "successful": 1, "failed": 0, "duration_ms": 530},
            "results": [{"harness_id": sHarness, "status": "Success", "duration_ms": 530,
                "checks": listChecks}]},
        "coverage": {"enabled": False},
    }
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
    return next(dictCheck for dictCheck in dictExport["verification_results"]["results"][0]["checks"]
        if dictCheck["description"] == sDescription)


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
    assert dictActual["sEvidenceSchema"] == "UNIVERSAL_FINITE_CONTEXT_V1"
    assert dictActual["sCaseEvidenceScope"] == "TWENTY_CONTEXT_OBLIGATIONS_WITHIN_ONE_ACTUAL_HARNESS"
    assert dictActual["iProperties"] == 213 and dictActual["listConcreteInputs"] == []
    assert [dictCase["iCase"] for dictCase in dictActual["listCases"]] == list(range(20))
    assert len(dictActual["listHarnesses"]) == 1
    dictHarness = dictActual["listHarnesses"][0]
    assert {sKey: dictHarness[sKey] for sKey in ("sHarness", "bFailed", "iProperties", "iMeasuredDurationMilliseconds")} == {
        "sHarness": SA_HARNESSES[0], "bFailed": False, "iProperties": 213,
        "iMeasuredDurationMilliseconds": 530}
    assert [dictRow["dictCaseContext"] for dictRow in dictHarness["listCaseEvidence"]] == dictActual["listCases"]
    for iCase, dictEvidence in enumerate(dictHarness["listCaseEvidence"]):
        assert len(dictEvidence["listCoverProperties"]) == 9
        assert {dictRow["sDescription"] for dictRow in dictEvidence["listCoverProperties"]} == {
            _fsReadSyntheticContextCover(iCase),
            "cancel-case-" + str(iCase).zfill(2) + "-comparison-index-12-entered",
            *("cancel-case-" + str(iCase).zfill(2) + "-field-index-" + str(iField) + "-entered"
                for iField in range(7))}
        assert all(dictRow["sStatus"] == "Satisfied" for dictRow in dictEvidence["listCoverProperties"])
        assert not any(sKey in dictEvidence for sKey in ("sHarness", "iMeasuredDurationMilliseconds", "bFailed"))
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
        ("16", "fnCancelBaselineCase" + str(iCase).zfill(2)) for iCase in range(20)] + [("16", "fnCancelCase00"), ("16", "fnCancelBaselineUniversal")]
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
    listChecks = dictExport["verification_results"]["results"][0]["checks"]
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
    assert len(dictActual["listHarnesses"]) == 1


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
    dictExport["verification_results"]["results"][0]["checks"].remove(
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
    assert [(dictLoop["iConfiguredBound"], dictLoop["iMaximumObservedIteration"], dictLoop["bEffectiveCutObserved"],
             dictLoop["sObservation"]) for dictLoop in dictEvidence["listLoops"]] == [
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
        dictExport["verification_results"]["results"][0]["checks"].remove(dictControl)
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
    dictActual = checkJournalTransitionProof.fdictReadProof(dictExport, dictCapture, sVariant,
        baBody, S_SYNTHETIC_RUSTC, baStderr=baSections)
    assert dictActual["sOutcome"] == "PASS"
    assert dictActual["dictEncodingEvidence"] == {"iObjectBits": 12, "iOffsetBits": 52,
        "listHarnesses": [{"sHarness": sHarness, "sStream": "stderr",
            "sObservedHeader": "Running with 12 object bits, 52 offset bits (user-specified)"}
            for sHarness in (SA_HARNESSES if sVariant == "baseline" else (S_MUTANT_HARNESS,))]}



@pytest.mark.parametrize("iCase", range(1))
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
    """Historical twenty-harness reordering cannot impersonate one universal section."""
    baHistorical = b"".join(("Checking harness " + sHarness + "...\n").encode()
        + BA_SYNTHETIC_ENCODING_HEADER for sHarness in reversed(SA_DIAGNOSTIC_HARNESSES))
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(_fdictBuildSyntheticExport(),
            _fdictBuildSyntheticCapture(), "baseline", baHistorical, S_SYNTHETIC_RUSTC)
    dictActual = checkJournalTransitionProof.fdictReadProof(_fdictBuildSyntheticExport(),
        _fdictBuildSyntheticCapture(), "baseline", _fbaBuildSyntheticLoopStatus(), S_SYNTHETIC_RUSTC)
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
    listChecks = dictExport["verification_results"]["results"][0]["checks"]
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
    assert sProof.count("&journalOriginal, recordState, recordSiblingState, bIncludeSibling, iCodepointIndex, iFieldIndex,") == 2
    assert "&recordNext.journalNext, RecordState::CancelRequested, recordSiblingState, bIncludeSibling, iCodepointIndex, iFieldIndex," in sProof
    assert "alloc::vec![frecordBuildProofRecord::<false>(recordState), frecordBuildProofRecord::<true>(recordSiblingState)]" in sProof
    assert "listOperations.push(" not in sProof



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
    baStatus = _fbaBuildSyntheticLoopStatus(True).replace(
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
    assert all(tLoop[5] == "UNOBSERVED_UNIVERSAL_SOURCE_CANDIDATE"
        for tLoop in checkJournalTransitionProof.TA_BASELINE_LOOP_BOUNDS)
    dictEvidence = checkJournalTransitionProof.fdictReadLoopBoundEvidence(_fbaBuildSyntheticLoopStatus(), b"")
    assert all(dictLoop["sPreparationProvenance"] == "UNOBSERVED_UNIVERSAL_SOURCE_CANDIDATE"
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
    sCore = sProof.split("fn fiProveCancelContext<", 1)[1].split("fn fiProveCancelCase<", 1)[0]
    assert sCore.count("journalOriginal.frecordApplyPureTransition(") == 1
    assert "fnRequireUniversalContextCovers(&journalOriginal, iCodepointIndex, iFieldIndex);" in sCore
    assert sCore.index("fnRequireWholeProofJournal") < sCore.index("fnRequireUniversalContextCovers") < sCore.index("journalOriginal.frecordApplyPureTransition")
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
    listChecks = dictExport["verification_results"]["results"][0]["checks"]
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
