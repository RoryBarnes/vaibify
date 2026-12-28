"""Tests for timestamp-based pencil staleness in fileStatusManager."""

from vaibify.gui.fileStatusManager import (
    _ftStepIsPencilStale,
    _fdictBuildScriptStatus,
    _fdictComputeMarkerMtimeByStep,
    _fdictComputeMaxDataMtimeByStep,
    _fdictComputeMaxTestSourceMtimeByStep,
    _fdictComputeTestCategoryMtimes,
    _flistResolveTestSourcePaths,
    fbReconcileUserVerificationTimestamps,
    fdictHandleCollectMarkerPathsByStep,
    fdictHandleCollectScriptPathsByStep,
    fsMarkerNameFromStepDirectory,
)


_S_FRESH = "2026-04-20 00:00:00 UTC"  # epoch ~1.77e9 (later)
_S_STALE = "2020-01-01 00:00:00 UTC"  # epoch ~1.58e9 (earlier)
_I_NEWER = 1900000000                  # mtime after both timestamps
_I_OLDER = 1500000000                  # mtime before both timestamps


def _fdictBuildStep(dictOverrides=None):
    dictStep = {
        "sDirectory": "/ws/stepA",
        "saDataCommands": ["python data.py"],
        "saPlotCommands": ["python plot.py"],
        "saSetupCommands": [],
        "saCommands": [],
        "saOutputDataFiles": ["data.out"],
        "saPlotFiles": ["figure.pdf"],
        "dictVerification": {},
    }
    if dictOverrides:
        dictStep.update(dictOverrides)
    return dictStep


def _tBuildScriptPaths(dictStep):
    dictWorkflow = {"listSteps": [dictStep]}
    return fdictHandleCollectScriptPathsByStep(dictWorkflow)[0]


def test_unset_validators_never_stale():
    dictStep = _fdictBuildStep()
    dictScripts = _tBuildScriptPaths(dictStep)
    bStale, listStale = _ftStepIsPencilStale(
        dictStep, dictScripts,
        ["/ws/stepA/data.out", "/ws/stepA/figure.pdf"],
        {"/ws/stepA/data.py": _I_NEWER},
    )
    assert bStale is False
    assert listStale == []


def test_marker_newer_than_artifacts_not_stale():
    dictStep = _fdictBuildStep({
        "dictVerification": {"sLastUserUpdate": _S_FRESH},
    })
    dictScripts = _tBuildScriptPaths(dictStep)
    bStale, listStale = _ftStepIsPencilStale(
        dictStep, dictScripts,
        ["/ws/stepA/data.out", "/ws/stepA/figure.pdf"],
        {
            "/ws/stepA/data.py": _I_OLDER,
            "/ws/stepA/plot.py": _I_OLDER,
            "/ws/stepA/data.out": _I_OLDER,
            "/ws/stepA/figure.pdf": _I_OLDER,
        },
        iMarkerMtime=_I_NEWER,
    )
    assert bStale is False
    assert listStale == []


def test_marker_older_than_data_script_is_stale():
    dictStep = _fdictBuildStep({
        "dictVerification": {"sLastUserUpdate": _S_FRESH},
    })
    dictScripts = _tBuildScriptPaths(dictStep)
    bStale, listStale = _ftStepIsPencilStale(
        dictStep, dictScripts,
        ["/ws/stepA/data.out", "/ws/stepA/figure.pdf"],
        {
            "/ws/stepA/data.py": _I_NEWER,
            "/ws/stepA/plot.py": _I_OLDER,
            "/ws/stepA/data.out": _I_OLDER,
            "/ws/stepA/figure.pdf": _I_OLDER,
        },
        iMarkerMtime=_I_OLDER,
    )
    assert bStale is True
    assert any(
        d["sValidator"] == "test"
        and d["sCategory"] == "dataScript"
        and d["sPath"] == "/ws/stepA/data.py"
        for d in listStale
    )


def test_marker_older_than_data_file_is_stale():
    dictStep = _fdictBuildStep({
        "dictVerification": {"sLastUserUpdate": _S_FRESH},
    })
    dictScripts = _tBuildScriptPaths(dictStep)
    bStale, listStale = _ftStepIsPencilStale(
        dictStep, dictScripts,
        ["/ws/stepA/data.out", "/ws/stepA/figure.pdf"],
        {
            "/ws/stepA/data.py": _I_OLDER,
            "/ws/stepA/plot.py": _I_OLDER,
            "/ws/stepA/data.out": _I_NEWER,
            "/ws/stepA/figure.pdf": _I_OLDER,
        },
        iMarkerMtime=_I_OLDER,
    )
    assert bStale is True
    assert any(
        d["sValidator"] == "test"
        and d["sCategory"] == "dataFile"
        and d["sPath"] == "/ws/stepA/data.out"
        for d in listStale
    )


def test_marker_none_short_circuits_test_branch():
    dictStep = _fdictBuildStep({
        "dictVerification": {"sLastUserUpdate": _S_FRESH},
    })
    dictScripts = _tBuildScriptPaths(dictStep)
    bStale, listStale = _ftStepIsPencilStale(
        dictStep, dictScripts,
        ["/ws/stepA/data.out", "/ws/stepA/figure.pdf"],
        {
            "/ws/stepA/data.py": _I_OLDER,
            "/ws/stepA/data.out": _I_OLDER,
            "/ws/stepA/figure.pdf": _I_OLDER,
            "/ws/stepA/plot.py": _I_OLDER,
        },
        iMarkerMtime=None,
    )
    assert bStale is False
    assert listStale == []


def test_marker_none_but_user_stale_still_fires():
    dictStep = _fdictBuildStep({
        "dictVerification": {
            "sUser": "passed",
            "sLastUserUpdate": _S_STALE,
        },
    })
    dictScripts = _tBuildScriptPaths(dictStep)
    bStale, listStale = _ftStepIsPencilStale(
        dictStep, dictScripts,
        ["/ws/stepA/data.out", "/ws/stepA/figure.pdf"],
        {
            "/ws/stepA/figure.pdf": _I_NEWER,
            "/ws/stepA/data.out": _I_OLDER,
            "/ws/stepA/data.py": _I_OLDER,
            "/ws/stepA/plot.py": _I_OLDER,
        },
        iMarkerMtime=None,
    )
    assert bStale is True
    assert any(
        d["sValidator"] == "user" and d["sCategory"] == "plotFile"
        for d in listStale
    )


def test_stale_user_vs_plot_file_reports_plotfile():
    dictStep = _fdictBuildStep({
        "dictVerification": {
            "sUser": "passed",
            "sLastUserUpdate": _S_STALE,
        },
    })
    dictScripts = _tBuildScriptPaths(dictStep)
    bStale, listStale = _ftStepIsPencilStale(
        dictStep, dictScripts,
        ["/ws/stepA/data.out", "/ws/stepA/figure.pdf"],
        {
            "/ws/stepA/data.py": _I_OLDER,
            "/ws/stepA/plot.py": _I_OLDER,
            "/ws/stepA/data.out": _I_OLDER,
            "/ws/stepA/figure.pdf": _I_NEWER,
        },
        iMarkerMtime=_I_NEWER,
    )
    assert bStale is True
    assert any(
        d["sValidator"] == "user"
        and d["sCategory"] == "plotFile"
        for d in listStale
    )


def test_user_stale_check_skipped_when_sUser_untested():
    """If sUser is not 'passed', a leftover sLastUserUpdate must not
    fire a staleness warning — there's nothing to be stale relative
    to. Prevents ghost warnings when sUser flipped but the timestamp
    wasn't cleared."""
    dictStep = _fdictBuildStep({
        "dictVerification": {
            "sUser": "untested",
            "sLastUserUpdate": _S_STALE,
        },
    })
    dictScripts = _tBuildScriptPaths(dictStep)
    bStale, listStale = _ftStepIsPencilStale(
        dictStep, dictScripts,
        ["/ws/stepA/data.out", "/ws/stepA/figure.pdf"],
        {
            "/ws/stepA/data.py": _I_OLDER,
            "/ws/stepA/plot.py": _I_OLDER,
            "/ws/stepA/data.out": _I_OLDER,
            "/ws/stepA/figure.pdf": _I_NEWER,
        },
        iMarkerMtime=None,
    )
    assert bStale is False
    assert listStale == []


def test_plot_only_step_not_stale_by_test_branch():
    dictStep = _fdictBuildStep({
        "saDataCommands": [],
        "saOutputDataFiles": [],
    })
    dictScripts = _tBuildScriptPaths(dictStep)
    bStale, _listStale = _ftStepIsPencilStale(
        dictStep, dictScripts,
        ["/ws/stepA/figure.pdf"],
        {
            "/ws/stepA/plot.py": _I_NEWER,
            "/ws/stepA/figure.pdf": _I_NEWER,
        },
        iMarkerMtime=_I_OLDER,
    )
    assert bStale is False


def test_plot_only_step_unset_user_not_stale():
    dictStep = _fdictBuildStep({
        "saDataCommands": [],
        "saOutputDataFiles": [],
    })
    dictScripts = _tBuildScriptPaths(dictStep)
    bStale, _listStale = _ftStepIsPencilStale(
        dictStep, dictScripts, ["/ws/stepA/figure.pdf"],
        {"/ws/stepA/figure.pdf": _I_NEWER},
    )
    assert bStale is False


def test_setup_and_generic_commands_counted_as_data_scripts():
    dictStep = _fdictBuildStep({
        "saDataCommands": [],
        "saPlotCommands": [],
        "saSetupCommands": ["python setup.py"],
        "saCommands": ["python misc.py"],
        "saOutputDataFiles": [],
        "saPlotFiles": [],
    })
    dictScripts = _tBuildScriptPaths(dictStep)
    bStale, listStale = _ftStepIsPencilStale(
        dictStep, dictScripts, [],
        {
            "/ws/stepA/setup.py": _I_NEWER,
            "/ws/stepA/misc.py": _I_NEWER,
        },
        iMarkerMtime=_I_OLDER,
    )
    assert bStale is True
    setStalePaths = {d["sPath"] for d in listStale}
    assert "/ws/stepA/setup.py" in setStalePaths
    assert "/ws/stepA/misc.py" in setStalePaths
    for d in listStale:
        assert d["sCategory"] == "dataScript"


def test_fdictBuildScriptStatus_empty_workflow():
    dictResult = _fdictBuildScriptStatus({"listSteps": []}, {})
    assert dictResult == {}


def test_fdictBuildScriptStatus_reports_per_step():
    dictStepFresh = _fdictBuildStep({
        "dictVerification": {"sLastUserUpdate": _S_FRESH},
    })
    dictStepStale = _fdictBuildStep({
        "sDirectory": "/ws/stepB",
        "saDataCommands": ["python proc.py"],
        "saPlotCommands": [],
        "saSetupCommands": [],
        "saCommands": [],
        "saOutputDataFiles": [],
        "saPlotFiles": [],
    })
    dictWorkflow = {"listSteps": [dictStepFresh, dictStepStale]}
    dictModTimes = {
        "/ws/stepA/data.py": _I_OLDER,
        "/ws/stepA/plot.py": _I_OLDER,
        "/ws/stepA/data.out": _I_OLDER,
        "/ws/stepA/figure.pdf": _I_OLDER,
        "/ws/stepB/proc.py": _I_NEWER,
    }
    dictResult = _fdictBuildScriptStatus(
        dictWorkflow, dictModTimes,
        dictMarkerMtimeByStep={
            "0": str(_I_NEWER),
            "1": str(_I_OLDER),
        },
    )
    assert dictResult[0]["sStatus"] == "unchanged"
    assert dictResult[0]["listStaleArtifacts"] == []
    assert dictResult[1]["sStatus"] == "modified"
    assert len(dictResult[1]["listStaleArtifacts"]) >= 1


# ---------------------------------------------------------------
# _fdictComputeMaxDataMtimeByStep
# ---------------------------------------------------------------


def test_compute_max_data_mtime_single_step():
    dictStep = _fdictBuildStep()
    dictWorkflow = {"listSteps": [dictStep]}
    dictResult = _fdictComputeMaxDataMtimeByStep(
        dictWorkflow, {"/ws/stepA/data.out": 1200},
    )
    assert dictResult == {"0": "1200"}


def test_compute_max_data_mtime_ignores_plot_files():
    dictStep = _fdictBuildStep()
    dictWorkflow = {"listSteps": [dictStep]}
    dictResult = _fdictComputeMaxDataMtimeByStep(
        dictWorkflow,
        {
            "/ws/stepA/data.out": 1000,
            "/ws/stepA/figure.pdf": 9999,
        },
    )
    assert dictResult == {"0": "1000"}


def test_compute_max_data_mtime_picks_max_of_multiple():
    dictStep = _fdictBuildStep({
        "saOutputDataFiles": ["a.dat", "b.dat", "c.dat"],
    })
    dictWorkflow = {"listSteps": [dictStep]}
    dictResult = _fdictComputeMaxDataMtimeByStep(
        dictWorkflow,
        {
            "/ws/stepA/a.dat": 100,
            "/ws/stepA/b.dat": 500,
            "/ws/stepA/c.dat": 300,
        },
    )
    assert dictResult == {"0": "500"}


def test_compute_max_data_mtime_omits_step_without_files():
    dictStep = _fdictBuildStep({"saOutputDataFiles": []})
    dictWorkflow = {"listSteps": [dictStep]}
    dictResult = _fdictComputeMaxDataMtimeByStep(dictWorkflow, {})
    assert dictResult == {}


# ---------------------------------------------------------------
# _fdictComputeMarkerMtimeByStep
# ---------------------------------------------------------------


def test_compute_marker_mtime_present():
    sStepDir = "/workspace/stepA"
    sMarkerPath = (
        "/workspace/.vaibify/test_markers/"
        + fsMarkerNameFromStepDirectory(sStepDir)
    )
    dictPathsByStep = {0: sMarkerPath}
    dictResult = _fdictComputeMarkerMtimeByStep(
        dictPathsByStep, {sMarkerPath: "1750000000"},
    )
    assert dictResult == {"0": "1750000000"}


def test_compute_marker_mtime_absent_omits_step():
    dictPathsByStep = {
        0: "/workspace/.vaibify/test_markers/missing.json",
    }
    assert _fdictComputeMarkerMtimeByStep(dictPathsByStep, {}) == {}


def test_collect_marker_paths_uses_helper():
    dictWorkflow = {
        "listSteps": [
            {"sDirectory": "stepA"},
            {"sDirectory": ""},
            {"sDirectory": "stepB"},
        ],
    }
    dictResult = fdictHandleCollectMarkerPathsByStep(
        dictWorkflow, "/workspace/DemoRepo",
        "/workspace/DemoRepo/.vaibify/workflows/demo.json",
    )
    assert dictResult[0] == (
        "/workspace/DemoRepo/.vaibify/test_markers/demo/stepA.json"
    )
    assert 1 not in dictResult
    assert dictResult[2] == (
        "/workspace/DemoRepo/.vaibify/test_markers/demo/stepB.json"
    )


def test_collect_marker_paths_empty_repo_returns_empty():
    dictWorkflow = {"listSteps": [{"sDirectory": "stepA"}]}
    assert fdictHandleCollectMarkerPathsByStep(
        dictWorkflow, "",
        "/workspace/Repo/.vaibify/workflows/demo.json",
    ) == {}


def test_collect_marker_paths_empty_workflow_path_returns_empty():
    dictWorkflow = {"listSteps": [{"sDirectory": "stepA"}]}
    assert fdictHandleCollectMarkerPathsByStep(
        dictWorkflow, "/workspace/Repo", "",
    ) == {}


def test_collect_marker_paths_namespace_separates_workflows():
    dictWorkflow = {"listSteps": [{"sDirectory": "shared"}]}
    dictResultA = fdictHandleCollectMarkerPathsByStep(
        dictWorkflow, "/workspace/Repo",
        "/workspace/Repo/.vaibify/workflows/wfa.json",
    )
    dictResultB = fdictHandleCollectMarkerPathsByStep(
        dictWorkflow, "/workspace/Repo",
        "/workspace/Repo/.vaibify/workflows/wfb.json",
    )
    assert dictResultA[0] == (
        "/workspace/Repo/.vaibify/test_markers/wfa/shared.json"
    )
    assert dictResultB[0] == (
        "/workspace/Repo/.vaibify/test_markers/wfb/shared.json"
    )
    assert dictResultA[0] != dictResultB[0]


def test_marker_name_sanitizes_paths():
    assert fsMarkerNameFromStepDirectory("/a/b/c") == "a~1b~1c.json"
    assert fsMarkerNameFromStepDirectory(
        "step01/") == "step01.json"


# ---------------------------------------------------------------
# fbReconcileUserVerificationTimestamps
# ---------------------------------------------------------------


def test_reconcile_strips_timestamp_when_user_untested():
    dictWorkflow = {"listSteps": [
        {"dictVerification": {
            "sUser": "untested", "sLastUserUpdate": _S_STALE}},
    ]}
    bChanged = fbReconcileUserVerificationTimestamps(dictWorkflow)
    assert bChanged is True
    dictVerify = dictWorkflow["listSteps"][0]["dictVerification"]
    assert "sLastUserUpdate" not in dictVerify
    assert dictVerify["sUser"] == "untested"


def test_reconcile_preserves_timestamp_when_user_passed():
    dictWorkflow = {"listSteps": [
        {"dictVerification": {
            "sUser": "passed", "sLastUserUpdate": _S_FRESH}},
    ]}
    bChanged = fbReconcileUserVerificationTimestamps(dictWorkflow)
    assert bChanged is False
    dictVerify = dictWorkflow["listSteps"][0]["dictVerification"]
    assert dictVerify["sLastUserUpdate"] == _S_FRESH


def test_reconcile_noop_when_no_timestamp_present():
    dictWorkflow = {"listSteps": [
        {"dictVerification": {"sUser": "untested"}},
    ]}
    assert fbReconcileUserVerificationTimestamps(dictWorkflow) is False


def test_reconcile_strips_timestamp_when_user_failed():
    dictWorkflow = {"listSteps": [
        {"dictVerification": {
            "sUser": "failed", "sLastUserUpdate": _S_FRESH}},
    ]}
    bChanged = fbReconcileUserVerificationTimestamps(dictWorkflow)
    assert bChanged is True
    assert "sLastUserUpdate" not in (
        dictWorkflow["listSteps"][0]["dictVerification"]
    )


# ---------------------------------------------------------------
# Test source mtime helpers (lineage gate)
# ---------------------------------------------------------------


def _fdictBuildStepWithTests(sStepDir="stepA"):
    return {
        "sDirectory": sStepDir,
        "saDataCommands": ["python data.py"],
        "saPlotCommands": ["python plot.py"],
        "saOutputDataFiles": ["data.out"],
        "saPlotFiles": ["figure.pdf"],
        "dictTests": {
            "dictQualitative": {"saCommands": [], "sFilePath": ""},
            "dictQuantitative": {
                "saCommands": [], "sFilePath": "", "sStandardsPath": "",
            },
            "dictIntegrity": {"saCommands": [], "sFilePath": ""},
            "listUserTests": [],
        },
    }


def test_resolveTestSourcePaths_returns_three_canonical():
    dictStep = _fdictBuildStepWithTests("stepA")
    listPaths = _flistResolveTestSourcePaths(
        dictStep, {"sRepoRoot": "/repo"},
    )
    assert "/repo/stepA/tests/test_integrity_stepA.py" in listPaths
    assert "/repo/stepA/tests/test_qualitative_stepA.py" in listPaths
    assert "/repo/stepA/tests/test_quantitative_stepA.py" in listPaths


def test_resolveTestSourcePaths_includes_user_tests():
    dictStep = _fdictBuildStepWithTests("stepA")
    dictStep["dictTests"]["listUserTests"] = [
        {"sFilePath": "stepA/tests/test_extra.py"},
    ]
    listPaths = _flistResolveTestSourcePaths(
        dictStep, {"sRepoRoot": "/repo"},
    )
    assert "/repo/stepA/tests/test_extra.py" in listPaths


def test_resolveTestSourcePaths_no_directory_empty():
    dictStep = {"sDirectory": "", "dictTests": {}}
    assert _flistResolveTestSourcePaths(dictStep, {}) == []


def test_computeMaxTestSourceMtime_picks_latest_present():
    dictStep = _fdictBuildStepWithTests("stepA")
    dictWorkflow = {"listSteps": [dictStep]}
    dictModTimes = {
        "/repo/stepA/tests/test_integrity_stepA.py": 1000,
        "/repo/stepA/tests/test_qualitative_stepA.py": 2500,
        "/repo/stepA/tests/test_quantitative_stepA.py": 1700,
    }
    dictResult = _fdictComputeMaxTestSourceMtimeByStep(
        dictWorkflow, dictModTimes,
        dictVars={"sRepoRoot": "/repo"},
    )
    assert dictResult == {"0": "2500"}


def test_computeMaxTestSourceMtime_omits_steps_without_test_files():
    dictStep = _fdictBuildStepWithTests("stepA")
    dictWorkflow = {"listSteps": [dictStep]}
    dictResult = _fdictComputeMaxTestSourceMtimeByStep(
        dictWorkflow, dictModTimes={},
        dictVars={"sRepoRoot": "/repo"},
    )
    assert dictResult == {}


def test_computeMaxTestSourceMtime_subset_present():
    dictStep = _fdictBuildStepWithTests("stepA")
    dictWorkflow = {"listSteps": [dictStep]}
    dictResult = _fdictComputeMaxTestSourceMtimeByStep(
        dictWorkflow,
        dictModTimes={
            "/repo/stepA/tests/test_integrity_stepA.py": 5000,
        },
        dictVars={"sRepoRoot": "/repo"},
    )
    assert dictResult == {"0": "5000"}


def test_computeMaxTestSourceMtime_preserves_zero_mtime():
    """A test source file existing with mtime=0 (e.g. placed by a sync
    that did not preserve mtimes) is still a valid contract. The
    helper must return "0" — *key present* — so the frontend can
    distinguish 'contract exists, ancient' from 'no contract'."""
    dictStep = _fdictBuildStepWithTests("stepA")
    dictWorkflow = {"listSteps": [dictStep]}
    dictResult = _fdictComputeMaxTestSourceMtimeByStep(
        dictWorkflow,
        dictModTimes={
            "/repo/stepA/tests/test_integrity_stepA.py": 0,
            "/repo/stepA/tests/test_qualitative_stepA.py": 0,
            "/repo/stepA/tests/test_quantitative_stepA.py": 0,
        },
        dictVars={"sRepoRoot": "/repo"},
    )
    assert "0" in dictResult
    assert dictResult["0"] == "0"


# ---------------------------------------------------------------
# _fdictComputeTestCategoryMtimes (per-category UI display)
# ---------------------------------------------------------------


def test_computeTestCategoryMtimes_includes_all_three():
    dictStep = _fdictBuildStepWithTests("stepA")
    dictWorkflow = {"listSteps": [dictStep]}
    dictResult = _fdictComputeTestCategoryMtimes(
        dictWorkflow,
        dictModTimes={
            "/repo/stepA/tests/test_integrity_stepA.py": 1000,
            "/repo/stepA/tests/test_qualitative_stepA.py": 2000,
            "/repo/stepA/tests/test_quantitative_stepA.py": 3000,
        },
        dictVars={"sRepoRoot": "/repo"},
    )
    assert dictResult == {
        "0": {
            "integrity": "1000",
            "qualitative": "2000",
            "quantitative": "3000",
        },
    }


def test_computeTestCategoryMtimes_omits_missing_categories():
    """Only categories whose source file exists on disk appear in
    the per-step subdict. The frontend uses key presence to decide
    whether to display a 'Test file modified' line for the category.
    """
    dictStep = _fdictBuildStepWithTests("stepA")
    dictWorkflow = {"listSteps": [dictStep]}
    dictResult = _fdictComputeTestCategoryMtimes(
        dictWorkflow,
        dictModTimes={
            "/repo/stepA/tests/test_quantitative_stepA.py": 5000,
        },
        dictVars={"sRepoRoot": "/repo"},
    )
    assert dictResult == {"0": {"quantitative": "5000"}}


def test_computeTestCategoryMtimes_omits_steps_with_no_files():
    dictStep = _fdictBuildStepWithTests("stepA")
    dictWorkflow = {"listSteps": [dictStep]}
    dictResult = _fdictComputeTestCategoryMtimes(
        dictWorkflow, dictModTimes={},
        dictVars={"sRepoRoot": "/repo"},
    )
    assert dictResult == {}


def test_computeTestCategoryMtimes_preserves_zero_mtime():
    """Same key-presence-not-truthiness contract as the per-step
    aggregate. Zero is a real timestamp and must round-trip."""
    dictStep = _fdictBuildStepWithTests("stepA")
    dictWorkflow = {"listSteps": [dictStep]}
    dictResult = _fdictComputeTestCategoryMtimes(
        dictWorkflow,
        dictModTimes={
            "/repo/stepA/tests/test_integrity_stepA.py": 0,
            "/repo/stepA/tests/test_qualitative_stepA.py": 1000,
        },
        dictVars={"sRepoRoot": "/repo"},
    )
    assert dictResult == {
        "0": {"integrity": "0", "qualitative": "1000"},
    }


def test_stale_user_check_resolves_plot_paths_once_per_attested_step():
    """Switch-time perf invariant: ``_flistResolvePlotPaths`` is called
    once per user-attested step in the pre-pass, never interleaved
    with per-step evaluation. A future refactor that re-introduces a
    nested resolution loop would fail this counter test.
    """
    from unittest.mock import patch
    from vaibify.gui.fileStatusManager import _fbCheckStaleUserVerification
    dictAttested = {
        "sDirectory": "/repo/attA",
        "saPlotFiles": ["one.png", "two.png"],
        "dictVerification": {
            "sUser": "passed",
            "sLastUserUpdate": "2026-05-01T12:00:00Z",
        },
    }
    dictUnattested = {
        "sDirectory": "/repo/unA",
        "saPlotFiles": ["x.png"],
        "dictVerification": {"sUser": "untested"},
    }
    dictWorkflow = {
        "listSteps": [dictAttested, dictAttested, dictUnattested],
        "sPlotDirectory": "Plot",
        "sFigureType": "png",
    }
    with patch(
        "vaibify.gui.fileStatusManager._flistResolvePlotPaths",
        wraps=lambda dictStep, dictVars: [],
    ) as mockResolve:
        _fbCheckStaleUserVerification(dictWorkflow, dictModTimes={})
    assert mockResolve.call_count == 2


def test_stale_user_check_skips_resolution_when_no_steps_are_attested():
    """When every step is untested, the resolver is never invoked."""
    from unittest.mock import patch
    from vaibify.gui.fileStatusManager import _fbCheckStaleUserVerification
    dictWorkflow = {
        "listSteps": [
            {
                "sDirectory": "/repo/s1",
                "saPlotFiles": ["p.png"],
                "dictVerification": {"sUser": "untested"},
            }
        ] * 5,
    }
    with patch(
        "vaibify.gui.fileStatusManager._flistResolvePlotPaths",
        wraps=lambda dictStep, dictVars: [],
    ) as mockResolve:
        _fbCheckStaleUserVerification(dictWorkflow, dictModTimes={})
    assert mockResolve.call_count == 0


def test_stale_user_check_attested_step_with_no_plot_files_is_safe():
    """An attested step that declares no plot files still goes through
    the resolver (one call) but the evaluation must short-circuit with
    no false-positive staleness. Guards against a regression that
    treats an empty plot list as 'no timestamp anchor', which would
    re-set sUser to untested on any L1-ready workflow."""
    from vaibify.gui.fileStatusManager import _fbCheckStaleUserVerification
    dictWorkflow = {
        "listSteps": [
            {
                "sDirectory": "/repo/s1",
                "saPlotFiles": [],
                "dictVerification": {
                    "sUser": "passed",
                    "sLastUserUpdate": "2026-05-01T12:00:00Z",
                },
            },
        ],
        "sPlotDirectory": "Plot",
        "sFigureType": "png",
    }
    bChanged = _fbCheckStaleUserVerification(
        dictWorkflow, dictModTimes={},
    )
    assert bChanged is False, (
        "Attested step with empty plot list must not trigger a "
        "stale-verdict flip."
    )
    assert (
        dictWorkflow["listSteps"][0]["dictVerification"]["sUser"]
        == "passed"
    ), "sUser must remain 'passed' when there are no plot files."
