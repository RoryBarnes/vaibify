"""Synthetic tagged-schema reader controls; these are not actual Kani proofs."""
import json
from pathlib import Path

import pytest

from tools import checkJournalTransitionProof

S_SYNTHETIC_RUSTC = "synthetic nightly compiler, not an installed-tool observation"
S_HARNESS = "operationJournal::journalProof::fnCancelPreservesBoundedJournal"
SA_ASSERTIONS = (
    "cancel-preserves-operation-identity", "cancel-preserves-record-state",
    "cancel-preserves-required-metadata", "cancel-preserves-optional-metadata",
    "cancel-preserves-holder-identity", "cancel-preserves-absent-holder-fields",
    "cancel-preserves-whole-field-set", "cancel-preserves-field-order",
    "cancel-preserves-record-count", "cancel-preserves-write-intent",
    "cancel-requires-in-flight",
)


def _fdictBuildSyntheticExport():
    return {
        "metadata": {"version": "1.0", "kani_version": "0.68.0", "target": "x86_64-unknown-linux-gnu"},
        "project": {"crate_name": ["vaibify_domain"], "workspace_root": "/owned/fixture"},
        "tools": {"kani": "0.68.0", "rustc": S_SYNTHETIC_RUSTC, "cbmc": "6.11.0"},
        "harness_metadata": [{"pretty_name": S_HARNESS, "crate_name": "vaibify_domain",
            "attributes": {"kind": "Proof", "should_panic": False},
            "source": {"file": "rust/vaibify-domain/src/operationJournal/journalProof.rs"}}],
        "error_details": [{"harness_id": S_HARNESS, "has_errors": False}],
        "property_details": [{"harness_id": S_HARNESS, "property_details": {
            "total_properties": 11, "passed": 11, "failed": 0, "unreachable": 0,
            "undetermined": 0, "solver_error": 0, "satisfied": 0, "unsatisfiable": 0,
            "covered": 0, "uncovered": 0}}],
        "cbmc": [{"harness_id": S_HARNESS, "cbmc_metadata": {"version": "6.11.0"},
            "configuration": {"object_bits": 16, "solver": "cadical"}}],
        "verification_results": {
            "summary": {"total_harnesses": 1, "executed": 1, "status": "completed",
                "successful": 1, "failed": 0, "duration_ms": 17},
            "results": [{"harness_id": S_HARNESS, "status": "Success", "duration_ms": 17,
                "checks": [{"id": iIndex, "status": "Success", "description": sName,
                    "category": "assertion", "location": {
                        "file": "rust/vaibify-domain/src/operationJournal/journalProof.rs", "line": "99", "column": "5"}}
                    for iIndex, sName in enumerate(SA_ASSERTIONS, 1)]}]},
        "coverage": {"enabled": False},
    }


def _fdictBuildSyntheticCapture():
    return {"iExitCode": 0, "bTimedOut": False, "sCaptureError": "",
            "bDirectChildReaped": True, "bOwnedProcessGroupAbsent": True}


def _fdictBuildSyntheticMutant():
    dictExport = _fdictBuildSyntheticExport()
    dictExport["verification_results"]["summary"].update(successful=0, failed=1)
    dictResult = dictExport["verification_results"]["results"][0]
    dictResult["status"] = "Failure"
    dictResult["checks"][10]["status"] = "Failure"
    dictExport["property_details"][0]["property_details"].update(passed=10, failed=1)
    dictExport["error_details"][0] = {"harness_id": S_HARNESS, "has_errors": True,
        "exit_status": "properties_failed", "failed_properties_type": "PanicsOnly", "error_type": "assertion_failure"}
    return dictExport


def _fbaBuildSyntheticPlayback(sValues="0, 2, 1"):
    saValues = sValues.split(", ")
    sRows = "\n".join("        vec![" + sValue + "]," for sValue in saValues)
    return ("Concrete playback unit test for `" + S_HARNESS + "`:\n```\n"
        "/// Test generated for a synthetic reader fixture\n"
        '/// Check for `assertion`: "cancel-requires-in-flight"\n'
        "#[test]\nfn kani_concrete_playback_fnCancelPreservesBoundedJournal_42() {\n"
        "    let concrete_vals: Vec<Vec<u8>> = vec![\n" + sRows + "\n    ];\n"
        "    kani::concrete_playback_run(concrete_vals, fnCancelPreservesBoundedJournal);\n}\n```\n").encode()


def test_complete_synthetic_baseline_requires_each_named_reached_assertion():
    dictActual = checkJournalTransitionProof.fdictReadProof(_fdictBuildSyntheticExport(),
        _fdictBuildSyntheticCapture(), "baseline", b"", S_SYNTHETIC_RUSTC)
    assert dictActual == {"sOutcome": "PASS", "bFiniteBaselineProved": True,
                          "iProperties": 11, "listConcreteInputs": []}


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
        listChecks[10]["status"] = "Unreachable"
        dictExport["property_details"][0]["property_details"].update(passed=10, unreachable=1)
    elif sPoison == "unwind-failure":
        listChecks[10].update(status="Failure", category="unwind", description="unwinding assertion loop 0")
        dictExport["property_details"][0]["property_details"].update(passed=10, failed=1)
    elif sPoison == "unknown-property":
        listChecks[10]["status"] = "Unknown"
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
    assert dictActual == {"sOutcome": "PASS", "bNamedGuardMutationKilled": True,
                          "iProperties": 11, "listConcreteInputs": [[0, 2, 1]]}


@pytest.mark.parametrize("sPoison", ["exit-only", "timeout", "unreaped", "group-live", "no-concrete",
    "selected-inflight", "sibling-outside-profile", "bad-bool", "unrelated-panic", "unwind", "wrong-property"])
def test_synthetic_mutant_does_not_credit_setup_panic_unwind_or_missing_counterexample(sPoison):
    dictExport = _fdictBuildSyntheticMutant()
    dictCapture = _fdictBuildSyntheticCapture()
    dictCapture["iExitCode"] = 1
    baPlayback = _fbaBuildSyntheticPlayback()
    if sPoison == "exit-only":
        dictExport = _fdictBuildSyntheticExport()
    elif sPoison == "timeout":
        dictCapture["bTimedOut"] = True
    elif sPoison == "unreaped":
        dictCapture["bDirectChildReaped"] = False
    elif sPoison == "group-live":
        dictCapture["bOwnedProcessGroupAbsent"] = False
    elif sPoison == "no-concrete":
        baPlayback = b"verification failed, but no concrete inputs retained"
    elif sPoison == "selected-inflight":
        baPlayback = _fbaBuildSyntheticPlayback("1, 0, 0")
    elif sPoison == "sibling-outside-profile":
        baPlayback = _fbaBuildSyntheticPlayback("0, 4, 0")
    elif sPoison == "bad-bool":
        baPlayback = _fbaBuildSyntheticPlayback("0, 0, 2")
    else:
        dictCheck = dictExport["verification_results"]["results"][0]["checks"][10]
        dictCheck["description"] = {"unrelated-panic": "allocation or indexing panic",
            "unwind": "unwinding assertion loop 0", "wrong-property": "cancel-preserves-holder-identity"}[sPoison]
        if sPoison == "unwind":
            dictCheck["category"] = "unwind"
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, dictCapture, "mutant", baPlayback, S_SYNTHETIC_RUSTC)


def test_cancel_mutation_changes_only_the_shipped_cancel_guard():
    sGuard = "        if recordOperation.recordState != RecordState::InFlight { return Err(JournalMutationRefusal::NotInFlight); }"
    sBefore = "    pub fn fnAmendHolder() {\n" + sGuard + "\n    }\n"
    sCancel = "    pub fn fnRequestCancel() {\n" + sGuard + "\n    }\n"
    sAfter = "    pub fn fnPoison() {\n        preserve();\n    }\n"
    sActual = checkJournalTransitionProof.fsMutateCancelGuard(sBefore + sCancel + sAfter)
    assert sActual == sBefore + "    pub fn fnRequestCancel() {\n        if false { return Err(JournalMutationRefusal::NotInFlight); }\n    }\n" + sAfter


def test_duplicate_json_evidence_keys_refuse_instead_of_overwriting():
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        json.loads('{"status":"Failure","status":"Success"}',
                   object_pairs_hook=checkJournalTransitionProof.fdictRequireUniqueJsonKeys)


def test_complete_successful_mutant_is_literal_survived_failure():
    dictActual = checkJournalTransitionProof.fdictReadProof(_fdictBuildSyntheticExport(),
        _fdictBuildSyntheticCapture(), "mutant", b"", S_SYNTHETIC_RUSTC)
    assert dictActual == {"sOutcome": "FAIL", "sDisposition": "SURVIVED",
        "bNamedGuardMutationKilled": False, "iProperties": 11, "listConcreteInputs": []}


def test_final_reviewed_offline_config_is_required_instead_of_raw_generated_provenance():
    baFinal = (b'[net]\noffline = true\n\n[source.crates-io]\nreplace-with = "vendored-sources"\n'
               b'\n[source.vendored-sources]\ndirectory = "vendor"\n')
    assert len(baFinal) == 123
    checkJournalTransitionProof.fnRequireReviewedVendorConfig(baFinal)
    baRaw = baFinal.removeprefix(b'[net]\noffline = true\n\n')
    assert len(baRaw) == 101
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fnRequireReviewedVendorConfig(baRaw)


def test_tagged_kani_export_and_playback_both_enable_their_required_features():
    listArguments = checkJournalTransitionProof.flistProofArguments(
        Path("/owned/tool"), Path("/owned/copy"), Path("/owned/target"), Path("/owned/result.json"))
    listFeatures = [listArguments[iIndex + 1] for iIndex, sArgument in enumerate(listArguments[:-1])
                    if sArgument == "-Z"]
    assert listFeatures == ["unstable-options", "concrete-playback"]
    assert listArguments[-2:] == ["--concrete-playback", "print"]
    assert listArguments[listArguments.index("--harness") + 1] == "operationJournal::journalProof::fnCancelPreservesBoundedJournal"
    assert listArguments[listArguments.index("--harness-timeout") + 1] == "300s"


@pytest.mark.parametrize("sMissing", [
    "cancel-preserves-operation-identity", "cancel-preserves-record-state",
    "cancel-preserves-required-metadata", "cancel-preserves-optional-metadata",
    "cancel-preserves-holder-identity", "cancel-preserves-absent-holder-fields",
    "cancel-preserves-whole-field-set", "cancel-preserves-field-order",
    "cancel-preserves-record-count", "cancel-preserves-write-intent",
    "cancel-requires-in-flight",
])
def test_synthetic_typed_proof_requires_each_independent_literal_property(sMissing):
    dictExport = _fdictBuildSyntheticExport()
    for dictCheck in dictExport["verification_results"]["results"][0]["checks"]:
        if dictCheck["description"] == sMissing:
            dictCheck["description"] = "unrelated successful property"
    with pytest.raises(checkJournalTransitionProof.JournalProofError):
        checkJournalTransitionProof.fdictReadProof(dictExport, _fdictBuildSyntheticCapture(),
            "baseline", b"", S_SYNTHETIC_RUSTC)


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
