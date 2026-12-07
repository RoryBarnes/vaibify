"""Independent synthetic multi-harness reader controls, never actual Kani proofs."""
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

S_SYNTHETIC_RUSTC = "synthetic nightly compiler, not an installed-tool observation"
SA_HARNESSES = tuple("operationJournal::journalProof::fnCancelCase" + str(iCase).zfill(2) for iCase in range(20))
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


def _fdictBuildSyntheticExport():
    dictExport = {
        "metadata": {"version": "1.0", "kani_version": "0.68.0", "target": "x86_64-unknown-linux-gnu"},
        "project": {"crate_name": ["vaibify_domain"], "workspace_root": "/owned/fixture"},
        "tools": {"kani": "0.68.0", "rustc": S_SYNTHETIC_RUSTC, "cbmc": "6.11.0"},
        "harness_metadata": [], "error_details": [], "property_details": [], "cbmc": [],
        "verification_results": {
            "summary": {"total_harnesses": 20, "executed": 20, "status": "completed",
                "successful": 20, "failed": 0, "duration_ms": 340}, "results": []},
        "coverage": {"enabled": False},
    }
    for iCase, sHarness in enumerate(SA_HARNESSES):
        dictLocation = {"file": "rust/vaibify-domain/src/operationJournal/journalProof.rs", "line": "99", "column": "5"}
        sBranch = "cancel-preserves-write-intent" if TA_EXPECTED_CASES[iCase][0] == 1 else "cancel-requires-in-flight"
        listChecks = [{"id": iIndex, "status": "Success", "description": sName,
            "category": "assertion", "location": dict(dictLocation)}
            for iIndex, sName in enumerate(SA_PRESERVATION + (sBranch,), 1)]
        listChecks += [
            {"id": 11, "status": "Success", "description": "cancel-case-" + str(iCase).zfill(2) + "-preserved",
             "category": "assertion", "location": dict(dictLocation)},
            {"id": 12, "status": "Satisfied", "description": "cancel-case-" + str(iCase).zfill(2) + "-entered",
             "category": "cover", "location": dict(dictLocation)},
        ]
        dictExport["harness_metadata"].append({"pretty_name": sHarness, "crate_name": "vaibify_domain",
            "attributes": {"kind": "Proof", "should_panic": False}, "source": dict(dictLocation)})
        dictExport["error_details"].append({"harness_id": sHarness, "has_errors": False})
        dictExport["property_details"].append({"harness_id": sHarness, "property_details": {
            "total_properties": 12, "passed": 11, "failed": 0, "unreachable": 0, "undetermined": 0,
            "solver_error": 0, "satisfied": 1, "unsatisfiable": 0, "covered": 0, "uncovered": 0}})
        dictExport["cbmc"].append({"harness_id": sHarness, "cbmc_metadata": {"version": "6.11.0"},
            "configuration": {"object_bits": 16, "solver": "cadical"}})
        dictExport["verification_results"]["results"].append({"harness_id": sHarness,
            "status": "Success", "duration_ms": 17, "checks": listChecks})
    return dictExport


def _fdictBuildSyntheticCapture():
    return {"iExitCode": 0, "bTimedOut": False, "sCaptureError": "",
            "bDirectChildReaped": True, "bOwnedProcessGroupAbsent": True}


def _fdictBuildSyntheticCaseZeroExport():
    dictExport = _fdictBuildSyntheticExport()
    for sFamily in ("harness_metadata", "error_details", "property_details", "cbmc"):
        dictExport[sFamily] = dictExport[sFamily][:1]
    dictExport["verification_results"]["results"] = dictExport["verification_results"]["results"][:1]
    dictExport["verification_results"]["summary"].update(total_harnesses=1, executed=1, successful=1, duration_ms=17)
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
    dictExport["error_details"][iCase] = {"harness_id": SA_HARNESSES[iCase], "has_errors": True,
        "exit_status": "properties_failed", "failed_properties_type": "PanicsOnly", "error_type": "assertion_failure"}
    return dictExport


def _fbaBuildSyntheticPlayback(sValues="0", iHarness=0):
    sRows = "\n".join("        vec![" + sValue + "]," for sValue in sValues.split(", "))
    sFunction = "fnCancelCase" + str(iHarness).zfill(2)
    return ("Concrete playback unit test for `" + SA_HARNESSES[iHarness] + "`:\n```\n"
        "/// Test generated for a synthetic reader fixture\n"
        '/// Check for `assertion`: "cancel-requires-in-flight"\n'
        "#[test]\nfn kani_concrete_playback_" + sFunction + "_42() {\n"
        "    let concrete_vals: Vec<Vec<u8>> = vec![\n" + sRows + "\n    ];\n"
        "    kani::concrete_playback_run(concrete_vals, " + sFunction + ");\n}\n```\n").encode()


def test_complete_synthetic_baseline_requires_each_named_reached_assertion():
    dictActual = checkJournalTransitionProof.fdictReadProof(_fdictBuildSyntheticExport(),
        _fdictBuildSyntheticCapture(), "baseline", b"", S_SYNTHETIC_RUSTC)
    assert dictActual["sOutcome"] == "PASS" and dictActual["bFiniteBaselineProved"] is True
    assert dictActual["iProperties"] == 240 and dictActual["listConcreteInputs"] == []
    assert [dictCase["iCase"] for dictCase in dictActual["listCases"]] == list(range(20))
    assert [dictCase["bFailed"] for dictCase in dictActual["listCases"]] == [False] * 20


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
        dictExport["property_details"][0]["property_details"].update(passed=10, unreachable=1)
    elif sPoison == "unwind-failure":
        listChecks[9].update(status="Failure", category="unwind", description="unwinding assertion loop 0")
        dictExport["property_details"][0]["property_details"].update(passed=10, failed=1)
    elif sPoison == "unknown-property":
        listChecks[9]["status"] = "Unknown"
        dictExport["property_details"][0]["property_details"].update(passed=10, undetermined=1)
    elif sPoison == "missing-checks":
        listChecks.clear()
    elif sPoison == "count-mismatch":
        dictExport["property_details"][0]["property_details"]["passed"] = 10
    else:
        dictVerification["summary"]["executed"] = True
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(), "baseline", b"", S_SYNTHETIC_RUSTC)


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
        baPlayback = b"verification failed, but no concrete inputs retained"
    elif sPoison == "selected-inflight":
        baPlayback = _fbaBuildSyntheticPlayback("1", 1)
    elif sPoison == "case-outside-profile":
        baPlayback = _fbaBuildSyntheticPlayback("20")
    elif sPoison == "multiple-inputs":
        baPlayback = _fbaBuildSyntheticPlayback("0, 0")
    elif sPoison == "wrong-harness-byte":
        baPlayback = _fbaBuildSyntheticPlayback("2", 0)
    elif sPoison == "missing-one-playback":
        baPlayback = b""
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
        _fdictBuildSyntheticCapture(), "mutant", b"", S_SYNTHETIC_RUSTC)
    assert dictActual["sOutcome"] == "FAIL" and dictActual["sDisposition"] == "SURVIVED"
    assert dictActual["bNamedGuardMutationKilled"] is False and dictActual["iProperties"] == 12


def test_tagged_kani_export_and_playback_enable_exact_twenty_sequential_harnesses_in_one_invocation():
    listArguments = checkJournalTransitionProof.flistProofArguments(
        Path("/owned/tool"), Path("/owned/copy"), Path("/owned/target"), Path("/owned/result.json"))
    listFeatures = [listArguments[iIndex + 1] for iIndex, sArgument in enumerate(listArguments[:-1]) if sArgument == "-Z"]
    listHarnesses = [listArguments[iIndex + 1] for iIndex, sArgument in enumerate(listArguments[:-1]) if sArgument == "--harness"]
    assert listFeatures == ["unstable-options", "concrete-playback"]
    assert listHarnesses == list(SA_HARNESSES)
    assert listArguments.count("--exact") == listArguments.count("--jobs") == 1
    assert listArguments[listArguments.index("--jobs") + 1] == "1"
    assert listArguments[listArguments.index("--default-unwind") + 1] == "16"
    assert listArguments[listArguments.index("--harness-timeout") + 1] == "300s"
    iForwardingIndex = listArguments.index("--cbmc-args")
    assert "--concrete-playback" not in listArguments[:iForwardingIndex]
    assert listArguments[iForwardingIndex:] == ["--cbmc-args", "--symex-cache-dereferences", "--max-field-sensitivity-array-size", "0"]
    assert checkJournalTransitionProof.I_TIMEOUT_SECONDS == 300
    assert "--fail-fast" not in listArguments
    assert not any(sArgument.startswith("--no-") or sArgument == "--prove-safety-only" for sArgument in listArguments)
    listMutant = checkJournalTransitionProof.flistProofArguments(
        Path("/owned/tool"), Path("/owned/copy"), Path("/owned/target"), Path("/owned/mutant.json"), "mutant")
    assert [listMutant[iIndex + 1] for iIndex, sArgument in enumerate(listMutant[:-1]) if sArgument == "--harness"] == [SA_HARNESSES[0]]
    assert listMutant[listMutant.index("--jobs") + 1] == "1"
    assert listMutant[listMutant.index("--harness-timeout") + 1] == "300s"
    iMutantForwardingIndex = listMutant.index("--cbmc-args")
    assert listMutant[iMutantForwardingIndex - 2:iMutantForwardingIndex] == ["--concrete-playback", "print"]
    assert listMutant[iMutantForwardingIndex:] == ["--cbmc-args", "--symex-cache-dereferences", "--max-field-sensitivity-array-size", "0"]


@pytest.mark.parametrize("sMissing", SA_ALL_ASSERTIONS)
def test_synthetic_typed_proof_requires_each_independent_literal_property(sMissing):
    dictExport = _fdictBuildSyntheticExport()
    iCase = 1 if sMissing == "cancel-preserves-write-intent" else 0
    for dictCheck in dictExport["verification_results"]["results"][iCase]["checks"]:
        if dictCheck["description"] == sMissing:
            dictCheck["description"] = "unrelated successful property"
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(), "baseline", b"", S_SYNTHETIC_RUSTC)


@pytest.mark.parametrize("iCase", range(20))
def test_every_case_individually_requires_its_whole_holder_identity_not_an_assertion_union(iCase):
    dictExport = _fdictBuildSyntheticExport()
    dictExport["verification_results"]["results"][iCase]["checks"][4]["description"] = "unrelated success"
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(), "baseline", b"", S_SYNTHETIC_RUSTC)


@pytest.mark.parametrize("iCase", [0, 2, 3, 4, 5, 6, 7, 12, 13, 14, 15, 16, 17, 18, 19])
def test_each_literal_non_inflight_case_is_an_attributable_single_byte_counterexample(iCase):
    assert checkJournalTransitionProof.flistReadPlaybackInputs(_fbaBuildSyntheticPlayback(str(iCase), iCase)) == [[iCase]]


@pytest.mark.parametrize("sByte", ["1", "8", "9", "10", "11", "20", "255", "-1", "true", "0, 0"])
def test_inflight_outside_profile_and_extra_playback_inputs_never_count_as_guard_kills(sByte):
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.flistReadPlaybackInputs(_fbaBuildSyntheticPlayback(sByte))


@pytest.mark.parametrize("sPoison", ["missing-cover", "duplicate-cover", "extra-cover", "wrong-cover-class",
    "unsatisfied-cover", "unreachable-cover", "wrong-cover-source", "missing-case-assertion",
    "unreachable-case-assertion", "wrong-case-source", "wrong-case-label", "all-post-assume-unreachable"])
def test_complete_case_evidence_refuses_missing_vacuous_or_misattributed_cases(sPoison):
    dictExport = _fdictBuildSyntheticExport()
    listChecks = dictExport["verification_results"]["results"][0]["checks"]
    dictCounts = dictExport["property_details"][0]["property_details"]
    dictCover = listChecks[11]
    dictCase = listChecks[10]
    if sPoison == "missing-cover":
        listChecks.remove(dictCover)
        dictCounts.update(total_properties=11, satisfied=0)
    elif sPoison == "duplicate-cover":
        listChecks.append({**dictCover, "id": 13})
        dictCounts.update(total_properties=13, satisfied=2)
    elif sPoison == "extra-cover":
        listChecks.append({**dictCover, "id": 13, "description": "cancel-case-20-entered"})
        dictCounts.update(total_properties=13, satisfied=2)
    elif sPoison == "wrong-cover-class":
        dictCover["category"] = "assertion"
    elif sPoison == "unsatisfied-cover":
        dictCover["status"] = "Unsatisfiable"
        dictCounts.update(satisfied=0, unsatisfiable=1)
    elif sPoison == "unreachable-cover":
        dictCover["status"] = "Unreachable"
        dictCounts.update(satisfied=0, unreachable=1)
    elif sPoison == "wrong-cover-source":
        dictCover["location"]["file"] = "unrelated.rs"
    elif sPoison == "missing-case-assertion":
        listChecks.remove(dictCase)
        dictCounts.update(total_properties=11, passed=10)
    elif sPoison == "unreachable-case-assertion":
        dictCase["status"] = "Unreachable"
        dictCounts.update(passed=10, unreachable=1)
    elif sPoison == "wrong-case-source":
        dictCase["location"]["file"] = "unrelated.rs"
    elif sPoison == "wrong-case-label":
        dictCase["description"] = "cancel-case-20-preserved"
    else:
        for dictCheck in listChecks:
            if dictCheck["category"] == "assertion":
                dictCheck["status"] = "Unreachable"
        dictCounts.update(passed=0, unreachable=11)
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(), "baseline", b"", S_SYNTHETIC_RUSTC)


@pytest.mark.parametrize("sRows", ["harness_metadata", "error_details", "property_details", "cbmc", "results"])
@pytest.mark.parametrize("sPoison", ["missing", "duplicate", "extra", "wrong-identity"])
def test_every_export_family_requires_the_exact_twenty_distinct_harness_identities(sRows, sPoison):
    dictExport = _fdictBuildSyntheticExport()
    listRows = dictExport["verification_results"]["results"] if sRows == "results" else dictExport[sRows]
    sKey = "pretty_name" if sRows == "harness_metadata" else "harness_id"
    if sPoison == "missing":
        listRows.pop()
    elif sPoison == "duplicate":
        listRows[-1][sKey] = listRows[0][sKey]
    elif sPoison == "extra":
        listRows.append(copy.deepcopy(listRows[0]))
    else:
        listRows[-1][sKey] = "unrelated::fnOther"
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(), "baseline", b"", S_SYNTHETIC_RUSTC)


def test_actual_export_rows_join_by_identity_instead_of_unrelated_position():
    dictExport = _fdictBuildSyntheticExport()
    dictExport["error_details"].reverse()
    dictExport["cbmc"] = dictExport["cbmc"][7:] + dictExport["cbmc"][:7]
    dictExport["property_details"].reverse()
    dictExport["verification_results"]["results"].reverse()
    dictActual = checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(), "baseline", b"", S_SYNTHETIC_RUSTC)
    assert dictActual["sOutcome"] == "PASS" and len(dictActual["listCases"]) == 20


@pytest.mark.parametrize("sPoison", ["duration", "successful", "failed", "executed"])
def test_multi_harness_summary_must_match_all_measured_results(sPoison):
    dictExport = _fdictBuildSyntheticExport()
    dictSummary = dictExport["verification_results"]["summary"]
    sKey = "duration_ms" if sPoison == "duration" else sPoison
    dictSummary[sKey] += 1
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(), "baseline", b"", S_SYNTHETIC_RUSTC)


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
    listRows[0][sKey] = SA_HARNESSES[1]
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
