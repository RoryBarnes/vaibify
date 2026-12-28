/* Vaibify — DOM event binding and delegated click handlers */

var VaibifyEventBindings = (function () {
    "use strict";

    /* --- Delegated Click Handlers --- */

    function _fnHandleEmptyStepStateClick(event, elMatch) {
        /* The zero-step notice acts as well as informs: it opens the
           same New Step modal as the header's "+" button, in the spot
           the researcher is already looking at. */
        VaibifyStepEditor.fnOpenCreateModal();
    }

    function _fnHandleDiscoveredButton(event, elMatch) {
        event.stopPropagation();
        var elDiscItem = elMatch.closest(".discovered-item");
        VaibifyApp.fnAddDiscoveredOutput(
            parseInt(elDiscItem.dataset.step),
            elDiscItem.dataset.file,
            elMatch.dataset.target
        );
    }

    function _fnHandleRemoteBadge(event, elMatch) {
        event.stopPropagation();
        var sRemoteKey = elMatch.dataset.remote || "";
        var elItem = elMatch.closest(".detail-item");
        if (!elItem) return;
        var sResolved = elItem.dataset.resolved || "";
        var sWorkdir = elItem.dataset.workdir || "";
        if (!sResolved || !sRemoteKey) return;
        VaibifySyncManager.fnOpenRemotePicklistForBadge(
            elMatch, sRemoteKey, sResolved, sWorkdir,
        );
    }

    function _fnHandleRowOverflow(event, elMatch) {
        event.stopPropagation();
        var elItem = elMatch.closest(".detail-item");
        if (!elItem) return;
        VaibifySyncManager.fnOpenRowOverflowMenu(elMatch, elItem);
    }

    function _fnHandleCategoryMenu(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        VaibifyTestManager.fnOpenCategoryMenu(
            elMatch, parseInt(elMatch.dataset.step),
            elMatch.dataset.category);
    }

    function _fnHandleTestAdd(event, elMatch) {
        event.stopPropagation();
        VaibifyTestManager.fnAddTestItem(
            parseInt(elMatch.dataset.step),
            elMatch.dataset.testType
        );
    }

    function _fnHandleSectionAdd(event, elMatch) {
        event.stopPropagation();
        VaibifyApp.fnAddNewItem(
            parseInt(elMatch.dataset.step),
            elMatch.dataset.array
        );
    }

    function _fnHandleSignOffButton(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        VaibifyApp.fnOpenSignOffMenu(
            elMatch, parseInt(elMatch.dataset.step));
    }

    function _fnHandleSubTestRow(event, elMatch) {
        var sSubApprover = elMatch.dataset.approver;
        var iSubStep = parseInt(elMatch.dataset.step);
        if (!sSubApprover) return;
        var setSubExp = VaibifyApp.fsetGetExpandedCategory(
            sSubApprover);
        if (setSubExp.has(iSubStep)) {
            setSubExp.delete(iSubStep);
        } else {
            setSubExp.add(iSubStep);
            if (sSubApprover === "quantitative") {
                // On-demand only: the falsification state is read
                // when the researcher opens the quantitative block,
                // never on the poll path.
                VaibifyTestManager.fnFetchFalsificationState(
                    iSubStep);
            }
        }
        VaibifyApp.fnRenderStepList();
    }

    function _fnHandleVerificationExpandable(event, elMatch) {
        var sApprover = elMatch.dataset.approver;
        var iStep = parseInt(elMatch.dataset.step);
        if (sApprover === "unitTest") {
            VaibifyApp.fnToggleUnitTestExpand(iStep);
        } else if (sApprover === "deps") {
            VaibifyApp.fnToggleDepsExpand(iStep);
        }
    }

    function _fnHandleVerificationDeps(event, elMatch) {
        VaibifyApp.fnToggleDepsExpand(
            parseInt(elMatch.dataset.step));
    }

    function _fnHandleMakeStandard(event, elMatch) {
        VaibifyPlotStandards.fnStandardizeAllPlots(
            parseInt(elMatch.dataset.step));
    }

    function _fnHandleCompareStandard(event, elMatch) {
        VaibifyPlotStandards.fnCompareStepPlots(
            parseInt(elMatch.dataset.step));
    }

    function _fnHandleTestFileItem(event, elMatch) {
        VaibifyFigureViewer.fnDisplayFileFromContainer(
            elMatch.textContent.trim()
        );
    }

    function _fnHandleTestLastRun(event, elMatch) {
        VaibifyFigureViewer.fnDisplayFileFromContainer(
            elMatch.dataset.log
        );
    }

    function _fnHandleGenerateTest(event, elMatch) {
        VaibifyTestManager.fnGenerateTests(
            parseInt(elMatch.dataset.step));
    }

    function _fnHandleInteractiveRun(event, elMatch) {
        VaibifyPipelineRunner.fnRunInteractiveStep(
            parseInt(elMatch.dataset.index));
    }

    function _fnHandleInteractivePlots(event, elMatch) {
        VaibifyPipelineRunner.fnRunInteractivePlots(
            parseInt(elMatch.dataset.index));
    }

    function _fnHandleRunTests(event, elMatch) {
        VaibifyTestManager.fnRunStepTests(
            parseInt(elMatch.dataset.step));
    }

    function _fnHandleRunCategory(event, elMatch) {
        VaibifyTestManager.fnRunCategoryTests(
            parseInt(elMatch.dataset.step),
            elMatch.dataset.category);
    }

    function _fnHandleDeleteUnusedTest(event, elMatch) {
        event.stopPropagation();
        VaibifyTestManager.fnDeleteUnusedTestFiles(
            parseInt(elMatch.dataset.step, 10), [elMatch.dataset.file]);
    }

    function _fnHandleRerecordTier(event, elMatch) {
        event.stopPropagation();
        VaibifyTestManager.fnRerecordCategoryFromOutputs(
            parseInt(elMatch.dataset.step, 10), elMatch.dataset.category);
    }

    function _fnHandleRunFalsification(event, elMatch) {
        VaibifyTestManager.fdictRunFalsification(
            parseInt(elMatch.dataset.step));
    }

    function _fnHandleRunData(event, elMatch) {
        VaibifyPipelineRunner.fnRunInteractiveStep(
            parseInt(elMatch.dataset.step));
    }

    function _fnHandleRunPlots(event, elMatch) {
        VaibifyPipelineRunner.fnRunInteractivePlots(
            parseInt(elMatch.dataset.step));
    }

    function _fnHandleAddDeps(event, elMatch) {
        VaibifyDependencyScanner.fnScanDependencies(
            parseInt(elMatch.dataset.step));
    }

    function _fnHandleShowDeps(event, elMatch) {
        VaibifyApp.fnShowDag();
    }

    function _fnHandleRunStep(event, elMatch) {
        VaibifyPipelineRunner.fnRunStepCombined(
            parseInt(elMatch.dataset.step));
    }

    function _fnHandleTestCategoryFile(event, elMatch) {
        VaibifyTestManager.fnViewCategoryTestFile(
            parseInt(elMatch.dataset.step),
            elMatch.dataset.category);
    }

    function _fnHandleTestStandardsLink(event, elMatch) {
        VaibifyTestManager.fnViewStandardsFile(
            parseInt(elMatch.dataset.step),
            elMatch.dataset.category);
    }

    function _fnHandleTestLogLink(event, elMatch) {
        var iLogStep = parseInt(elMatch.dataset.step, 10);
        var sCatKey = elMatch.dataset.category;
        var dictWorkflow = VaibifyApp.fdictGetWorkflow();
        var dictLogStep = dictWorkflow.listSteps[iLogStep];
        var dictLogTests = VaibifyApp.fdictGetTests(dictLogStep);
        var sLogCatKey = "dict" + sCatKey.charAt(0)
            .toUpperCase() + sCatKey.slice(1);
        var sOutput = (dictLogTests[sLogCatKey] || {})
            .sLastOutput || "No test output available.";
        var sVerifyKey = "s" + sCatKey.charAt(0)
            .toUpperCase() + sCatKey.slice(1);
        var bLogPassed = (dictLogStep.dictVerification || {})[
            sVerifyKey] === "passed";
        VaibifyFigureViewer.fnDisplayTestOutput(
            sOutput, bLogPassed);
    }

    function _fnHandleTestEditCmd(event, elMatch) {
        VaibifyTestManager.fnEditTestFile(
            parseInt(elMatch.dataset.step),
            parseInt(elMatch.dataset.idx));
    }

    function _fnHandleTestDeleteCmd(event, elMatch) {
        VaibifyTestManager.fnDeleteTestCommand(
            parseInt(elMatch.dataset.step),
            parseInt(elMatch.dataset.idx));
    }

    function _fnHandleAiDeclarationOpen(event, elMatch) {
        event.stopPropagation();
        var sFilePath = elMatch.dataset.file || "";
        if (!sFilePath) return;
        var sRepoRoot = VaibifyApp.fdictBuildClientVariables()
            .sRepoRoot || "";
        VaibifyFigureViewer.fnDisplayFileInViewer(
            "A", sFilePath, sRepoRoot);
    }

    function _fnHandleAddAiDeclarationStep(event, elMatch) {
        event.stopPropagation();
        VaibifyApp.fdictAddAiDeclarationStep();
    }

    function _fnHandleAiDeclarationGenerate(event, elMatch) {
        event.stopPropagation();
        var sFilePath = elMatch.dataset.file || "";
        if (!sFilePath) return;
        elMatch.disabled = true;
        VaibifyApp.fnGenerateAiDeclarationTemplate(sFilePath);
    }

    function _fnHandleAiDeclarationAttach(event, elMatch) {
        event.stopPropagation();
        var sFilePath = elMatch.dataset.file || "";
        if (!sFilePath) return;
        VaibifyApp.fnAttachAiDeclarationFile(sFilePath);
    }

    function _fnHandleAiDeclarationChoose(event, elMatch) {
        event.stopPropagation();
        VaibifyModals.fnShowFilePickerModal(
            "Choose AI Declaration file",
            "Pick the file that declares how AI assisted this work, " +
                "or type its repo-relative path.",
            VaibifyApp.fnAttachAiDeclarationFile);
    }

    var _DICT_DECLARATION_COMMIT_TOASTS = {
        "clean": ["Declaration file is already committed — push to " +
            "GitHub to publish it.", "info"],
        "committed": ["Declaration file committed — push to GitHub " +
            "to publish it.", "success"],
        "failed": ["Could not commit the declaration file — check " +
            "the Repos panel.", "error"],
    };

    async function _fnHandleAiDeclarationCommit(event, elMatch) {
        // Scoped to the declaration file only: the dialog shows and
        // commits just that file. Committing is not publishing —
        // pushing happens from the Repos panel or the sync buttons.
        var sContainerId = VaibifyApp.fsGetContainerId();
        var sFilePath = elMatch.dataset.file || "";
        if (!sContainerId || !sFilePath) return;
        var sOutcome = await VaibifyManifestCheck.fsCommitSinglePath(
            sContainerId, sFilePath);
        var listToast = _DICT_DECLARATION_COMMIT_TOASTS[sOutcome];
        if (listToast) {
            VaibifyApp.fnShowToast(listToast[0], listToast[1]);
        }
        _fnRefreshDeclarationGitState(sContainerId, sOutcome,
            ["committed", "clean", "failed"]);
    }

    var _DICT_DECLARATION_REMOVE_TOASTS = {
        "removed": ["Declaration file removed from the repo — the " +
            "file stays on disk.", "success"],
        "failed": ["Could not remove the declaration file — check " +
            "the Repos panel.", "error"],
    };

    async function _fnHandleAiDeclarationUntrack(event, elMatch) {
        // Inverse of the commit action: confirms, then commits the
        // removal of the declaration file from git tracking. The
        // file itself stays on disk.
        var sContainerId = VaibifyApp.fsGetContainerId();
        var sFilePath = elMatch.dataset.file || "";
        if (!sContainerId || !sFilePath) return;
        var sOutcome = await VaibifyManifestCheck.fsRemoveSinglePath(
            sContainerId, sFilePath);
        var listToast = _DICT_DECLARATION_REMOVE_TOASTS[sOutcome];
        if (listToast) {
            VaibifyApp.fnShowToast(listToast[0], listToast[1]);
        }
        _fnRefreshDeclarationGitState(sContainerId, sOutcome,
            ["removed", "failed"]);
    }

    function _fnRefreshDeclarationGitState(
        sContainerId, sOutcome, listRefreshOutcomes
    ) {
        // A fresh badge pull flips the Commit/Remove button on the
        // next step-list repaint without waiting for the poll tick.
        // "failed" refreshes too: a partial failure (e.g. rm done,
        // commit refused) changes git state, and a stale button is
        // worse after an error than after a success.
        if (listRefreshOutcomes.indexOf(sOutcome) === -1) return;
        if (typeof VaibifyGitBadges === "undefined") return;
        VaibifyGitBadges.fnRefresh(sContainerId);
    }

    function _fnHandleOpenReposPanel(event, elMatch) {
        event.preventDefault();
        var elTab = document.querySelector(
            '.left-tab[data-panel="repos"]');
        if (elTab) elTab.click();
    }

    function _fnHandleStepsBlockToggle(event, elMatch) {
        VaibifyApp.fnToggleStepsBlockExpand();
    }

    function _fnHandleProjectBlockToggle(event, elMatch) {
        VaibifyApp.fnToggleProjectBlockExpand();
    }

    function _fnHandleOrderingArrow(event, elMatch) {
        // The arrow sits INSIDE a requirement-group banner, whose
        // own handler TOGGLES that group. What keeps the click off it
        // is this entry's POSITION in the registry -- the dispatcher
        // returns after its first match -- not the stopPropagation
        // below, which only keeps the click away from listeners
        // outside the steps panel. Confirmed by mutation: removing
        // stopPropagation alone changes nothing observable.
        event.preventDefault();
        event.stopPropagation();
        VaibifyApp.fnExpandRequirementRow(
            elMatch.dataset.orderingGroup || "",
            elMatch.dataset.orderingRow || "");
        window.requestAnimationFrame(function () {
            var elRow = document.querySelector(
                '.requirement-row-header[data-req="' +
                (elMatch.dataset.orderingRow || "") + '"]');
            if (elRow) {
                elRow.scrollIntoView({
                    behavior: "smooth", block: "center"});
            }
        });
    }

    function _fnHandleRequirementGroupToggle(event, elMatch) {
        VaibifyApp.fnToggleRequirementGroup(elMatch.dataset.group);
    }

    function _fnHandleRequirementRowToggle(event, elMatch) {
        VaibifyApp.fnToggleRequirementRow(elMatch.dataset.req);
    }

    function _fnHandleFileGroupToggle(event, elMatch) {
        VaibifyApp.fnToggleFileGroup(elMatch.dataset.fileGroup);
    }

    function _fnHandleEnvironmentArchiveChoice(event, elMatch) {
        // No preventDefault: the click is what checks the radio.
        VaibifyWorkflowRequirements.fnFollowArchiveChoice(elMatch);
    }

    function _fnHandleProjectAction(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        VaibifyApp.fnRunProjectAction(
            elMatch.dataset.wfAction, elMatch.dataset.wfArg || "",
            elMatch);
    }

    function _fnHandleBulkDeclareNoInput(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        VaibifyApp.fnBulkDeclareNoInputData();
    }

    function _fnHandleOpenArxivConfig(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        VaibifyArxivConfig.fnOpen();
    }

    function _fnHandleViewAiDeclaration(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        VaibifyAiModelConfig.fnOpenView();
    }

    function _fnHandleEditAiDeclaration(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        VaibifyAiModelConfig.fnOpenEdit();
    }

    function _fnHandleViewPromptRecord(event, elMatch) {
        // "View Record" and "Review & Approve" open the same viewer:
        // the review IS reading the record, with Approve at its foot.
        event.preventDefault();
        event.stopPropagation();
        VaibifyPromptRecordViewer.fnOpen();
    }

    function _fnHandleToggleSupervision(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        VaibifyPromptRecordConfig.fnSetSupervision(
            elMatch.dataset.supervision === "on", elMatch);
    }

    function _fnHandleContextTemplate(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        VaibifyProjectContext.fdictGenerateTemplate();
    }

    function _fnHandlePersonalLayerSet(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        VaibifyPersonalLayer.fnDeclareStatus(
            elMatch.dataset.personalStatus || "");
    }

    function _fnHandlePersonalLayerAdd(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        VaibifyPersonalLayer.fnAddCommitment(elMatch);
    }

    function _fnHandleContextImportOpen(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        VaibifyProjectContext.fnOpenImportPicker();
    }

    function _fnHandleContextAdopt(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        VaibifyProjectContext.fnAdoptRepoRoot();
    }

    function _fnHandleOpenPromptRecord(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        VaibifyPromptRecordConfig.fnOpen();
    }

    function _fnHandleVerifyRemote(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        VaibifySyncManager.fnVerifyRemoteFromDashboard(
            elMatch.dataset.service || "", elMatch);
    }

    async function _fnPostDependencyAction(sUrl, dictBody, sDone) {
        var sContainerId = VaibifyApp.fsGetContainerId();
        try {
            await VaibifyApi.fdictPost(sUrl, dictBody);
            VaibifyApp.fnShowToast(sDone, "info");
            await VaibifyPolling.fnPollFileStatusOnce(sContainerId);
        } catch (error) {
            VaibifyApp.fnShowToast(
                VaibifyUtilities.fsSanitizeErrorForUser(error.message),
                "error");
        }
    }

    function _fnHandleDismissDependency(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        _fnPostDependencyAction(
            "/api/steps/" + VaibifyApp.fsGetContainerId() + "/" +
            elMatch.dataset.step + "/dependencies/dismiss",
            {sScannedPath: elMatch.dataset.scanned || "",
             sUpstreamStepId: elMatch.dataset.upstream || ""},
            "Finding dismissed.");
    }

    function _fnHandleRescanDependencies(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        _fnPostDependencyAction(
            "/api/workflow/" + VaibifyApp.fsGetContainerId() +
            "/dependencies/rescan", {}, "Dependencies rescanned.");
    }

    function _fnHandleViewAttestation(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        VaibifyApp.fnShowL3AttestationModal();
    }

    function _fnHandlePushEnvelope(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        var listPaths = [];
        try {
            listPaths = JSON.parse(
                decodeURIComponent(elMatch.dataset.paths || ""));
        } catch (error) {
            listPaths = [];
        }
        VaibifySyncManager.fnPushEnvelopeFromDashboard(
            listPaths, elMatch);
    }

    function _fnHandleStepLevelInfo(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        VaibifyApp.fnShowStepLevelRequirementsModal(
            parseInt(elMatch.dataset.step),
            parseInt(elMatch.dataset.level));
    }

    function _fnHandleStepLevelSectionToggle(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        VaibifyApp.fnToggleStepLevelSection(
            parseInt(elMatch.dataset.step),
            parseInt(elMatch.dataset.level));
    }

    function _fnHandleAlignDirectories(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        VaibifyApp.fnShowConfirmModal(
            "Align directories",
            "Move every nonconforming step directory to its "
            + "name's camel-case form? Each move is a git mv; "
            + "markers, the manifest, and declared paths follow. "
            + "The staged renames appear in the Repos panel until "
            + "you commit.",
            function () {
                VaibifyApp.fdictAlignStepDirectories();
            }
        );
    }

    function _fnHandleStepDescriptionToggle(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        VaibifyApp.fnToggleStepDescription(
            parseInt(elMatch.dataset.step));
    }

    function _fnHandleStepDescriptionEdit(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        VaibifyApp.fnBeginStepDescriptionEdit(
            parseInt(elMatch.dataset.step));
    }

    function _fnHandleStepBannerLevelCell(event, elMatch) {
        // Only step-scope cells carry data-level; the Project
        // banner's cells fall through to the ordinary row click.
        var sLevel = elMatch.dataset.level;
        var elStep = elMatch.closest(".step-item");
        if (!sLevel || !elStep) return;
        event.preventDefault();
        event.stopPropagation();
        VaibifyApp.fnExpandStepLevelSection(
            parseInt(elStep.dataset.index), parseInt(sLevel));
    }

    function _fnHandleFreshnessUncheckedDiagnose(event, elMatch) {
        // The badge, the requirement mark and the warning cell all say
        // "click to run a diagnosis" about a pass that could not be
        // checked against the files; this is that click.
        event.preventDefault();
        event.stopPropagation();
        VaibifyDiagnosis.fnShowDoctorReport(
            "The tests passed, but vaibify could not check whether " +
            "the files still match that run.");
    }

    function _fnHandleToggleBinaryForm(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        VaibifyApp.fnToggleBinaryAddForm();
    }

    function _fnHandleProjectFileLink(event, elMatch) {
        event.preventDefault();
        event.stopPropagation();
        VaibifyFigureViewer.fnDisplayFileFromContainer(
            elMatch.dataset.path);
    }

    var _DICT_CLICK_HANDLERS = {
        // First: the unchecked marks sit inside rows whose own handler
        // would otherwise win (first-match dispatch over closest()).
        ".freshness-unchecked-diagnose":
            _fnHandleFreshnessUncheckedDiagnose,
        ".step-empty-state": _fnHandleEmptyStepStateClick,
        ".btn-discovered": _fnHandleDiscoveredButton,
        ".remote-badge": _fnHandleRemoteBadge,
        // Before the row menu: the category menu's button carries
        // that class too, for its looks, and sits inside a test row.
        ".category-menu-btn": _fnHandleCategoryMenu,
        ".row-overflow-btn": _fnHandleRowOverflow,
        ".test-add": _fnHandleTestAdd,
        ".section-add": _fnHandleSectionAdd,
        ".sign-off-button": _fnHandleSignOffButton,
        ".sub-test-row": _fnHandleSubTestRow,
        ".verification-row.expandable":
            _fnHandleVerificationExpandable,
        '.verification-row[data-approver="deps"]':
            _fnHandleVerificationDeps,
        ".btn-make-standard": _fnHandleMakeStandard,
        ".btn-compare-standard": _fnHandleCompareStandard,
        ".test-file-item": _fnHandleTestFileItem,
        ".test-last-run": _fnHandleTestLastRun,
        ".btn-generate-test": _fnHandleGenerateTest,
        ".btn-interactive-run": _fnHandleInteractiveRun,
        ".btn-interactive-plots": _fnHandleInteractivePlots,
        ".btn-run-tests": _fnHandleRunTests,
        ".btn-run-all-tests": _fnHandleRunTests,
        ".btn-run-category": _fnHandleRunCategory,
        ".btn-delete-unused-test": _fnHandleDeleteUnusedTest,
        ".btn-rerecord-tier": _fnHandleRerecordTier,
        ".btn-run-falsification": _fnHandleRunFalsification,
        ".btn-run-data": _fnHandleRunData,
        ".btn-run-plots": _fnHandleRunPlots,
        ".btn-add-deps": _fnHandleAddDeps,
        ".btn-show-deps": _fnHandleShowDeps,
        ".btn-run-step": _fnHandleRunStep,
        ".test-category-file": _fnHandleTestCategoryFile,
        ".test-standards-link": _fnHandleTestStandardsLink,
        ".test-log-link": _fnHandleTestLogLink,
        ".btn-show-tier-output": _fnHandleTestLogLink,
        ".test-edit-cmd": _fnHandleTestEditCmd,
        ".test-delete-cmd": _fnHandleTestDeleteCmd,
        ".btn-ai-declaration-open": _fnHandleAiDeclarationOpen,
        ".btn-add-ai-declaration-step": _fnHandleAddAiDeclarationStep,
        ".btn-ai-declaration-generate": _fnHandleAiDeclarationGenerate,
        ".btn-ai-declaration-attach": _fnHandleAiDeclarationAttach,
        ".btn-ai-declaration-choose": _fnHandleAiDeclarationChoose,
        ".environment-archive-answer": _fnHandleEnvironmentArchiveChoice,
        ".wf-action-btn": _fnHandleProjectAction,
        ".wf-open-arxiv-config": _fnHandleOpenArxivConfig,
        ".wf-view-ai-declaration": _fnHandleViewAiDeclaration,
        ".wf-edit-ai-declaration": _fnHandleEditAiDeclaration,
        ".wf-view-prompt-record": _fnHandleViewPromptRecord,
        ".wf-review-prompt-record": _fnHandleViewPromptRecord,
        ".wf-toggle-supervision": _fnHandleToggleSupervision,
        ".btn-context-template": _fnHandleContextTemplate,
        ".btn-context-import-open": _fnHandleContextImportOpen,
        ".btn-context-adopt": _fnHandleContextAdopt,
        ".wf-personal-layer-set": _fnHandlePersonalLayerSet,
        ".wf-personal-layer-add": _fnHandlePersonalLayerAdd,
        ".wf-open-prompt-record": _fnHandleOpenPromptRecord,
        ".wf-push-envelope": _fnHandlePushEnvelope,
        ".wf-view-attestation": _fnHandleViewAttestation,
        ".wf-verify-remote": _fnHandleVerifyRemote,
        ".wf-dismiss-dependency": _fnHandleDismissDependency,
        ".wf-rescan-dependencies": _fnHandleRescanDependencies,
        ".wf-toggle-binary-form": _fnHandleToggleBinaryForm,
        ".wf-file-link": _fnHandleProjectFileLink,
        // The Align button sits inside the Steps banner; it must
        // precede the banner's own toggle entry or first-match
        // dispatch collapses the block instead.
        ".wf-align-directories": _fnHandleAlignDirectories,
        ".steps-block-header": _fnHandleStepsBlockToggle,
        // BEFORE the SECTION banner it sits inside: the dispatcher
        // matches with closest(), which walks ancestors, so the group
        // entry below would win and collapse the very section holding
        // the row the arrow names (the Align-button trap).
        ".ordering-arrow": _fnHandleOrderingArrow,
        ".project-block-header": _fnHandleProjectBlockToggle,
        ".requirement-group-header": _fnHandleRequirementGroupToggle,
        // Order is not load-bearing here, unlike the Align button
        // above: the dispatcher matches with closest(), which walks
        // ANCESTORS, and a requirement row's header is a sibling of
        // the detail a file group lives in rather than its parent. It
        // sits beside its neighbours for reading, nothing more.
        ".file-group-header": _fnHandleFileGroupToggle,
        ".requirement-row-header": _fnHandleRequirementRowToggle,
        // The ⓘ link precedes its enclosing section header so the
        // registry's first-match dispatch opens the modal instead of
        // toggling the section.
        ".step-level-info": _fnHandleStepLevelInfo,
        ".step-level-section-header": _fnHandleStepLevelSectionToggle,
        ".step-item .step-level-cell": _fnHandleStepBannerLevelCell,
        ".step-description-header": _fnHandleStepDescriptionToggle,
        ".step-description-text": _fnHandleStepDescriptionEdit,
        ".btn-ai-declaration-commit": _fnHandleAiDeclarationCommit,
        ".btn-ai-declaration-untrack": _fnHandleAiDeclarationUntrack,
        ".wf-declare-no-input": _fnHandleBulkDeclareNoInput,
        ".envelope-open-repos": _fnHandleOpenReposPanel,
    };

    /* --- Delegated Event Dispatch --- */

    function fnHandleDelegatedClick(event) {
        var elTarget = event.target;

        /* The ordering's structural refusal: every ACTIONABLE
           control inside a blocked row's detail is inert, whichever
           renderer drew it -- the per-button disabled path missed
           the inline remote controls (wf-push-envelope,
           wf-verify-remote), and buttons alone missed the file
           BADGES, actionable spans whose picklist offers the very
           push the row says to postpone, plus the Repos-panel link
           beside them (external review, 2026-09-16). Inspection
           stays live: wf-view-attestation only shows a stored
           record, wf-file-link only views a file, and the
           expand/collapse headers sit outside the detail. The
           refusal points the eye at the reason line the row already
           renders. */
        var elBlockedButton = elTarget.closest(
            ".requirement-row-blocked .requirement-row-detail button, " +
            ".requirement-row-blocked .requirement-row-detail " +
            ".remote-badge, " +
            ".requirement-row-blocked .requirement-row-detail " +
            ".envelope-open-repos");
        if (elBlockedButton &&
                !elBlockedButton.classList.contains(
                    "wf-view-attestation")) {
            event.preventDefault();
            event.stopPropagation();
            var elBlockedRow = elBlockedButton.closest(
                ".requirement-row-blocked");
            var elWaitReason = elBlockedRow && elBlockedRow
                .querySelector(".requirement-row-wait-reason");
            if (elWaitReason) {
                elWaitReason.classList.remove("wait-reason-attention");
                void elWaitReason.offsetWidth;
                elWaitReason.classList.add("wait-reason-attention");
            }
            return;
        }

        for (var sSelector in _DICT_CLICK_HANDLERS) {
            var elMatch = elTarget.closest(sSelector);
            if (elMatch) {
                _DICT_CLICK_HANDLERS[sSelector](event, elMatch);
                return;
            }
        }

        var elDetailItem = elTarget.closest(".detail-item");
        if (elTarget.closest(".detail-text") && elDetailItem &&
            (elDetailItem.classList.contains("output") ||
                elDetailItem.classList.contains("tracked-file"))) {
            VaibifySyncManager.fnViewDetailRow(elDetailItem);
            return;
        }

        var elStepItem = elTarget.closest(".step-item");
        if (elStepItem &&
            !elTarget.classList.contains("step-checkbox")) {
            VaibifyApp.fnToggleStepExpand(
                parseInt(elStepItem.dataset.index));
        }
    }

    function fnHandleDelegatedChange(event) {
        var elTarget = event.target;
        if (elTarget.classList.contains("step-checkbox")) {
            var elStep = elTarget.closest(".step-item");
            VaibifyApp.fnToggleStepEnabled(
                parseInt(elStep.dataset.index), elTarget.checked
            );
        }
        if (elTarget.classList.contains("plot-only-checkbox")) {
            VaibifyApp.fnTogglePlotOnly(
                parseInt(elTarget.dataset.step), elTarget.checked
            );
        }
        if (elTarget.classList.contains("no-input-data-checkbox")) {
            VaibifyApp.fnToggleNoInputData(
                parseInt(elTarget.dataset.step), elTarget.checked
            );
        }
    }

    function fnHandleDelegatedContextMenu(event) {
        var elStep = event.target.closest(".step-item");
        if (elStep) {
            event.preventDefault();
            VaibifyApp.fnShowContextMenu(
                event.pageX, event.pageY,
                parseInt(elStep.dataset.index)
            );
        }
    }

    /* The private type a step drag carries. Dropping plain text (a
       selected "3" from anywhere on the page) must not reorder steps,
       so the drop reads this type and nothing else. */
    var S_STEP_DRAG_TYPE = "vaibify/step";

    /* A drag event's target can be a Text node, which has no closest()
       in Firefox and WebKit; start from its element. */
    function _felClosestToTarget(event, sSelector) {
        var nodeTarget = event.target;
        if (nodeTarget && nodeTarget.nodeType !== 1) {
            nodeTarget = nodeTarget.parentElement;
        }
        return nodeTarget ? nodeTarget.closest(sSelector) : null;
    }

    /* The index a step drag carried, or -1 when it is not an index of
       a step that exists. */
    function _fiDraggedStepIndex(event) {
        var sCarried = event.dataTransfer.getData(S_STEP_DRAG_TYPE);
        if (!/^\d+$/.test(sCarried)) return -1;
        var dictWorkflow = VaibifyApp.fdictGetWorkflow() || {};
        var iCount = (dictWorkflow.listSteps || []).length;
        var iIndex = parseInt(sCarried, 10);
        return iIndex < iCount ? iIndex : -1;
    }

    function fnHandleDelegatedDragStart(event) {
        if (_felClosestToTarget(event, ".remote-badge")) {
            event.preventDefault();
            event.stopPropagation();
            return;
        }
        /* Drags starting inside the expanded detail area are text
           selections or badge images, never step-reorder intents —
           detail tiles themselves are no longer draggable. */
        if (_felClosestToTarget(event, ".step-detail")) return;
        var elStep = _felClosestToTarget(event, ".step-item");
        if (elStep) {
            event.dataTransfer.setData(
                S_STEP_DRAG_TYPE, String(parseInt(elStep.dataset.index)));
            elStep.classList.add("dragging");
        }
    }

    function fnHandleDelegatedDragEnd(event) {
        var elStep = _felClosestToTarget(event, ".step-item");
        if (elStep) elStep.classList.remove("dragging");
    }

    function fnHandleDelegatedDragEnter(event) {
        /* A step becomes a drop target only if dragenter is cancelled
           too; cancelling dragover alone satisfies Chromium and
           WebKit but not the specification, so reordering did nothing
           at all in a browser that holds to it. Same fix, same
           reason, as the Files panel's drop zone. */
        if (_felClosestToTarget(event, ".step-item")) {
            event.preventDefault();
        }
    }

    function fnHandleDelegatedDragOver(event) {
        var elStep = _felClosestToTarget(event, ".step-item");
        if (elStep) {
            event.preventDefault();
            elStep.classList.add("drop-target");
        }
    }

    function fnHandleDelegatedDragLeave(event) {
        var elStep = _felClosestToTarget(event, ".step-item");
        if (elStep) elStep.classList.remove("drop-target");
    }

    function fnHandleDelegatedDrop(event) {
        var elStep = _felClosestToTarget(event, ".step-item");
        if (elStep) elStep.classList.remove("drop-target");

        if (elStep) {
            event.preventDefault();
            var iFrom = _fiDraggedStepIndex(event);
            var iTo = parseInt(elStep.dataset.index);
            if (iFrom >= 0 && iFrom !== iTo) {
                VaibifyApp.fnReorderStep(iFrom, iTo);
            }
        }
    }

    /* --- Step Delegated Event Setup --- */

    function fnSetupDelegatedEvents(elList) {
        // Click delegation attaches to the whole Steps panel, not just
        // #listSteps, because the Steps-block header and the
        // Project block are siblings of #listSteps — their header
        // clicks bubble to #panelSteps, never through #listSteps. The
        // step-specific change/drag/contextmenu handlers stay on
        // #listSteps (they only ever act on step elements).
        var elClickRoot = elList.closest("#panelSteps") || elList;
        elClickRoot.addEventListener("click",
            fnHandleDelegatedClick);
        elList.addEventListener("change",
            fnHandleDelegatedChange);
        elList.addEventListener("contextmenu",
            fnHandleDelegatedContextMenu);
        elList.addEventListener("dragstart",
            fnHandleDelegatedDragStart);
        elList.addEventListener("dragend",
            fnHandleDelegatedDragEnd);
        elList.addEventListener("dragenter",
            fnHandleDelegatedDragEnter);
        elList.addEventListener("dragover",
            fnHandleDelegatedDragOver);
        elList.addEventListener("dragleave",
            fnHandleDelegatedDragLeave);
        elList.addEventListener("drop",
            fnHandleDelegatedDrop);
    }

    /* --- Toolbar Events --- */

    function fnBindToolbarEvents() {
        _fnBindToolbarMenus();
        _fnBindMenuItemActions();
        VaibifyAiModelConfig.fnBindEditor();
        VaibifyPromptRecordViewer.fnBindViewer();
        VaibifySyncManager.fnBindPushModalEvents();
        var elLogo = document.querySelector(".toolbar-logo");
        if (elLogo) {
            elLogo.style.cursor = "pointer";
            elLogo.addEventListener("click", function () {
                VaibifyApp.fnLeaveToEnvironments();
            });
        }
    }

    function _fnBindToolbarMenus() {
        _fnBindMenuItemCloseOnClick();
        document.querySelectorAll(".toolbar-menu-trigger")
            .forEach(function (el) {
                el.addEventListener("click", function (event) {
                    event.stopPropagation();
                    var elDropdown = el.parentElement.querySelector(
                        ".toolbar-menu-dropdown"
                    );
                    fnCloseAllToolbarMenus();
                    elDropdown.classList.toggle("active");
                });
            });
        document.addEventListener("click", fnCloseAllToolbarMenus);
    }

    function fnCloseAllToolbarMenus() {
        document.querySelectorAll(".toolbar-menu-dropdown")
            .forEach(function (el) {
                el.classList.remove("active");
            });
    }

    function _fnBindMenuItemCloseOnClick() {
        document.querySelectorAll(".toolbar-menu-item")
            .forEach(function (el) {
                el.addEventListener("click",
                    fnCloseAllToolbarMenus);
            });
    }

    function _fnBindMenuItemActions() {
        var dictActions = {
            btnRunSelected: function () {
                VaibifyPipelineRunner.fnRunSelected();
            },
            btnRunAll: function () {
                VaibifyPipelineRunner.fnRunAll();
            },
            btnCleanOutputs: function () {
                VaibifyPipelineRunner.fnCleanOutputs();
            },
            btnForceRunAll: function () {
                VaibifyPipelineRunner.fnForceRunAll();
            },
            btnKillPipeline: function () {
                VaibifyPipelineRunner.fnKillPipeline();
            },
            btnVerify: function () {
                VaibifyPipelineRunner.fnVerify();
            },
            btnRunAllTests: function () {
                VaibifyPipelineRunner.fiRunAllTests();
            },
            btnVerifyDependencies: function () {
                VaibifyPipelineRunner.fnVerifyDependencies();
            },
            btnVerifyManifest: function () {
                /* The manifest verdict has ONE author -- the
                   "verify-manifest" project action, whose
                   fdictAfterResponse phrases both outcomes. This is a
                   second entry point to it, never a second copy of
                   it, for the same reason the L3 warning has one
                   opener: a comparison worded twice is worded
                   differently within a release. */
                VaibifyApp.fnRunProjectAction("verify-manifest");
            },
            btnVerifyLevel3: function () {
                /* Same shape as btnVerifyManifest above: a second
                   entry point to the ONE project action, never a
                   second copy of it. The action carries fnConfirm =
                   fnConfirmLevel3Verification, which fetches
                   readiness before any modal opens and answers an
                   unready project with the checklist that names its
                   gaps -- so this entry never has to decide whether it
                   should be enabled, and can never be a grey control
                   that explains nothing.

                   It stays bAgentSafe: False in the catalog. This is
                   the only L3 promotion path, so an agent that could
                   invoke it could manufacture a scientific claim; the
                   agent's useful role is the adjacent read-only
                   check-l3-readiness. */
                VaibifyApp.fnRunProjectAction("verify-l3");
            },
            btnStandardizeAllPlots: function () {
                VaibifyPlotStandards
                    .fnStandardizeAllWorkflowPlots();
            },
            btnOverleafPush: function () {
                VaibifySyncManager.fnOpenPushModal("overleaf");
            },
            btnGithubPush: function () {
                VaibifySyncManager.fnOpenPushModal("github");
            },
            btnZenodoArchive: function () {
                VaibifySyncManager.fnOpenPushModal("zenodo");
            },
            btnConfigureArxiv: function () {
                VaibifyArxivConfig.fnOpen();
            },
            btnArxivConfigCancel: function () {
                VaibifyArxivConfig.fnClose();
            },
            btnArxivConfigSave: function () {
                VaibifyArxivConfig.fnSave();
            },
            btnArxivConfigRemove: function () {
                VaibifyArxivConfig.fnRemove();
            },
            btnArxivPathMapAdd: function () {
                VaibifyArxivConfig.fnAddPathMapRow();
            },
            btnAiModelConfigClose: function () {
                VaibifyAiModelConfig.fnClose();
            },
            btnAiModelConfigAdd: function () {
                VaibifyAiModelConfig.fnAddCard();
            },
            btnAiModelViewClose: function () {
                VaibifyAiModelConfig.fnClose();
            },
            btnAiModelViewEdit: function () {
                VaibifyAiModelConfig.fnOpenEdit();
            },
            btnPromptRecordViewerClose: function () {
                VaibifyPromptRecordViewer.fnClose();
            },
            btnContextImportCancel: function () {
                VaibifyProjectContext.fnCloseImportPicker();
            },
            btnPromptRecordClose: function () {
                VaibifyPromptRecordConfig.fnClose();
            },
            btnGitIdentityCancel: function () {
                VaibifySyncManager.fnCloseGitIdentityModal();
            },
            btnGitIdentitySave: function () {
                VaibifySyncManager.fnSaveGitIdentity();
            },
            btnVerifyReproducibility: function () {
                _fnOpenVerifyReproducibilityModal();
            },
            btnVerifyReproducibilityClose: function () {
                _fnCloseVerifyReproducibilityModal();
            },
            btnVerifyReproducibilityManifest: function () {
                /* The third entry point to the ONE verify-manifest
                   action. It used to call the sync manager's own copy
                   of the verdict, which drifted into a red "Manifest
                   mismatch" while the action's wording moved on. */
                VaibifyApp.fnRunProjectAction("verify-manifest");
            },
            btnShowDag: function () {
                VaibifyApp.fnShowDag();
            },
            btnVsCode: function () {
                VaibifyApp.fnOpenVsCode();
            },
            btnMonitor: function () {},
            btnZenodoStatus: function () {
                if (typeof VaibifyZenodoDepositCard ===
                    "undefined") return;
                VaibifyZenodoDepositCard.fnOpen(
                    VaibifyApp.fsGetContainerId());
            },
            btnZenodoStatusClose: function () {
                if (typeof VaibifyZenodoDepositCard ===
                    "undefined") return;
                VaibifyZenodoDepositCard.fnClose();
            },
            btnResetLayout: function () {
                VaibifyApp.fnResetLayout();
            },
            btnViewNetworkStatus: function () {
                VaibifyContainerManager.fnShowNetworkStatusOnDemand();
            },
            btnViewRemoteBindings: function () {
                VaibifyRemoteBindings.fnShowNoticesOnDemand();
            },
            btnAdminContainers: function () {
                VaibifyModals.fnShowConfirmModal(
                    "Leave Dashboard",
                    "This will leave the project and end any " +
                    "running sessions. Continue?",
                    VaibifyApp.fnLeaveToEnvironments);
            },
            btnAdminWorkflows: function () {
                VaibifyModals.fnShowConfirmModal(
                    "Switch Project",
                    "This will leave the current dashboard " +
                    "and end any running sessions. Continue?",
                    VaibifyApp.fnLeaveToProjectHub);
            },
            btnAdminNewWindow: function () {
                VaibifyUtilities.fnSpawnNewSession();
            },
            btnAdminEnvironmentInfo: function () {
                VaibifyEnvironmentInfo.fnShow();
            },
            btnAdminQuit: VaibifyHubQuit.fnQuitVaibify,
        };
        for (var sId in dictActions) {
            var el = document.getElementById(sId);
            if (el) {
                el.addEventListener("click", dictActions[sId]);
            }
        }
    }

    /* --- Verify Reproducibility Modal --- */

    var _elVerifyModalPriorFocus = null;
    var _fnVerifyModalKeyHandler = null;

    function _fnOpenVerifyReproducibilityModal() {
        var elModal = document.getElementById(
            "modalVerifyReproducibility");
        if (!elModal) return;
        var sContainerId = VaibifyApp.fsGetContainerId();
        if (!sContainerId) return;
        _elVerifyModalPriorFocus = document.activeElement;
        elModal.style.display = "flex";
        var elBanner = document.getElementById(
            "verifyReproducibilityBanner");
        var elPanel = document.getElementById(
            "verifyReproducibilityPanel");
        VaibifySyncManager.fnRenderRemoteConsistencyBanner(
            sContainerId, elBanner);
        VaibifySyncManager.fnRenderRemoteSyncPanel(
            sContainerId, elPanel);
        _fnAttachVerifyModalKeyHandler(elModal);
        _fnFocusFirstInteractive(elModal);
    }

    function _fnAttachVerifyModalKeyHandler(elModal) {
        _fnVerifyModalKeyHandler = function (event) {
            if (event.key === "Escape") {
                event.stopPropagation();
                _fnCloseVerifyReproducibilityModal();
                return;
            }
            if (event.key === "Tab") {
                _fnTrapFocusInsideModal(event, elModal);
            }
        };
        document.addEventListener(
            "keydown", _fnVerifyModalKeyHandler);
    }

    function _flistFocusableInside(elModal) {
        var sSelector =
            'button:not([disabled]), [href], input:not([disabled]), ' +
            'select:not([disabled]), textarea:not([disabled]), ' +
            '[tabindex]:not([tabindex="-1"])';
        return Array.prototype.slice.call(
            elModal.querySelectorAll(sSelector));
    }

    function _fnFocusFirstInteractive(elModal) {
        var listFocusable = _flistFocusableInside(elModal);
        if (listFocusable.length > 0) listFocusable[0].focus();
    }

    function _fnTrapFocusInsideModal(event, elModal) {
        var listFocusable = _flistFocusableInside(elModal);
        if (listFocusable.length === 0) return;
        var elFirst = listFocusable[0];
        var elLast = listFocusable[listFocusable.length - 1];
        if (event.shiftKey && document.activeElement === elFirst) {
            event.preventDefault();
            elLast.focus();
        } else if (!event.shiftKey &&
                   document.activeElement === elLast) {
            event.preventDefault();
            elFirst.focus();
        }
    }

    function _fnCloseVerifyReproducibilityModal() {
        var elModal = document.getElementById(
            "modalVerifyReproducibility");
        if (!elModal) return;
        elModal.style.display = "none";
        if (_fnVerifyModalKeyHandler) {
            document.removeEventListener(
                "keydown", _fnVerifyModalKeyHandler);
            _fnVerifyModalKeyHandler = null;
        }
        if (typeof VaibifySyncManager !== "undefined" &&
            VaibifySyncManager.fnInvalidateVerifyCache) {
            VaibifySyncManager.fnInvalidateVerifyCache();
        }
        if (_elVerifyModalPriorFocus &&
            typeof _elVerifyModalPriorFocus.focus === "function") {
            _elVerifyModalPriorFocus.focus();
        }
        _elVerifyModalPriorFocus = null;
    }

    /* --- Workflow Picker Events --- */

    function fnBindWorkflowPickerEvents() {
        document.getElementById("btnWorkflowBack").addEventListener(
            "click", async function () {
                if (!await VaibifyApp.fbReleaseHeldClaimForLeaving()) return;
                VaibifyApp.fnShowContainerLanding();
                VaibifyContainerManager.fnLoadContainers();
            }
        );
        document.getElementById("btnNoWorkflow").addEventListener(
            "click", function () {
                var sId = VaibifyContainerManager
                    .fsGetSelectedContainerId();
                if (!sId) {
                    VaibifyApp.fnShowToast(
                        VaibifyWorkflowManager.S_NO_ENVIRONMENT_OPEN,
                        "warning");
                    return;
                }
                VaibifyApp.fnEnterNoWorkflow(sId);
            }
        );
        document.getElementById("btnProjectHubHelp").addEventListener(
            "click", VaibifyWorkflowManager.fnShowProjectHubHelp
        );
        document.getElementById("btnNewWorkflow").addEventListener(
            "click", function () {
                VaibifyContainerManager.fnCreateNewWorkflow();
            }
        );
        document.getElementById("btnRefreshWorkflows")
            .addEventListener("click", function () {
                var sId = VaibifyContainerManager
                    .fsGetSelectedContainerId();
                if (!sId) {
                    VaibifyApp.fnShowToast(
                        VaibifyWorkflowManager.S_NO_ENVIRONMENT_OPEN,
                        "warning");
                    return;
                }
                VaibifyContainerManager.fnConnectToContainer(sId);
            }
        );
        var elWorkflowNewWindow = document.getElementById(
            "btnNewVaibifyWindowWorkflows");
        if (elWorkflowNewWindow) {
            elWorkflowNewWindow.addEventListener(
                "click", VaibifyUtilities.fnSpawnNewSession);
        }
        ["btnQuitVaibifyEnvironments", "btnQuitVaibifyProjects"].forEach(
            function (sId) {
                var elQuit = document.getElementById(sId);
                if (elQuit) {
                    elQuit.addEventListener(
                        "click", VaibifyHubQuit.fnQuitVaibify);
                }
            });
        document.getElementById("activeWorkflowName")
            .addEventListener("click", function (event) {
                event.stopPropagation();
                VaibifyWorkflowManager.fnToggleWorkflowDropdown();
            }
        );
        document.addEventListener("click", function () {
            VaibifyWorkflowManager.fnHideWorkflowDropdown();
        });
    }

    /* --- Context Menu Events --- */

    function fnBindContextMenuEvents() {
        document.getElementById("contextMenu")
            .querySelectorAll(".context-menu-item")
            .forEach(function (el) {
                el.addEventListener("click", function (event) {
                    event.stopPropagation();
                    VaibifyApp.fnHandleContextAction(
                        el.dataset.action,
                        VaibifyApp.fiGetContextStepIndex());
                    VaibifyApp.fnHideContextMenu();
                });
            });
        document.addEventListener("click", function () {
            VaibifySyncManager.fnDismissAllPicklists();
        });
    }

    /* --- Left Panel Tabs --- */

    function fnBindLeftPanelTabs() {
        document.querySelectorAll(".left-tab").forEach(
            function (el) {
                el.addEventListener("click", function () {
                    document.querySelectorAll(".left-tab").forEach(
                        function (t) {
                            t.classList.remove("active");
                        });
                    el.classList.add("active");
                    var sPanel = el.dataset.panel;
                    var bWorkflowMode = VaibifyApp
                        .fbIsWorkflowMode();
                    if (bWorkflowMode) {
                        document.getElementById("panelSteps")
                            .classList.toggle("active",
                                sPanel !== "proof");
                        document.getElementById("panelFiles")
                            .classList.toggle("active",
                                sPanel === "files");
                        document.getElementById("panelLogs")
                            .classList.toggle("active",
                                sPanel === "logs");
                    } else {
                        document.getElementById("panelSteps")
                            .classList.toggle("active",
                                sPanel === "steps");
                        document.getElementById("panelFiles")
                            .classList.toggle("active",
                                sPanel === "files");
                        document.getElementById("panelLogs")
                            .classList.toggle("active",
                                sPanel === "logs");
                    }
                    var elPanelRepos = document.getElementById(
                        "panelRepos");
                    if (elPanelRepos) {
                        elPanelRepos.classList.toggle(
                            "active", sPanel === "repos");
                    }
                    var elPanelProof = document.getElementById(
                        "panelProof");
                    if (elPanelProof) {
                        elPanelProof.classList.toggle(
                            "active", sPanel === "proof");
                    }
                    if (sPanel === "files") {
                        VaibifyFiles.fnOpenPanel();
                    } else if (sPanel === "logs") {
                        VaibifyApp.fnLoadLogs();
                    } else if (sPanel === "repos") {
                        VaibifyReposPanel.fnRender();
                    } else if (sPanel === "proof") {
                        VaibifyProofTab.fnRender();
                    }
                });
            });
    }

    /* --- Resize Handles --- */

    function fnBindResizeHandles() {
        var elLeft = document.getElementById("panelLeft");
        var elHandleH = elLeft.querySelector(
            ".resize-handle-horizontal");
        if (elHandleH) {
            _fnMakeDraggable(elHandleH, function (iDeltaX) {
                var iWidth = elLeft.offsetWidth + iDeltaX;
                iWidth = Math.max(180, Math.min(iWidth, 600));
                document.getElementById("mainLayout")
                    .style.gridTemplateColumns =
                    iWidth + "px 1fr";
            });
        }

        var elHandleV = document.getElementById(
            "resizeHandleVertical");
        if (elHandleV) {
            var elViewerDual = document.getElementById(
                "panelViewerDual");
            var elTerminalStrip = document.getElementById(
                "terminalStrip");
            var elRight = document.getElementById("panelRight");
            _fnMakeDraggableVertical(
                elHandleV, function (iDeltaY) {
                    var iHeight = elViewerDual.offsetHeight +
                        iDeltaY;
                    var iMaxHeight = elRight.offsetHeight - 120;
                    iHeight = Math.max(80,
                        Math.min(iHeight, iMaxHeight));
                    var iAvailable = elViewerDual.offsetHeight +
                        elTerminalStrip.offsetHeight;
                    var fGrow = iHeight / (iAvailable - iHeight);
                    elViewerDual.style.flex = fGrow + " 1 0";
                });
        }

        var elHandleViewer = document.getElementById(
            "resizeHandleViewer");
        if (elHandleViewer) {
            var elViewerA = document.getElementById("viewerA");
            var elViewerB = document.getElementById("viewerB");
            var elDual = document.getElementById(
                "panelViewerDual");
            _fnMakeDraggable(
                elHandleViewer, function (iDeltaX) {
                    var iWidth = elViewerA.offsetWidth + iDeltaX;
                    var iMaxWidth = elDual.offsetWidth - 120;
                    iWidth = Math.max(100,
                        Math.min(iWidth, iMaxWidth));
                    var iAvailable = elViewerA.offsetWidth +
                        elViewerB.offsetWidth;
                    var fGrow = iWidth / (iAvailable - iWidth);
                    elViewerA.style.flex = fGrow + " 1 0";
                });
        }
    }

    function _fnMakeDraggable(elHandle, fnOnMove) {
        elHandle.addEventListener("mousedown", function (event) {
            var iStartX = event.clientX;
            event.preventDefault();
            function fnMouseMove(e) {
                var iDelta = e.clientX - iStartX;
                iStartX = e.clientX;
                fnOnMove(iDelta);
            }
            function fnMouseUp() {
                document.removeEventListener(
                    "mousemove", fnMouseMove);
                document.removeEventListener(
                    "mouseup", fnMouseUp);
            }
            document.addEventListener("mousemove", fnMouseMove);
            document.addEventListener("mouseup", fnMouseUp);
        });
    }

    function _fnMakeDraggableVertical(elHandle, fnOnMove) {
        elHandle.addEventListener("mousedown", function (event) {
            var iStartY = event.clientY;
            event.preventDefault();
            function fnMouseMove(e) {
                var iDelta = e.clientY - iStartY;
                iStartY = e.clientY;
                fnOnMove(iDelta);
            }
            function fnMouseUp() {
                document.removeEventListener(
                    "mousemove", fnMouseMove);
                document.removeEventListener(
                    "mouseup", fnMouseUp);
                VaibifyTerminal.fnFitActiveTerminal();
            }
            document.addEventListener("mousemove", fnMouseMove);
            document.addEventListener("mouseup", fnMouseUp);
        });
    }

    /* --- Global Settings Toggle --- */

    function fnBindGlobalSettingsToggle() {
        document.getElementById("btnGlobalSettings").addEventListener(
            "click", function () {
                var el = document.getElementById(
                    "globalSettingsPanel");
                var bExpanded = el.classList.toggle("expanded");
                if (bExpanded) {
                    VaibifyApp.fnRenderGlobalSettings();
                }
            }
        );
    }

    function fnBindHostSettingsToggle() {
        /* Toolbar gear, bound once at startup and never re-bound per
           mode: the host timeouts are the same question with a project
           open and without one, and a binding that depended on the
           dashboard mode is how this control came to be unreachable in
           the mode that needed it. */
        var elButton = document.getElementById("btnHostSettings");
        var elPanel = document.getElementById("hostSettingsPanel");
        if (!elButton || !elPanel) return;
        elButton.addEventListener("click", function (event) {
            event.stopPropagation();
            var bExpanded = elPanel.classList.toggle("expanded");
            if (bExpanded) VaibifyApp.fnRenderHostSettings();
        });
        elPanel.addEventListener("click", function (event) {
            event.stopPropagation();
        });
        document.addEventListener("click", function () {
            elPanel.classList.remove("expanded");
        });
    }

    /* --- Refresh Remote Status --- */

    function fnBindRefreshRemoteStatus() {
        document.getElementById("btnRefreshWorkflow")
            .addEventListener("click", _fnRefreshRemoteStatus);
    }

    async function _fnRefreshRemoteStatus() {
        var sContainerId = VaibifyApp.fsGetContainerId();
        if (!sContainerId) return;
        try {
            await VaibifyApi.fdictPost(
                "/api/git/" + encodeURIComponent(sContainerId) +
                "/refresh-remotes", {bForce: true});
            if (typeof VaibifyGitBadges !== "undefined") {
                await VaibifyGitBadges.fnRefresh(sContainerId);
            }
            VaibifyApp.fnRenderStepList();
            VaibifyApp.fnShowToast(
                "Remote status refreshed", "success");
        } catch (error) {
            VaibifyApp.fnShowToast(
                VaibifyUtilities.fsSanitizeErrorForUser(
                    error.message), "error");
        }
    }

    /* --- Error Modal --- */

    function fnBindErrorModal() {
        document.getElementById("btnModalErrorClose")
            .addEventListener("click", function () {
                document.getElementById("modalError")
                    .style.display = "none";
            }
        );
    }

    return {
        fnSetupDelegatedEvents: fnSetupDelegatedEvents,
        fnBindToolbarEvents: fnBindToolbarEvents,
        fnBindWorkflowPickerEvents: fnBindWorkflowPickerEvents,
        fnBindContextMenuEvents: fnBindContextMenuEvents,
        fnBindLeftPanelTabs: fnBindLeftPanelTabs,
        fnBindResizeHandles: fnBindResizeHandles,
        fnBindGlobalSettingsToggle: fnBindGlobalSettingsToggle,
        fnBindHostSettingsToggle: fnBindHostSettingsToggle,
        fnBindRefreshRemoteStatus: fnBindRefreshRemoteStatus,
        fnBindErrorModal: fnBindErrorModal,
    };
})();
