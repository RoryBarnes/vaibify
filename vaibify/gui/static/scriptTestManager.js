/* Vaibify — Test generation, running, and state (extracted from scriptApplication.js) */

var VaibifyTestManager = (function () {
    "use strict";

    var setExpandedUnitTests = new Set();
    var setGeneratingInFlight = new Set();
    var setGeneratedTestsPending = new Set();
    var setStepsWithData = new Set();
    var dictTestMarkerRunIds = {};
    var _dictSeenNewTestFiles = {};
    var _bFirstTestFilePoll = true;
    var _dictFalsificationByStep = {};
    /* Step index -> {category: [file names no run has recorded]}. */
    var _dictNeverRunFilesByStep = {};
    /* Step index -> {category: {sNote, listFiles}}: the server's
       sentence about test files no command is known to run, and the
       files it names. */
    var _dictUnrunFileNotesByStep = {};
    var _setFalsificationFetchInFlight = new Set();

    /* --- Test Generation --- */

    async function fnGenerateTests(iStep) {
        var dictWorkflow = VaibifyApp.fdictGetWorkflow();
        var step = dictWorkflow.listSteps[iStep];
        if (setGeneratingInFlight.has(iStep)) return;
        if (step && (step.saTestCommands || []).length > 0) {
            var bConfirmed = await new Promise(function (resolve) {
                VaibifyApp.fnShowConfirmModal(
                    "Replace Tests",
                    "Tests already exist for this step. Replacing " +
                    "them writes a fresh set from the step's current " +
                    "outputs, over vaibify's own test files. Any " +
                    "earlier test file vaibify cannot prove is its " +
                    "own unedited output is kept, and listed " +
                    "afterwards for you to delete.",
                    function () { resolve(true); },
                    {fnOnCancel: function () { resolve(false); }}
                );
            });
            if (!bConfirmed) return;
        }
        setGeneratingInFlight.add(iStep);
        VaibifyApp.fnRenderStepList();
        try {
            var sContainerId = VaibifyApp.fsGetContainerId();
            var dictResult = await VaibifyApi.fdictPost(
                "/api/steps/" + sContainerId + "/" + iStep +
                "/generate-test",
                {}
            );
            setGeneratingInFlight.delete(iStep);
            if (dictResult.bNeedsFallback) {
                VaibifyApp.fnRenderStepList();
                VaibifyApp.fnShowConfirmModal(
                    "Claude Code Not Found",
                    "Test generation requires Claude Code, " +
                    "which is not installed in this container. " +
                    "You can use the Anthropic API instead " +
                    "(requires an API key, may incur charges).",
                    function () { fnShowApiKeyDialog(iStep); }
                );
                return;
            }
            if (dictResult.bNeedsOverwriteConfirm) {
                VaibifyApp.fnRenderStepList();
                var listFiles = dictResult.listModifiedFiles || [];
                VaibifyApp.fnShowConfirmModal(
                    "Custom Test Files Detected",
                    "The following test files have been " +
                    "customized and will be overwritten:\n\n" +
                    listFiles.join("\n") +
                    "\n\nProceed with overwrite?",
                    function () {
                        fnGenerateTestsForced(iStep);
                    }
                );
                return;
            }
            if (!dictResult.bGenerated) {
                VaibifyApp.fnRenderStepList();
                VaibifyApp.fnShowToast("No tests generated", "error");
                VaibifyApp.fnShowErrorModal(
                    "Test generation failed:\n\n" +
                    (dictResult.sMessage || "No tests generated")
                );
                return;
            }
            fnHandleGeneratedTest(iStep, dictResult);
        } catch (error) {
            setGeneratingInFlight.delete(iStep);
            VaibifyApp.fnRenderStepList();
            if (fbIsMissingOutputsRefusal(error)) {
                VaibifyApp.fnShowToast(error.message, "error");
                return;
            }
            VaibifyApp.fnShowErrorModal(
                "Test generation failed:\n\n" +
                (error.message || String(error))
            );
        }
    }

    var _DICT_RERECORD_WHAT = {
        quantitative: "the values recorded when the tests were written",
        qualitative: "the column names and keys recorded when the tests " +
            "were written",
    };

    async function fnRerecordCategoryFromOutputs(iStep, sCategory) {
        /* A failed tier's tests compare the step's outputs with what was
           recorded when they were written. Re-recording is a judgment
           that the current outputs are right, so the researcher makes
           it, told what it replaces and what to do instead. */
        if (setGeneratingInFlight.has(iStep) ||
                !(await _fbConfirmRerecord(iStep, sCategory))) return;
        setGeneratingInFlight.add(iStep);
        VaibifyApp.fnRenderStepList();
        try {
            var dictResult = await VaibifyApi.fdictPost(
                "/api/steps/" + VaibifyApp.fsGetContainerId() + "/" + iStep +
                "/generate-test-deterministic", {sCategory: sCategory});
            setGeneratingInFlight.delete(iStep);
            if (dictResult.bNeedsOverwriteConfirm) {
                VaibifyApp.fnRenderStepList();
                VaibifyApp.fnShowErrorModal("Nothing was re-recorded: " +
                    "these test files were edited by hand, and only " +
                    "Replace Tests may overwrite them:\n\n" +
                    (dictResult.listModifiedFiles || []).join("\n"));
                return;
            }
            fnHandleGeneratedTest(iStep, dictResult);
        } catch (error) {
            setGeneratingInFlight.delete(iStep);
            VaibifyApp.fnRenderStepList();
            VaibifyApp.fnShowToast(
                VaibifyUtilities.fsSanitizeErrorForUser(error.message),
                "error");
        }
    }

    function _fbConfirmRerecord(iStep, sCategory) {
        var sLabel = VaibifyUtilities.fsTestCategoryLabel(sCategory);
        return new Promise(function (resolve) {
            VaibifyApp.fnShowConfirmModal(
                "Re-record the " + sLabel.toLowerCase() + "?",
                "The " + sLabel.toLowerCase() + " of step " +
                VaibifyApp.fsComputeStepLabel(iStep) + " compare its " +
                "outputs with " + _DICT_RERECORD_WHAT[sCategory] + ". " +
                "Re-recording replaces those with the step's current " +
                "outputs. Do it only if you have checked that the " +
                "current outputs are right; if they are not, fix the " +
                "step and run it again instead.",
                function () { resolve(true); },
                {sConfirmLabel: "Re-record",
                    fnOnCancel: function () { resolve(false); }}
            );
        });
    }

    function fbIsMissingOutputsRefusal(error) {
        /* The hub refuses before writing anything and names the files;
           its sentence is the toast. */
        return ((error && error.dictDetail) || {}).sRefusal ===
            "outputs-missing";
    }

    async function fnGenerateTestsForced(iStep) {
        setGeneratingInFlight.add(iStep);
        VaibifyApp.fnRenderStepList();
        try {
            var sContainerId = VaibifyApp.fsGetContainerId();
            var dictResult = await VaibifyApi.fdictPost(
                "/api/steps/" + sContainerId + "/" + iStep +
                "/generate-test",
                {bForceOverwrite: true}
            );
            setGeneratingInFlight.delete(iStep);
            fnHandleGeneratedTest(iStep, dictResult);
        } catch (error) {
            setGeneratingInFlight.delete(iStep);
            VaibifyApp.fnRenderStepList();
            VaibifyApp.fnShowErrorModal(
                "Test generation failed:\n\n" +
                (error.message || String(error))
            );
        }
    }

    function _fnAdoptStepAsSaved(iStep, dictResult) {
        /* A route that changed a step's tests saved the step and
           answers with it as saved: its categories, the hub's words
           for them, its verdict on the step's tests, and the
           fingerprints of what it wrote. The page adopts all of it
           and derives none. */
        var dictWorkflow = VaibifyApp.fdictGetWorkflow();
        var dictStep = dictWorkflow.listSteps[iStep];
        var dictSaved = dictResult.dictStep || {};
        dictStep.dictTests = dictSaved.dictTests || dictStep.dictTests;
        dictStep.dictVerification = dictSaved.dictVerification ||
            dictStep.dictVerification;
        dictStep.saTestCommands = dictSaved.saTestCommands || [];
        VaibifyApp.fnStoreStepTestAnswers(iStep, dictResult.dictTestAnswers);
        VaibifyApp.fnAdoptSavedWorkflowFingerprints(
            dictResult.sWorkflowFingerprint,
            dictResult.sExactSourceFingerprint);
    }

    function fnHandleGeneratedTest(iStep, dictResult) {
        /* The hub has already recorded the generated tests and saved the
           step, so the page adopts that step as saved. It used to rebuild
           each category here and save it back, which dropped the hub's
           verdict: an N/A tier's reason, and the error a tier the
           generator could not derive must show. */
        _fnAdoptStepAsSaved(iStep, dictResult);
        var dictStep = VaibifyApp.fdictGetWorkflow().listSteps[iStep];
        var dictTally = _fdictTallyGeneratedCategories(dictResult);
        if (!setExpandedUnitTests.has(iStep)) {
            setExpandedUnitTests.add(iStep);
        }
        VaibifyApp.fnRenderStepList();
        var sStepLabel = VaibifyApp.fsComputeStepLabel(iStep);
        if (dictTally.listErrors.length > 0) {
            /* Each tier's own reason, from the payload: a fallback
               that could not run names both what vaibify failed to
               read and why no model was asked. */
            VaibifyApp.fnShowErrorModal(
                "These test categories failed to generate:\n\n" +
                dictTally.listErrors.join("\n") +
                "\n\nFix manually or ask a coding agent to fix.");
        }
        VaibifyApp.fnShowToast(
            sStepLabel + ": " + dictTally.iGenerated +
            " of 3 test categories generated" +
            (dictTally.iNotApplicable > 0 ?
                ", " + dictTally.iNotApplicable + " not applicable" : "") +
            ((dictStep.saTestCommands || []).length > 0 ?
                ". Running\u2026" : "."),
            dictTally.listErrors.length === 0 ? "success" : "error");
        fnNotifyStochasticity(sStepLabel, dictResult);
        _fnOfferKeptFilesThenRun(iStep, dictResult);
    }

    async function _fnOfferKeptFilesThenRun(iStep, dictResult) {
        /* A regeneration keeps an earlier test file it cannot prove is
           vaibify's unedited output, and no command runs it any more,
           so it holds its tier at untested. The hub's sentence says
           which and why; the researcher decides, before the fresh
           tests run, whether they go. */
        var listKeptTests = (dictResult.listSupersededKeptFiles || [])
            .filter(function (sFile) { return /^test_.*\.py$/.test(sFile); });
        if (listKeptTests.length > 0 &&
                await _fbConfirmDeletingKeptFiles(iStep, dictResult)) {
            await _fnPostUnusedTestDeletion(iStep, listKeptTests);
        } else if (dictResult.sSupersededNotice) {
            VaibifyApp.fnShowToast(VaibifyApp.fsComputeStepLabel(iStep) +
                ": " + dictResult.sSupersededNotice, "warning");
        }
        var dictStep = VaibifyApp.fdictGetWorkflow().listSteps[iStep];
        if (dictStep && (dictStep.saTestCommands || []).length > 0) {
            fnRunStepTests(iStep);
        }
    }

    function _fbConfirmDeletingKeptFiles(iStep, dictResult) {
        return new Promise(function (resolve) {
            VaibifyApp.fnShowConfirmModal(
                "Delete the earlier test files too?",
                VaibifyApp.fsComputeStepLabel(iStep) + ": " +
                dictResult.sSupersededNotice + "\n\nNo test command " +
                "runs them now, so they keep their tests at untested. " +
                "Delete them, with the standards files they read?",
                function () { resolve(true); },
                {sConfirmLabel: "Delete them", sCancelLabel: "Keep them",
                    fnOnCancel: function () { resolve(false); }}
            );
        });
    }

    function _fdictTallyGeneratedCategories(dictResult) {
        var dictTally = {iGenerated: 0, iNotApplicable: 0, listErrors: []};
        ["qualitative", "quantitative", "integrity"].forEach(
            function (sCategory) {
                var dictCatResult = dictResult["dict" +
                    sCategory.charAt(0).toUpperCase() +
                    sCategory.slice(1)];
                if (!dictCatResult) return;
                if (dictCatResult.sError) {
                    dictTally.listErrors.push(
                        VaibifyUtilities.fsTestCategoryLabel(sCategory) +
                        ": " + dictCatResult.sError);
                } else if (dictCatResult.sNotApplicableReason) {
                    dictTally.iNotApplicable += 1;
                } else {
                    dictTally.iGenerated += 1;
                }
            });
        return dictTally;
    }

    function fnNotifyStochasticity(sStepLabel, dictResult) {
        var dictQ = dictResult && dictResult.dictQuantitative;
        if (!dictQ) return;
        var sClass = dictQ.sStochasticityClassification || "";
        if (sClass === "stochastic") {
            VaibifyApp.fnShowToast(
                sStepLabel + ": stochastic outputs detected. " +
                "Standards use distributional metrics " +
                "(Mean, P5, P25, P50, P75, P95, std).",
                "info");
        } else if (sClass === "stochastic_unseeded") {
            VaibifyApp.fnShowToast(
                sStepLabel + ": stochastic outputs without a fixed " +
                "seed. Tolerance is a placeholder \u2014 seed the " +
                "source of randomness, then regenerate.",
                "warning");
        } else if (sClass === "unintrospectable") {
            /* What happened, from the payload. This toast claimed
               "Standards came from the LLM fallback" from 2026-04 to
               2026-10, and no LLM ran: the generator only reports the
               introspector's error. */
            VaibifyApp.fnShowToast(
                fsDescribeUnintrospectable(sStepLabel, dictQ),
                "warning");
        }
    }

    function fsDescribeUnintrospectable(sStepLabel, dictQ) {
        var iStandards = dictQ.iStandardCount || 0;
        var sError = dictQ.sIntrospectorError || "";
        return sStepLabel + ": the introspector could not parse " +
            "this step's outputs, so " +
            (iStandards === 0 ? "no quantitative standards were " +
                "derived" : iStandards + " quantitative standard(s) " +
                "were derived") +
            (sError ? " (" + sError + ")" : "") + ".";
    }

    function fnShowApiKeyDialog(iStep) {
        var elModal = document.getElementById("modalApiConfirm");
        elModal.style.display = "flex";
        elModal.dataset.step = iStep;
        fnRefreshProviderKeyStatus();
    }

    async function fnRefreshProviderKeyStatus() {
        /* Browser-only capability read: the backend reports only
           bConfigured plus the host command -- never the key value. */
        var elStatus = document.getElementById("textApiKeyStatus");
        var elConfirm = document.getElementById("btnApiConfirm");
        elStatus.textContent = "Checking for a configured API key...";
        elConfirm.disabled = true;
        try {
            var dictStatus = await VaibifyApi.fdictGet(
                "/api/provider-key/anthropic");
            if (dictStatus.bConfigured) {
                elStatus.textContent =
                    "An Anthropic API key is configured on this host.";
                elConfirm.disabled = false;
            } else {
                elStatus.textContent =
                    "No Anthropic API key is configured. On the " +
                    "host, run: " + dictStatus.sConfigureCommand +
                    " and then reopen this dialog.";
            }
        } catch (error) {
            elStatus.textContent =
                "Could not check the API key status: " + error.message;
        }
    }

    function fnFinalizeGeneratedTest(iStep) {
        setGeneratedTestsPending.delete(iStep);
        var dictWorkflow = VaibifyApp.fdictGetWorkflow();
        var dictStep = dictWorkflow.listSteps[iStep];
        if (!dictStep.dictVerification) {
            dictStep.dictVerification = {
                sUnitTest: "untested", sUser: "untested",
            };
        }
        dictStep.dictVerification.sQualitative = "untested";
        dictStep.dictVerification.sQuantitative = "untested";
        dictStep.dictVerification.sIntegrity = "untested";
        dictStep.dictVerification.sUnitTest = "untested";
        VaibifyApp.fnSaveStepUpdate(iStep, {
            dictTests: dictStep.dictTests,
            dictVerification: dictStep.dictVerification,
        });
        VaibifyApp.fnRenderStepList();
    }

    async function fnCancelGeneratedTest(iStep) {
        setGeneratedTestsPending.delete(iStep);
        var sContainerId = VaibifyApp.fsGetContainerId();
        try {
            await VaibifyApi.fnDelete(
                "/api/steps/" + sContainerId + "/" + iStep +
                "/generated-test"
            );
        } catch (error) {
            VaibifyApp.fnShowToast("Delete failed", "error");
        }
        var dictWorkflow = VaibifyApp.fdictGetWorkflow();
        var dictStep = dictWorkflow.listSteps[iStep];
        dictStep.saTestCommands = [];
        dictStep.saTestFiles = [];
        dictStep.dictTests = {
            dictQualitative: {saCommands: [], sFilePath: ""},
            dictQuantitative: {
                saCommands: [], sFilePath: "", sStandardsPath: "",
            },
            dictIntegrity: {saCommands: [], sFilePath: ""},
            listUserTests: [],
        };
        VaibifyApp.fnRenderStepList();
    }

    async function fnGenerateTestsWithApi(iStep) {
        /* No raw key crosses the browser: the backend resolves the
           stored provider key through secretManager at request time. */
        VaibifyApp.fnShowToast(
            "Generating tests via API...", "success");
        var sContainerId = VaibifyApp.fsGetContainerId();
        try {
            var dictResult = await VaibifyApi.fdictPost(
                "/api/steps/" + sContainerId + "/" + iStep +
                "/generate-test",
                {bUseApi: true}
            );
            fnHandleGeneratedTest(iStep, dictResult);
        } catch (error) {
            VaibifyApp.fnShowToast(
                VaibifyUtilities.fsSanitizeErrorForUser(error.message),
                "error");
        }
    }

    function fnBindApiConfirmModal() {
        document.getElementById("btnApiCancel").addEventListener(
            "click", function () {
                document.getElementById("modalApiConfirm")
                    .style.display = "none";
            }
        );
        document.getElementById("btnApiConfirm").addEventListener(
            "click", function () {
                var elModal = document.getElementById("modalApiConfirm");
                var iStep = parseInt(elModal.dataset.step);
                elModal.style.display = "none";
                fnGenerateTestsWithApi(iStep);
            }
        );
    }

    /* --- Test Running --- */

    async function fnRunCategoryTests(iStepIndex, sCategory) {
        var sContainerId = VaibifyApp.fsGetContainerId();
        try {
            var dictResult = await VaibifyApi.fdictPost(
                "/api/steps/" + sContainerId + "/" + iStepIndex +
                "/run-test-category",
                {sCategory: sCategory}
            );
            fnUpdateCategoryTestState(
                iStepIndex, sCategory, dictResult);
        } catch (error) {
            VaibifyApp.fnShowErrorModal(
                "Test run failed: " + error.message);
        }
    }

    /* --- Falsification attestation (non-gating) --- */

    function fdictGetFalsificationState(iStepIndex) {
        return _dictFalsificationByStep[iStepIndex] || null;
    }

    async function fnFetchFalsificationState(iStepIndex) {
        if (_setFalsificationFetchInFlight.has(iStepIndex)) return;
        var sContainerId = VaibifyApp.fsGetContainerId();
        if (!sContainerId) return;
        _setFalsificationFetchInFlight.add(iStepIndex);
        var sRequestedPath = VaibifyApp.fsGetWorkflowPath() || "";
        try {
            var dictResult = await VaibifyApi.fdictGet(
                "/api/steps/" + sContainerId + "/" + iStepIndex +
                "/falsification"
            );
            /* Step numbers repeat across a container's projects: an
               answer for the project the dashboard left is not this
               project's step. */
            if (sRequestedPath !== (VaibifyApp.fsGetWorkflowPath() || "")) {
                return;
            }
            _dictFalsificationByStep[iStepIndex] = dictResult;
            VaibifyApp.fnRenderStepList();
        } catch (error) {
            if (sRequestedPath !== (VaibifyApp.fsGetWorkflowPath() || "")) {
                return;
            }
            VaibifyApp.fnShowToast(
                "Falsification status fetch failed: " +
                error.message, "error");
        } finally {
            _setFalsificationFetchInFlight.delete(iStepIndex);
        }
    }

    async function fdictRunFalsification(iStepIndex) {
        var sContainerId = VaibifyApp.fsGetContainerId();
        if (!sContainerId) return;
        try {
            await VaibifyApi.fdictPostRaw(
                "/api/steps/" + sContainerId + "/" + iStepIndex +
                "/run-falsification"
            );
        } catch (error) {
            VaibifyApp.fnShowErrorModal(
                "Falsification check refused: " + error.message);
            return;
        }
        var dictState = _dictFalsificationByStep[iStepIndex] || {};
        dictState.dictInFlight = {sPhase: "starting"};
        _dictFalsificationByStep[iStepIndex] = dictState;
        VaibifyApp.fnRenderStepList();
        _fnPollFalsificationUntilDone(iStepIndex);
    }

    function _fnPollFalsificationUntilDone(iStepIndex, sWorkflowPath) {
        // Transient completion poll: alive only while a run this
        // session started is in flight, then stops. Not a standing
        // poll loop -- and it stops when the dashboard leaves the
        // project it is watching.
        var sPolledPath = sWorkflowPath === undefined ?
            (VaibifyApp.fsGetWorkflowPath() || "") : sWorkflowPath;
        setTimeout(async function () {
            if (sPolledPath !== (VaibifyApp.fsGetWorkflowPath() || "")) {
                return;
            }
            await fnFetchFalsificationState(iStepIndex);
            var dictState = _dictFalsificationByStep[iStepIndex];
            if (dictState && dictState.dictInFlight) {
                _fnPollFalsificationUntilDone(iStepIndex, sPolledPath);
            }
        }, 5000);
    }

    async function fnRunStepTests(iStepIndex) {
        var sContainerId = VaibifyApp.fsGetContainerId();
        if (!sContainerId) return;
        var dictWorkflow = VaibifyApp.fdictGetWorkflow();
        var step = dictWorkflow.listSteps[iStepIndex];
        if (!step || !step.saTestCommands ||
            step.saTestCommands.length === 0) return;
        VaibifyApp.fnShowToast("Running tests for Step " +
            VaibifyApp.fsComputeStepLabel(iStepIndex) + "...", "success");
        try {
            var dictResult = await VaibifyApi.fdictPostRaw(
                "/api/steps/" + sContainerId + "/" +
                iStepIndex + "/run-tests"
            );
            step.dictVerification = step.dictVerification || {};
            var dictSpoken = fdictApplyRunVerdict(iStepIndex, dictResult);
            fnApplyCategoryResults(
                step, dictResult.dictCategoryResults, dictSpoken);
            if (!dictSpoken.bAggregate) {
                step.dictVerification.sUnitTest =
                    dictResult.bPassed ? "passed" : "failed";
            }
            VaibifyApp.fnClearOutputModified(iStepIndex);
            _fnAdoptWhatTheHubSaved(dictResult);
            VaibifyApp.fnRenderStepList();
            VaibifyApp.fnUpdateHighlightState();
            var sOutput = fsCollectTestOutput(dictResult);
            _fnToastRunOutcome(iStepIndex, "Tests", dictResult.bPassed);
            VaibifyFigureViewer.fnDisplayTestOutput(
                sOutput, dictResult.bPassed);
        } catch (error) {
            VaibifyApp.fnShowToast(
                VaibifyUtilities.fsSanitizeErrorForUser(error.message),
                "error");
        }
    }

    function _fnAdoptWhatTheHubSaved(dictResult) {
        /* A test-run route records the run and saves the step before
           it answers, and its answer carries the fingerprints of what
           it saved. The page adopts those and sends nothing back. It
           used to re-send the verdict, and the hub refused that save
           as a stale edit after every run: the run had stored the
           tests' output in the step, so the page's fingerprint was
           already old. */
        VaibifyApp.fnAdoptSavedWorkflowFingerprints(
            (dictResult || {}).sWorkflowFingerprint,
            (dictResult || {}).sExactSourceFingerprint);
    }

    var LIST_TEST_AXIS_KEYS = [
        "sUnitTest", "sIntegrity", "sQualitative", "sQuantitative"];

    function _fdictStoreHubTestAxes(dictVerify, dictAxes) {
        /* The hub's own value for each test axis, stored as given.
           "error" (a refused standards file) and "unnecessary" are
           the hub's words: no result on the same answer can say them,
           so the page never infers an axis the hub has sent. Returns
           what the hub thereby spoke for: every category, and the
           aggregate when it sent one. */
        for (var i = 0; i < LIST_TEST_AXIS_KEYS.length; i++) {
            var sKey = LIST_TEST_AXIS_KEYS[i];
            if (typeof dictAxes[sKey] === "string") {
                dictVerify[sKey] = dictAxes[sKey];
            }
        }
        return {
            integrity: true, qualitative: true, quantitative: true,
            bAggregate: typeof dictAxes.sUnitTest === "string",
        };
    }

    function fdictApplyRunVerdict(iStepIndex, dictResult) {
        /* A test run answers with the hub's verdict: its value for
           each test axis (dictTestAxes), and the category states it
           derived from the runs it just made. The page stores the axes
           as given and composes none. Where an answer carries no axes,
           the states are applied as a poll's are: a command that
           exited 0 says nothing about a test file it did not run.
           Returns {category: true} for the categories the hub spoke
           for, and bAggregate when it gave the aggregate too. */
        var dictSpoken = {};
        var dictWorkflow = VaibifyApp.fdictGetWorkflow();
        var dictStep = dictWorkflow && dictWorkflow.listSteps
            ? dictWorkflow.listSteps[iStepIndex] : null;
        var dictStates = (dictResult || {}).dictCategoryStates || {};
        var dictAxes = (dictResult || {}).dictTestAxes;
        if (!dictStep) return dictSpoken;
        dictStep.dictVerification = dictStep.dictVerification || {};
        /* The hub's fold of the axes it sends: the Unit Tests verdict
           and each category's answer, stored as given. */
        VaibifyApp.fnStoreStepTestAnswers(
            iStepIndex, (dictResult || {}).dictTestAnswers);
        if (dictAxes && typeof dictAxes === "object") {
            dictSpoken = _fdictStoreHubTestAxes(
                dictStep.dictVerification, dictAxes);
        } else {
            fbApplyCategoryStates(dictStep.dictVerification, dictStates);
        }
        for (var sCategory in dictStates) {
            if (!(dictStates[sCategory] || {}).bHasMarkerInfo) continue;
            dictSpoken[sCategory] = true;
            _fnRecordCategoryFileNotes(
                iStepIndex, sCategory, dictStates[sCategory]);
        }
        if (!dictSpoken.bAggregate &&
                typeof dictResult.sUnitTest === "string") {
            dictStep.dictVerification.sUnitTest = dictResult.sUnitTest;
            dictSpoken.bAggregate = true;
        }
        return dictSpoken;
    }

    function _fbExitStatusMayPaint(dictVerify, sVerifyKey, dictSpoken, sName) {
        /* An exit status sets a category only when the hub said
           nothing of it, and never over the hub's "error". */
        return !(dictSpoken || {})[sName] &&
            dictVerify[sVerifyKey] !== "error";
    }

    function fnApplyCategoryResults(
        step, dictCategoryResults, dictSpoken
    ) {
        if (!dictCategoryResults) return;
        var dictTests = step.dictTests || {};
        var dictMap = {
            dictIntegrity: "sIntegrity",
            dictQualitative: "sQualitative",
            dictQuantitative: "sQuantitative",
        };
        for (var sKey in dictMap) {
            var dictCat = dictCategoryResults[sKey];
            if (dictCat) {
                if (_fbExitStatusMayPaint(
                        step.dictVerification, dictMap[sKey], dictSpoken,
                        sKey.slice(4).toLowerCase())) {
                    step.dictVerification[dictMap[sKey]] =
                        dictCat.bPassed ? "passed" : "failed";
                }
                if (dictTests[sKey]) {
                    dictTests[sKey].sLastOutput =
                        dictCat.sOutput || "";
                }
            }
        }
    }

    function fsCollectTestOutput(dictResult) {
        var listParts = [];
        var dictCats = dictResult.dictCategoryResults || {};
        for (var sKey in dictCats) {
            var sOutput = (dictCats[sKey].sOutput || "").trim();
            if (sOutput) listParts.push(sOutput);
        }
        if (listParts.length > 0) return listParts.join("\n\n");
        return dictResult.sOutput || "(no output)";
    }

    /* --- Test State --- */

    function fnUpdateCategoryTestState(
        iStepIndex, sCategory, dictResult
    ) {
        var dictWorkflow = VaibifyApp.fdictGetWorkflow();
        var dictStep = dictWorkflow.listSteps[iStepIndex];
        if (!dictStep.dictVerification) {
            dictStep.dictVerification = {
                sUnitTest: "untested", sUser: "untested",
            };
        }
        var sKey = "s" + sCategory.charAt(0).toUpperCase() +
            sCategory.slice(1);
        var dictSpoken = fdictApplyRunVerdict(iStepIndex, dictResult);
        if (_fbExitStatusMayPaint(
                dictStep.dictVerification, sKey, dictSpoken, sCategory)) {
            dictStep.dictVerification[sKey] =
                dictResult.bPassed ? "passed" : "failed";
        }
        var sCatKey = "dict" + sCategory.charAt(0).toUpperCase() +
            sCategory.slice(1);
        var dictTests = dictStep.dictTests || {};
        if (dictTests[sCatKey] && dictResult.sOutput) {
            dictTests[sCatKey].sLastOutput = dictResult.sOutput;
        }
        if (!dictSpoken.bAggregate) {
            fnComputeAggregateTestState(iStepIndex);
        }
        VaibifyApp.fnClearOutputModified(iStepIndex);
        _fnAdoptWhatTheHubSaved(dictResult);
        VaibifyApp.fnRenderStepList();
        _fnToastRunOutcome(iStepIndex,
            VaibifyUtilities.fsTestCategoryLabel(sCategory),
            dictResult.bPassed);
        VaibifyFigureViewer.fnDisplayTestOutput(
            dictResult.sOutput || "(no output)", dictResult.bPassed);
    }

    function _fnToastRunOutcome(iStepIndex, sWhat, bPassed) {
        /* What the run did, and, when the tests that ran passed but a
           tier is still held back by a file no command runs, the hub's
           own sentence about that file: "passed" with nothing on the
           screen changing told the researcher nothing. A failure says
           where its output went. */
        if (!bPassed) {
            VaibifyApp.fnShowToast(sWhat + " failed. The test output " +
                "is in the viewer.", "error");
            return;
        }
        var listHeld = flistTierHoldingNotes(iStepIndex);
        if (!listHeld.length) {
            VaibifyApp.fnShowToast(sWhat + " passed", "success");
            return;
        }
        VaibifyApp.fnShowToast("The tests that ran passed. " +
            listHeld.join(" "), "warning");
    }

    function flistTierHoldingNotes(iStep) {
        /* The hub's sentences about files that hold a tier back, tier by
           tier: the ones a run's pass cannot clear. */
        var dictNotes = _dictUnrunFileNotesByStep[String(iStep)] || {};
        return ["integrity", "qualitative", "quantitative"].map(
            function (sCategory) {
                return (dictNotes[sCategory] || {}).sNote || "";
            }).filter(function (sNote) { return Boolean(sNote); });
    }

    function fnComputeAggregateTestState(iStepIndex) {
        var dictWorkflow = VaibifyApp.fdictGetWorkflow();
        var dictStep = dictWorkflow.listSteps[iStepIndex];
        var dictVerify = VaibifyApp.fdictGetVerification(dictStep);
        var dictTests = VaibifyApp.fdictGetTests(dictStep);
        var listCategories = [
            "qualitative", "quantitative", "integrity"];
        var bAllPassed = true;
        var bAnyFailed = false;
        for (var i = 0; i < listCategories.length; i++) {
            var sCategory = listCategories[i];
            var sCatKey = "dict" +
                sCategory.charAt(0).toUpperCase() +
                sCategory.slice(1);
            var dictCat = dictTests[sCatKey] || {};
            if ((dictCat.saCommands || []).length === 0) continue;
            var sKey = "s" +
                sCategory.charAt(0).toUpperCase() +
                sCategory.slice(1);
            var sCatState = dictVerify[sKey] || "untested";
            if (sCatState !== "passed") bAllPassed = false;
            if (sCatState === "failed" || sCatState === "error") {
                bAnyFailed = true;
            }
        }
        if (bAnyFailed) {
            dictVerify.sUnitTest = "failed";
        } else if (bAllPassed) {
            dictVerify.sUnitTest = "passed";
        } else {
            dictVerify.sUnitTest = "untested";
        }
    }

    function _fsCategoryExitStatus(dictCatEntry, sResult) {
        /* What a pipeline run's exit statuses say of one category. */
        if (dictCatEntry && typeof dictCatEntry === "object") {
            return dictCatEntry.sStatus || sResult;
        }
        return typeof dictCatEntry === "string" ? dictCatEntry : sResult;
    }

    function fnApplyTestResultToCategories(
        dictStep, sResult, sOutput, dictCategoryResults, dictSpoken
    ) {
        /* The exit status sets a category only where the hub's event
           did not speak for it (dictSpoken, from fdictApplyRunVerdict)
           and never over the hub's "error": a command that exited 0
           says nothing of a test file it did not run. Each category's
           output is kept either way. */
        var dictVerify = dictStep.dictVerification;
        var dictTests = dictStep.dictTests || {};
        var listKeys = [
            ["dictIntegrity", "sIntegrity"],
            ["dictQualitative", "sQualitative"],
            ["dictQuantitative", "sQuantitative"],
        ];
        for (var i = 0; i < listKeys.length; i++) {
            var sCatKey = listKeys[i][0];
            var sVerifyKey = listKeys[i][1];
            var dictCat = dictTests[sCatKey] || {};
            if ((dictCat.saCommands || []).length === 0) continue;
            var dictCatEntry = (dictCategoryResults || {})[sCatKey];
            if (_fbExitStatusMayPaint(
                    dictVerify, sVerifyKey, dictSpoken,
                    sCatKey.slice(4).toLowerCase())) {
                dictVerify[sVerifyKey] = _fsCategoryExitStatus(
                    dictCatEntry, sResult);
            }
            var sCatOutput = (dictCatEntry &&
                typeof dictCatEntry === "object")
                ? dictCatEntry.sOutput : sOutput;
            if (sCatOutput) dictCat.sLastOutput = sCatOutput;
        }
    }

    function fnHandleTestResult(dictEvent) {
        var dictWorkflow = VaibifyApp.fdictGetWorkflow();
        var iStep = dictEvent.iStepNumber - 1;
        var dictStep = dictWorkflow.listSteps[iStep];
        if (!dictStep.dictVerification) {
            dictStep.dictVerification = {
                sUnitTest: "untested", sUser: "untested",
            };
        }
        /* A pipeline run's event carries the hub's verdict on the
           runs it made, exactly as a test-run route's answer does. The
           exit status sets the aggregate, and a category, only where
           that verdict is silent. */
        var dictSpoken = fdictApplyRunVerdict(iStep, dictEvent);
        if (!dictSpoken.bAggregate) {
            dictStep.dictVerification.sUnitTest = dictEvent.sResult;
        }
        fnApplyTestResultToCategories(
            dictStep, dictEvent.sResult, dictEvent.sOutput || "",
            dictEvent.dictCategoryResults || null, dictSpoken);
        VaibifyApp.fnClearOutputModified(iStep);
        var dictUpdate = {
            dictVerification: dictStep.dictVerification,
        };
        if (dictStep.dictTests) {
            dictUpdate.dictTests = dictStep.dictTests;
        }
        VaibifyApp.fnSaveStepUpdate(iStep, dictUpdate);
        VaibifyApp.fnRenderStepList();
        VaibifyApp.fnUpdateHighlightState();
        var sLabel = dictEvent.sResult === "passed" ?
            "Tests passed" : "Tests FAILED";
        var sStepLabel = VaibifyApp.fsComputeStepLabel(iStep);
        VaibifyApp.fnShowToast("Step " + sStepLabel + ": " + sLabel,
            dictEvent.sResult === "passed" ? "success" : "error");
    }

    /* --- Test UI --- */

    function fnViewCategoryTestFile(iStepIndex, sCategory) {
        var dictWorkflow = VaibifyApp.fdictGetWorkflow();
        var dictStep = dictWorkflow.listSteps[iStepIndex];
        var dictTests = VaibifyApp.fdictGetTests(dictStep);
        var sCatKey = "dict" + sCategory.charAt(0).toUpperCase() +
            sCategory.slice(1);
        var dictCat = dictTests[sCatKey] || {};
        var sFilePath = dictCat.sFilePath || "";
        if (!sFilePath) {
            VaibifyApp.fnShowToast(
                "No test file for this category", "error");
            return;
        }
        var sDir = dictStep.sDirectory || "";
        VaibifyFigureViewer.fnDisplayInNextViewer(sFilePath, sDir);
    }

    function fnViewStandardsFile(iStepIndex, sCategory) {
        var dictWorkflow = VaibifyApp.fdictGetWorkflow();
        var dictStep = dictWorkflow.listSteps[iStepIndex];
        var dictTests = VaibifyApp.fdictGetTests(dictStep);
        var sCatKey = "dict" + sCategory.charAt(0).toUpperCase() +
            sCategory.slice(1);
        var dictCat = dictTests[sCatKey] || {};
        var sStandardsPath = dictCat.sStandardsPath || "";
        if (!sStandardsPath) {
            VaibifyApp.fnShowToast(
                "No standards file for this category", "error");
            return;
        }
        var sDir = dictStep.sDirectory || "";
        VaibifyFigureViewer.fnDisplayInNextViewer(
            sStandardsPath, sDir);
    }

    function fnAddTestItem(iStep, sType) {
        if (sType === "user") {
            VaibifyApp.fnShowInputModal(
                "Test name",
                "e.g. Check convergence tolerance",
                function (sValue) {
                    _fnSaveUserTest(iStep, sValue);
                }
            );
            return;
        }
        var sLabel = sType === "file" ?
            "Test file path" : "Test command";
        var sPlaceholder = sType === "file" ?
            "e.g. test_step01.py" : "e.g. pytest test_step01.py";
        VaibifyApp.fnShowInputModal(
            sLabel, sPlaceholder, function (sValue) {
                _fnSaveTestItem(iStep, sType, sValue);
            });
    }

    async function _fnSaveTestItem(iStep, sType, sValue) {
        var dictWorkflow = VaibifyApp.fdictGetWorkflow();
        var dictStep = dictWorkflow.listSteps[iStep];
        var sKey = sType === "file" ?
            "saTestFiles" : "saTestCommands";
        if (!dictStep[sKey]) dictStep[sKey] = [];
        dictStep[sKey].push(sValue.trim());
        var dictUpdate = {};
        dictUpdate[sKey] = dictStep[sKey];
        await VaibifyApp.fnSaveStepUpdate(iStep, dictUpdate);
        VaibifyApp.fnRenderStepList();
    }

    async function _fnSaveUserTest(iStep, sName) {
        var dictWorkflow = VaibifyApp.fdictGetWorkflow();
        var dictStep = dictWorkflow.listSteps[iStep];
        if (!dictStep.dictTests) {
            dictStep.dictTests = VaibifyApp.fdictGetTests(dictStep);
        }
        if (!dictStep.dictTests.listUserTests) {
            dictStep.dictTests.listUserTests = [];
        }
        dictStep.dictTests.listUserTests.push({
            sName: sName.trim(),
            sCommand: "",
            sFilePath: "",
        });
        await VaibifyApp.fnSaveStepUpdate(iStep, {
            dictTests: dictStep.dictTests,
        });
        VaibifyApp.fnRenderStepList();
    }

    function fnEditTestFile(iStepIndex, iCmdIdx) {
        var dictWorkflow = VaibifyApp.fdictGetWorkflow();
        var step = dictWorkflow.listSteps[iStepIndex];
        if (!step) return;
        var sCmd = (step.saTestCommands || [])[iCmdIdx];
        if (!sCmd) return;
        var sFilePath = sCmd
            .replace(/^python\s+-m\s+pytest\s+/, "")
            .replace(/^pytest\s+/, "")
            .replace(/\s+(-v|--verbose)(\s|$).*$/, "")
            .trim();
        var sDir = step.sDirectory || "";
        if (sFilePath.charAt(0) !== "/" && sDir) {
            sFilePath = sDir + "/" + sFilePath;
        }
        VaibifyFigureViewer.fnDisplayInNextViewer(sFilePath, sDir);
    }

    function fnDeleteTestCommand(iStepIndex, iCmdIdx) {
        VaibifyApp.fnShowConfirmModal(
            "Delete Test",
            "Delete this test command and its test file? " +
            "This cannot be undone.",
            async function () {
                var dictWorkflow = VaibifyApp.fdictGetWorkflow();
                var step = dictWorkflow.listSteps[iStepIndex];
                if (!step) return;
                var listCmds = step.saTestCommands || [];
                if (iCmdIdx >= listCmds.length) return;
                listCmds.splice(iCmdIdx, 1);
                step.dictVerification = step.dictVerification || {};
                step.dictVerification.sUnitTest = "untested";
                await VaibifyApp.fnSaveStepUpdate(iStepIndex, {
                    saTestCommands: listCmds,
                    dictVerification: step.dictVerification,
                });
                VaibifyApp.fnRenderStepList();
            }
        );
    }

    /* --- Test Markers --- */

    function fnApplyTestMarkers(dictMarkers) {
        var bAnyChanged = false;
        for (var sIndex in dictMarkers) {
            var iStep = parseInt(sIndex, 10);
            var dictEntry = dictMarkers[sIndex];
            if (!fbApplyStepMarker(iStep, dictEntry)) continue;
            bAnyChanged = true;
            // A result that no longer stands is restored to "untested"
            // silently: a toast about pass/fail would be misleading.
            if (dictEntry.bStale) continue;
            fnAnnounceNewExternalRun(iStep, dictEntry);
        }
        if (bAnyChanged) VaibifyApp.fnRenderStepList();
    }

    function fnAnnounceNewExternalRun(iStep, dictEntry) {
        /* One toast per RUN, not per poll: the server names the newest
           run, and a run already announced is not announced again. */
        var dictRun = dictEntry.dictMarker || {};
        var sIndex = String(iStep);
        if (!dictRun.sRunId || dictTestMarkerRunIds[sIndex] === dictRun.sRunId)
            return;
        dictTestMarkerRunIds[sIndex] = dictRun.sRunId;
        /* "External" is the hub's word, not the page's guess: the hub
           says which runs it started (bHubStarted), and a poll can
           read one of those before its own answer reaches the page. */
        if (dictRun.bHubStarted) return;
        var sLabel = VaibifyApp.fsComputeStepLabel(iStep);
        var iExitStatus = dictRun.iExitStatus || 0;
        var sVerb = iExitStatus === 0 ? "passed" : "failed";
        var sVariant = iExitStatus === 0 ? "success" : "error";
        VaibifyApp.fnShowToast(
            "Step " + sLabel + ": tests " + sVerb +
            " (external run detected)", sVariant
        );
    }

    function fbApplyStepMarker(iStep, dictEntry) {
        var dictWorkflow = VaibifyApp.fdictGetWorkflow();
        var dictStep = dictWorkflow && dictWorkflow.listSteps
            ? dictWorkflow.listSteps[iStep] : null;
        if (!dictStep) return false;
        var dictVerify = dictStep.dictVerification || {};
        dictStep.dictVerification = dictVerify;
        var bNamesChanged = fbRecordNeverRunFiles(
            iStep, dictEntry.dictCategoryStates || {});
        return fbApplyCategoryStates(
            dictVerify, dictEntry.dictCategoryStates || {}) || bNamesChanged;
    }

    function fbRecordNeverRunFiles(iStep, dictCategoryStates) {
        /* The server names the test files no run has ever recorded;
           kept per step for the tier rows, never saved with the
           workflow. Returns True when the names changed, so the rows
           re-render with them. */
        var dictNames = {};
        for (var sCategory in dictCategoryStates) {
            var listNames =
                (dictCategoryStates[sCategory] || {}).listNeverRunFiles;
            if (listNames && listNames.length) {
                dictNames[sCategory] = listNames.slice();
            }
        }
        var sKey = String(iStep);
        var dictNotes = _fdictUnrunFileNotes(dictCategoryStates);
        var bChanged = JSON.stringify([dictNames, dictNotes]) !==
            JSON.stringify([_dictNeverRunFilesByStep[sKey] || {},
                _dictUnrunFileNotesByStep[sKey] || {}]);
        _dictNeverRunFilesByStep[sKey] = dictNames;
        _dictUnrunFileNotesByStep[sKey] = dictNotes;
        return bChanged;
    }

    function _fdictUnrunFileNote(dictState) {
        /* The hub's sentences about a category's test files that no
           command is known to run: the one for files holding the tier
           back, with the files it names, and the warning for files
           whose last results still pass (sPassingNote). Null when the
           hub sent neither. The page shows them and composes none. */
        if (!dictState || !(dictState.sUnrunFilesNote ||
                dictState.sUndeclaredPassingNote ||
                dictState.sUnneededTierNote)) return null;
        return {
            sNote: dictState.sUnrunFilesNote || "",
            listFiles: (dictState.listUndeclaredFiles || []).concat(
                dictState.listCoverageUnknownFiles || []),
            sPassingNote: dictState.sUndeclaredPassingNote || "",
            sUnneededNote: dictState.sUnneededTierNote || "",
            listDeletable: _flistDeletableFilesOfState(dictState),
        };
    }

    function _flistDeletableFilesOfState(dictState) {
        /* The files the hub PROVED no test command names, the only ones
           offered for deletion. A file whose coverage vaibify could not
           read may be the one a command runs, so it is never offered;
           the hub checks every name again before deleting. */
        var listFiles = (dictState.listUndeclaredFiles || []).concat(
            dictState.listUndeclaredPassingFiles || [],
            dictState.listUnneededTierFiles || []);
        return listFiles.filter(function (sFile, iIndex) {
            return listFiles.indexOf(sFile) === iIndex;
        });
    }

    function _fdictUnrunFileNotes(dictCategoryStates) {
        var dictNotes = {};
        for (var sCategory in dictCategoryStates) {
            var dictNote = _fdictUnrunFileNote(
                dictCategoryStates[sCategory]);
            if (dictNote) dictNotes[sCategory] = dictNote;
        }
        return dictNotes;
    }

    function _fnRecordCategoryFileNotes(iStep, sCategory, dictState) {
        /* One category's names and note, from a test run's answer: the
           other categories keep what the last poll said of them. */
        var sKey = String(iStep);
        var dictNames = _dictNeverRunFilesByStep[sKey] || {};
        var dictNotes = _dictUnrunFileNotesByStep[sKey] || {};
        var listNames = (dictState || {}).listNeverRunFiles || [];
        var dictNote = _fdictUnrunFileNote(dictState);
        if (listNames.length) dictNames[sCategory] = listNames.slice();
        else delete dictNames[sCategory];
        if (dictNote) dictNotes[sCategory] = dictNote;
        else delete dictNotes[sCategory];
        _dictNeverRunFilesByStep[sKey] = dictNames;
        _dictUnrunFileNotesByStep[sKey] = dictNotes;
    }

    function fsUnrunTestFilesNote(iStep, sCategory) {
        var dictNote = (_dictUnrunFileNotesByStep[String(iStep)] ||
            {})[sCategory];
        return dictNote ? dictNote.sNote : "";
    }

    function fsUndeclaredPassingTestFilesNote(iStep, sCategory) {
        /* The hub's warning about this tier's test files that no
           command names and whose last results still pass. The hub
           decides which tiers and files it is about; "" when it sent
           none. */
        var dictNote = (_dictUnrunFileNotesByStep[String(iStep)] ||
            {})[sCategory];
        return dictNote ? dictNote.sPassingNote : "";
    }

    function fsUnneededTierFilesNote(iStep, sCategory) {
        /* The hub's note about files left in a tier the step declares
           not applicable: information, never a warning. */
        var dictNote = (_dictUnrunFileNotesByStep[String(iStep)] ||
            {})[sCategory];
        return dictNote ? dictNote.sUnneededNote : "";
    }

    function flistDeletableTestFiles(iStep, sCategory) {
        var dictNote = (_dictUnrunFileNotesByStep[String(iStep)] ||
            {})[sCategory];
        return dictNote ? (dictNote.listDeletable || []).slice() : [];
    }

    async function fnDeleteUnusedTestFiles(iStep, listFileNames) {
        /* Asks first, naming each file, then lets the hub re-check and
           delete them. The answer's sentence is the hub's report of
           what went and what stayed, and a fresh poll redraws the tiers
           from what is left in the folder. */
        var bConfirmed = await _fbConfirmUnusedTestDeletion(
            iStep, listFileNames);
        if (!bConfirmed) return;
        await _fnPostUnusedTestDeletion(iStep, listFileNames);
    }

    async function _fnPostUnusedTestDeletion(iStep, listFileNames) {
        var sContainerId = VaibifyApp.fsGetContainerId();
        try {
            var dictResult = await VaibifyApi.fdictPost(
                "/api/steps/" + sContainerId + "/" + iStep +
                "/delete-unused-test-files",
                {listTestFileNames: listFileNames});
            VaibifyApp.fnShowToast(dictResult.sMessage,
                (dictResult.listKept || []).length ? "warning" : "success");
        } catch (error) {
            VaibifyApp.fnShowToast(
                VaibifyUtilities.fsSanitizeErrorForUser(error.message),
                "error");
        }
        await VaibifyPolling.fnPollFileStatusOnce(sContainerId);
    }

    function _fbConfirmUnusedTestDeletion(iStep, listFileNames) {
        var sLabel = VaibifyApp.fsComputeStepLabel(iStep);
        var bOne = listFileNames.length === 1;
        return new Promise(function (resolve) {
            VaibifyApp.fnShowConfirmModal(
                "Delete " + (bOne ? listFileNames[0] : "these test files") +
                    "?",
                (bOne ? "" : listFileNames.join("\n") + "\n\n") +
                "No test command of step " + sLabel + " names " +
                (bOne ? "this file" : "these files") + ". Deleting " +
                (bOne ? "it" : "them") + " also deletes the standards " +
                "file each one reads, unless the step's tests use it. " +
                "If the project's repository has committed " +
                (bOne ? "it" : "them") + ", git keeps the earlier copy.",
                function () { resolve(true); },
                {sConfirmLabel: "Delete",
                    fnOnCancel: function () { resolve(false); }}
            );
        });
    }

    function flistGetTierNotesForStep(iStep) {
        /* Everything one step's tier rows draw from this module's
           record of the hub's file notes, for the step card's render
           hash: a poll that changes only these must still redraw the
           card, or a note about a file already deleted stays up. */
        var sKey = String(iStep);
        return [_dictNeverRunFilesByStep[sKey] || null,
            _dictUnrunFileNotesByStep[sKey] || null];
    }

    function flistUndeclaredPassingTestFileNotes(iStep) {
        /* Every such warning the hub sent for one step, tier by tier,
           for the step's warning column. */
        return ["integrity", "qualitative", "quantitative"].map(
            function (sCategory) {
                return fsUndeclaredPassingTestFilesNote(iStep, sCategory);
            }).filter(function (sNote) { return Boolean(sNote); });
    }

    function flistNeverRunTestFiles(iStep, sCategory) {
        /* The never-run files the hub's unrun-files sentence does not
           already name: "run it" is no remedy for a file no command
           runs, and that sentence says what is. */
        var sKey = String(iStep);
        var listNamed = ((_dictUnrunFileNotesByStep[sKey] ||
            {})[sCategory] || {}).listFiles || [];
        return (((_dictNeverRunFilesByStep[sKey] || {})[sCategory]) || [])
            .filter(function (sName) {
                return listNamed.indexOf(sName) === -1;
            });
    }

    function fbApplyCategoryStates(dictVerify, dictCategoryStates) {
        /* The server derived each category's state from the marker's
           per-test results; the page only applies it, never recomputes
           it. A category the marker does not speak for is left alone,
           and an "unnecessary" category is never re-locked. */
        var listKeys = [
            ["integrity", "sIntegrity"],
            ["qualitative", "sQualitative"],
            ["quantitative", "sQuantitative"],
        ];
        var bChanged = false;
        for (var i = 0; i < listKeys.length; i++) {
            var dictState = dictCategoryStates[listKeys[i][0]];
            var sVerifyKey = listKeys[i][1];
            if (!dictState || !dictState.bHasMarkerInfo) continue;
            if (dictVerify[sVerifyKey] === "unnecessary") continue;
            if (dictVerify[sVerifyKey] === dictState.sState) continue;
            dictVerify[sVerifyKey] = dictState.sState;
            bChanged = true;
        }
        return bChanged;
    }

    function fnNotifyTestFileChanges(dictChanges) {
        var bSeedOnly = _bFirstTestFilePoll;
        _bFirstTestFilePoll = false;
        for (var sIndex in dictChanges) {
            var iStep = parseInt(sIndex, 10);
            var dictChange = dictChanges[sIndex];
            var listNew = dictChange.listNew || [];
            var listUnseen = flistFilterUnseenTestFiles(
                iStep, listNew
            );
            if (!bSeedOnly && listUnseen.length > 0) {
                var sLabel = VaibifyApp.fsComputeStepLabel(iStep);
                VaibifyApp.fnShowToast(
                    "Step " + sLabel + ": " + listUnseen.length +
                    " new test file(s) discovered", "info"
                );
            }
            var listCustom = dictChange.listCustom || [];
            if (listCustom.length > 0) {
                fnShowCustomTestNotice(iStep, listCustom);
            }
        }
    }

    function flistFilterUnseenTestFiles(iStep, listFiles) {
        var sKey = String(iStep);
        if (!_dictSeenNewTestFiles[sKey]) {
            _dictSeenNewTestFiles[sKey] = {};
        }
        var dictSeen = _dictSeenNewTestFiles[sKey];
        var listUnseen = [];
        for (var i = 0; i < listFiles.length; i++) {
            if (!dictSeen[listFiles[i]]) {
                listUnseen.push(listFiles[i]);
            }
            dictSeen[listFiles[i]] = true;
        }
        return listUnseen;
    }

    function fnShowCustomTestNotice(iStep, listCustomFiles) {
        var elStep = document.querySelector(
            '.step-item[data-index="' + iStep + '"]'
        );
        if (!elStep) return;
        var elExisting = elStep.querySelector(".custom-test-notice");
        if (elExisting) return;
        var elNotice = document.createElement("div");
        elNotice.className = "custom-test-notice";
        elNotice.style.cssText =
            "color:var(--color-yellow,#f1c40f);" +
            "font-size:0.85em;margin-top:4px;";
        elNotice.textContent =
            "Custom test scripts detected: " +
            listCustomFiles.join(", ");
        var elTestArea = elStep.querySelector(".test-section-label");
        if (elTestArea) {
            elTestArea.parentNode.insertBefore(
                elNotice, elTestArea.nextSibling
            );
        }
    }

    /* --- State Accessors --- */

    function fnResetState() {
        dictTestMarkerRunIds = {};
        _dictSeenNewTestFiles = {};
        _bFirstTestFilePoll = true;
        _dictFalsificationByStep = {};
        _dictNeverRunFilesByStep = {};
        _dictUnrunFileNotesByStep = {};
        setStepsWithData.clear();
        setExpandedUnitTests.clear();
        setGeneratingInFlight.clear();
        setGeneratedTestsPending.clear();
        _setFalsificationFetchInFlight.clear();
    }

    /* --- Answering a test category without tests ---
       A category of a step that must be tested is answered by tests or
       by a stated reason. Stating one is the researcher's own act: the
       hub records it in the Project file with their name on it, and
       refuses the same request from an agent. The page asks for the
       words, sends them, and draws what the hub answers. */

    var _S_REASON_EXPLANATION =
        "State why this test category does not apply to this step. " +
        "The reason is saved in the Project file and published with " +
        "it, under your name.";

    function _fdictCategoryAnswerOf(iStep, sCategory) {
        var dictAnswers = VaibifyApp.fdictStepTestAnswers(iStep) || {};
        return (dictAnswers.dictCategories || {})[sCategory] || {};
    }

    function _flistCategoryMenuItems(dictAnswer, sCategory) {
        if (dictAnswer.sAnswer === "not-applicable") {
            return [
                {sLabel: "Change reason\u2026", sAction: "declare"},
                {sLabel: "Withdraw reason", sAction: "withdraw"},
            ];
        }
        var listItems = [];
        if (dictAnswer.sMovableCommand) {
            /* The hub offers a test the step already runs, outside the
               categories, whose file is named for this one. */
            listItems.push({
                sLabel: "Move " + dictAnswer.sMovableFile + " into " +
                    VaibifyUtilities.fsTestCategoryLabel(sCategory),
                sAction: "move", bPrimary: true});
        }
        listItems.push(
            {sLabel: "Not applicable\u2026", sAction: "declare"});
        return listItems;
    }

    function fnOpenCategoryMenu(elAnchor, iStep, sCategory) {
        var dictAnswer = _fdictCategoryAnswerOf(iStep, sCategory);
        var dictStep = VaibifyApp.fdictGetWorkflow().listSteps[iStep];
        /* What the researcher answers is the step as this menu showed
           it: its object, and the fingerprint of the workflow the page
           held then, which the hub compares before it writes. */
        var dictTarget = {
            iStep: iStep, dictStep: dictStep,
            sBaseFingerprint: VaibifyApp.fsGetWorkflowFingerprint(),
        };
        VaibifySyncManager.fnOpenActionMenu(
            elAnchor, _flistCategoryMenuItems(dictAnswer, sCategory),
            function (dictItem) {
                if (dictItem.sAction === "move") {
                    _fnSendCategoryAnswer(
                        dictTarget, "/move-test-command",
                        {sCategory: sCategory,
                         sCommand: dictAnswer.sMovableCommand},
                        "Test moved into " +
                        VaibifyUtilities.fsTestCategoryLabel(sCategory) +
                        ".");
                    return;
                }
                if (dictItem.sAction === "withdraw") {
                    _fnSendCategoryAnswer(
                        dictTarget, "/test-category-not-applicable/withdraw",
                        {sCategory: sCategory}, "Reason withdrawn.");
                    return;
                }
                _fnAskForReason(dictTarget, sCategory, dictAnswer);
            }, {
                sSelector: '.category-menu-btn[data-step="' + iStep +
                    '"][data-category="' + sCategory + '"]',
                fbStillValid: function () {
                    return VaibifyApp.fbStepIsStillAt(dictStep, iStep);
                },
            });
    }

    function _fnAskForReason(dictTarget, sCategory, dictAnswer) {
        VaibifyModals.fnShowReasonModal({
            sTitle: VaibifyUtilities.fsTestCategoryLabel(sCategory) +
                ": not applicable",
            sExplanation: _S_REASON_EXPLANATION,
            sValue: dictAnswer.sReasonBy === "researcher"
                ? dictAnswer.sReason : "",
            iMaxLength: 500,
            sConfirmLabel: "Save reason",
        }, function (sReason) {
            _fnSendCategoryAnswer(
                dictTarget, "/test-category-not-applicable",
                {sCategory: sCategory, sReason: sReason},
                "Reason recorded.");
        });
    }

    var _S_ANSWER_TARGET_CHANGED = "The project changed while this was " +
        "open, so nothing was saved. Open the category's menu again.";

    async function _fnSendCategoryAnswer(
        dictTarget, sPathSuffix, dictBody, sDone
    ) {
        /* The reason dialog stays open for as long as the researcher
           types, and the route names the step by position. Nothing is
           sent once the step at that position is another object, and
           the hub refuses (409) when the workflow moved in a way the
           page has not seen yet. */
        var sContainerId = VaibifyApp.fsGetContainerId();
        var iStep = dictTarget.iStep;
        if (!VaibifyApp.fbStepIsStillAt(dictTarget.dictStep, iStep)) {
            VaibifyApp.fnShowToast(_S_ANSWER_TARGET_CHANGED, "warning");
            return;
        }
        try {
            var dictResult = await VaibifyApi.fdictPost(
                "/api/steps/" + sContainerId + "/" + iStep + sPathSuffix,
                Object.assign(
                    {sBaseFingerprint: dictTarget.sBaseFingerprint},
                    dictBody));
            _fnAdoptStepAsSaved(iStep, dictResult || {});
            VaibifyApp.fnRenderStepList();
            VaibifyApp.fnShowToast(sDone, "info");
            /* The step's Level 1 cell and its blocker are the hub's to
               say, so one poll is asked for now rather than waited
               for. */
            await VaibifyPolling.fnPollFileStatusOnce(sContainerId);
        } catch (error) {
            if (error && error.iStatus === 409 &&
                    /changed since you read it/.test(error.message || "")) {
                VaibifyApp.fnShowToast(_S_ANSWER_TARGET_CHANGED, "warning");
                VaibifyPolling.fnPollFileStatusOnce(sContainerId);
                return;
            }
            VaibifyApp.fnShowToast(
                VaibifyUtilities.fsSanitizeErrorForUser(error.message),
                "error");
        }
    }

    return {
        fnOpenCategoryMenu: fnOpenCategoryMenu,
        fnGenerateTests: fnGenerateTests,
        fnGenerateTestsForced: fnGenerateTestsForced,
        fnHandleGeneratedTest: fnHandleGeneratedTest,
        fnShowApiKeyDialog: fnShowApiKeyDialog,
        fnFinalizeGeneratedTest: fnFinalizeGeneratedTest,
        fnCancelGeneratedTest: fnCancelGeneratedTest,
        fnGenerateTestsWithApi: fnGenerateTestsWithApi,
        fnBindApiConfirmModal: fnBindApiConfirmModal,
        fnRunCategoryTests: fnRunCategoryTests,
        fdictGetFalsificationState: fdictGetFalsificationState,
        fnFetchFalsificationState: fnFetchFalsificationState,
        fdictRunFalsification: fdictRunFalsification,
        fnRunStepTests: fnRunStepTests,
        fnApplyCategoryResults: fnApplyCategoryResults,
        fsCollectTestOutput: fsCollectTestOutput,
        fnUpdateCategoryTestState: fnUpdateCategoryTestState,
        fnComputeAggregateTestState: fnComputeAggregateTestState,
        fnApplyTestResultToCategories: fnApplyTestResultToCategories,
        fnHandleTestResult: fnHandleTestResult,
        fnViewCategoryTestFile: fnViewCategoryTestFile,
        fnViewStandardsFile: fnViewStandardsFile,
        fnAddTestItem: fnAddTestItem,
        fnEditTestFile: fnEditTestFile,
        fnDeleteTestCommand: fnDeleteTestCommand,
        fnApplyTestMarkers: fnApplyTestMarkers,
        fbApplyStepMarker: fbApplyStepMarker,
        flistNeverRunTestFiles: flistNeverRunTestFiles,
        fsUnrunTestFilesNote: fsUnrunTestFilesNote,
        fsUndeclaredPassingTestFilesNote: fsUndeclaredPassingTestFilesNote,
        fsUnneededTierFilesNote: fsUnneededTierFilesNote,
        flistDeletableTestFiles: flistDeletableTestFiles,
        fnDeleteUnusedTestFiles: fnDeleteUnusedTestFiles,
        fnRerecordCategoryFromOutputs: fnRerecordCategoryFromOutputs,
        flistUndeclaredPassingTestFileNotes:
            flistUndeclaredPassingTestFileNotes,
        flistGetTierNotesForStep: flistGetTierNotesForStep,
        fdictApplyRunVerdict: fdictApplyRunVerdict,
        fbApplyCategoryStates: fbApplyCategoryStates,
        fnNotifyTestFileChanges: fnNotifyTestFileChanges,
        flistFilterUnseenTestFiles: flistFilterUnseenTestFiles,
        fnShowCustomTestNotice: fnShowCustomTestNotice,
        fnResetState: fnResetState,
        fsetGetExpandedUnitTests: function () {
            return setExpandedUnitTests;
        },
        fsetGetGeneratingInFlight: function () {
            return setGeneratingInFlight;
        },
        fsetGetStepsWithData: function () {
            return setStepsWithData;
        },
        fbIsTestPending: function (iStep) {
            return setGeneratedTestsPending.has(iStep);
        },
    };
})();
