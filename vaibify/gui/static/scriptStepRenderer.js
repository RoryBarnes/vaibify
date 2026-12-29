/* Vaibify — Step rendering functions */

var VaibifyStepRenderer = (function () {
    "use strict";

    var fnEscapeHtml = VaibifyUtilities.fnEscapeHtml;
    var fsBuildLevelCell = VaibifyUtilities.fsBuildLevelCell;
    var fbStepIsInteractive = VaibifyUtilities.fbStepIsInteractive;

    var _DICT_CATEGORY_TO_REMOTE_KEYS = {
        saPlotFiles: ["sGithub", "sOverleaf", "sZenodo", "sArxiv"],
        saOutputDataFiles: ["sGithub", "sZenodo"],
        saInputDataFiles: ["sGithub", "sZenodo"],
        saStepScripts: ["sGithub", "sZenodo"],
        saTestStandards: ["sGithub", "sZenodo"],
    };

    var _DICT_STALE_ROW_LABELS = {
        "test|dataScript": "Tests older than data scripts",
        "test|dataFile": "Tests older than output data",
        "test|inputFile": "Input data modified since last run",
        "user|dataScript": "User verification older than data scripts",
        "user|dataFile": "User verification older than output data",
        "user|plotScript": "User verification older than plot scripts",
        "user|plotFile": "User verification older than plot files",
        "user|inputFile": "User verification older than input data",
    };

    /* --- Level strip (Scope F) ---
       Four right-aligned columns on every step card and on the
       workflow header row (iIndex -1): the regression-warning
       column, then L1|L2|L3. Cells carry no level text — the column
       header row labels the columns once. Cell state and tooltip
       come from the application's level-state projection
       (``fsLevelCellState`` / ``fsLevelCellTooltip``). Cell visuals
       fill in as reality does: hollow grey circle = not started
       (nothing on disk), grey filled circle = unassessed (outputs
       exist, assessment not begun), red circle = none, orange
       circle = partial, favicon = attained, question mark =
       unknown (assessed once, answer stale), muted dash = not
       applicable (no requirement at this level for this step). The
       cell markup itself comes from the shared
       ``VaibifyUtilities.fsBuildLevelCell`` builder. */

    function _fsBuildRegressionCell(dictContext, iIndex) {
        var dictWarning = dictContext.fdictRegressionWarning
            ? dictContext.fdictRegressionWarning(iIndex) : null;
        if (!dictWarning) {
            return '<span class="step-regression-cell"></span>';
        }
        var sDiagnoseClass = dictWarning.bFreshnessUnchecked
            ? " freshness-unchecked-diagnose" : "";
        return '<span class="step-regression-cell ' +
            'regression-warning-' + dictWarning.sWarningSeverity +
            sDiagnoseClass + '" title="' +
            fnEscapeHtml(dictWarning.sWarningHint || "") +
            '">⚠</span>';
    }

    function _fsRenderLevelColumnHeaderRow() {
        // Labels the per-step status columns once at the top of the
        // Steps block. Every level has per-step requirements (L2:
        // published copies of this step's outputs; L3: manifest,
        // script pinning, determinism, binaries), so all three are
        // headed here; the project-scope requirements that attach to
        // no step live in the Project block.
        return '<div class="level-column-header-row">' +
            '<span class="run-column-header ' +
            'level-column-header-cell" ' +
            'title="Run controls — the checkbox includes a step in ' +
            'the next run; the light beside it shows live run ' +
            'activity and failures. Hover a light for detail.">' +
            'Run</span>' +
            '<span class="step-level-strip">' +
            '<span class="step-regression-cell ' +
            'level-column-header-cell" ' +
            'title="Warnings — a step that slipped back from a ' +
            'level it had reached, whose results are out of date, ' +
            'or whose passing tests a leftover test file will put ' +
            'out of date">&#9888;</span>' +
            '<span class="step-level-cell level-column-header-cell"' +
            ' title="Level 1 Self-Consistent — tests pass, files ' +
            'match, and you have signed off. A dash means the step ' +
            'has no requirements at this level.">L1</span>' +
            '<span class="step-level-cell level-column-header-cell"' +
            ' title="Level 2 Published — this step\'s outputs match ' +
            'the published copies (GitHub, Zenodo, and any bound ' +
            'manuscript figures). A dash means the step has no ' +
            'requirements at this level.">L2</span>' +
            '<span class="step-level-cell level-column-header-cell"' +
            ' title="Level 3 Reproducible — this step\'s scripts and ' +
            'outputs are pinned in the manifest, its randomness is ' +
            'declared, and any binaries it invokes are declared and ' +
            'captured. A dash means the step has no requirements at ' +
            'this level.">L3</span>' +
            '</span></div>';
    }

    var _DICT_STEP_STATUS_TITLES = {
        "": "not run in this session",
        "pass": "last run succeeded — details in the expanded "
            + "step's Last run line",
        "fail": "last run failed",
        "stopped": "stopped by you before it finished",
        "queued": "queued in the current run",
        "running": "running now",
        "overBudget": "running longer than its wall-clock budget — "
            + "may be hung; check the container",
        "skipped": "skipped in the last run",
    };

    var _T_STEP_COMMAND_KEYS = ["saDataCommands", "saTestCommands",
        "saPlotCommands", "saSetupCommands", "saCommands"];

    function fbStepRunsNoCommands(dictStep) {
        // A declaration step's command block is empty BY
        // CONSTRUCTION (fdictBuildAiDeclarationStep) — its whole
        // content is a markdown file and an attestation. The test is
        // on the commands rather than on sStepKind so that a
        // declaration step which somehow acquires one gets its light
        // back and reports honestly.
        if (!dictStep || dictStep.sStepKind !== "ai-declaration") {
            return false;
        }
        return _T_STEP_COMMAND_KEYS.every(function (sKey) {
            return (dictStep[sKey] || []).length === 0;
        });
    }

    function _fsBuildNoExecutionCell() {
        // NOT a suppressed light: the column is declared
        // not-applicable, in the same muted-dash vocabulary the level
        // strip already uses for "there is nothing here to attain".
        // A step with no commands has no execution to report, so
        // every state this light could show would be about the
        // researcher's answer to the interactive prompt rather than
        // about work — which is how a declaration step a researcher
        // had never run came to wear "last run failed" (2026-08-25).
        // Whether the declaration is signed lives in the L2 cell.
        return '<span class="step-status-cell" title="' +
            fnEscapeHtml("Run status: this step runs no commands — " +
                "it records your AI declaration. Sign-off shows in " +
                "the L2 cell.") +
            '"><span class="level-cell-dash">&ndash;</span></span>';
    }

    function _fsBuildStepStatusCell(sRunStatus, bDownstreamOfDegraded) {
        // Vocabulary: hollow grey = never run this session, filled
        // grey = queued, blinking orange = running, red = failed,
        // blinking red = over budget, quiet pale-blue dot = last
        // run succeeded. The vaibify check stays reserved for
        // attained level cells (2026-07-17 ruling); the dot is
        // execution-only. It must be VISIBLE — an empty pass cell
        // beside hollow never-run circles read as a rendering bug
        // when a restart restored the last run's results
        // (live report 2026-07-18).
        //
        // The taint glyph (ruling R6) sits INSIDE this cell, beside
        // the light: the light honestly reports the step's own
        // command, and the glyph says the step ran downstream of a
        // step whose remote data went undocumented. It is run truth
        // (like the light), not a step-definition warning, so it
        // does not join the consolidated ⚠ column in the level
        // strip.
        var sTitle = "Run status: " +
            (_DICT_STEP_STATUS_TITLES[sRunStatus] || sRunStatus);
        var sTaintHtml = "";
        if (bDownstreamOfDegraded) {
            sTaintHtml = '<span class="step-taint-glyph" title="' +
                'ran downstream of a step whose remote data is ' +
                'undocumented">&#9888;</span>';
        }
        return '<span class="step-status-cell" title="' +
            fnEscapeHtml(sTitle) + '">' +
            '<span class="step-status ' + sRunStatus +
            '"></span>' + sTaintHtml + '</span>';
    }

    function _fsBuildStepLevelStrip(dictContext, iIndex) {
        // Both scopes show the full ⚠ + L1 + L2 + L3 strip. Step
        // scope (iIndex >= 0) renders the step's own requirement
        // cells (a dash when a level has none); the workflow scope
        // (iIndex < 0, the Project banner) renders the project-wide
        // requirements that attach to no single step.
        if (!dictContext.fsLevelCellState) return "";
        var iMaxLevel = 3;
        var sHtml = '<span class="step-level-strip">' +
            _fsBuildRegressionCell(dictContext, iIndex);
        for (var iLevel = 1; iLevel <= iMaxLevel; iLevel++) {
            // Step-scope cells carry data-level so a click can open
            // the detail onto that rung's section (the banner as a
            // table of contents); the Project banner has no
            // per-step sections to open.
            sHtml += fsBuildLevelCell(
                dictContext.fsLevelCellState(iIndex, iLevel),
                dictContext.fsLevelCellTooltip(iIndex, iLevel),
                "",
                iIndex >= 0 ? ' data-level="' + iLevel + '"' : "");
        }
        return sHtml + '</span>';
    }

    function fsBuildLevelStrip(dictContext, iIndex) {
        // Public wrapper so the Project block module can render
        // the -1 scope banner strip with the shared level-cell cells.
        return _fsBuildStepLevelStrip(dictContext, iIndex);
    }

    function fsRenderStepColumnHeader() {
        // The Run | ⚠ | L1 header row shown once atop the Steps block.
        return _fsRenderLevelColumnHeaderRow();
    }

    function fsRenderEmptyStepListNotice() {
        /* A zero-step workflow used to render as the bare glyph
           header, which read as a broken page. The notice says the
           state and IS an affordance: clicking it opens the same New
           Step modal as the header's "+" button (the delegated
           .step-empty-state click handler). */
        return (
            '<div class="step-empty-state">' +
            'No steps yet — click here to add the first one, ' +
            'or ask your agent to build the pipeline.</div>'
        );
    }

    function _fdictGroupStaleArtifacts(listArtifacts) {
        var dictGrouped = {};
        for (var i = 0; i < listArtifacts.length; i++) {
            var dictItem = listArtifacts[i];
            var sKey = dictItem.sValidator + "|" + dictItem.sCategory;
            if (!dictGrouped[sKey]) dictGrouped[sKey] = [];
            dictGrouped[sKey].push(dictItem.sPath);
        }
        return dictGrouped;
    }

    function fsRenderStaleArtifactRows(dictContext, iIndex) {
        var listArtifacts =
            (dictContext.dictStaleArtifacts || {})[iIndex] || [];
        if (listArtifacts.length === 0) return "";
        var dictGrouped = _fdictGroupStaleArtifacts(listArtifacts);
        var sHtml = "";
        Object.keys(_DICT_STALE_ROW_LABELS).forEach(function (sKey) {
            var listPaths = dictGrouped[sKey];
            if (!listPaths || listPaths.length === 0) return;
            var listNames = listPaths.map(function (sPath) {
                return sPath.split("/").pop();
            });
            sHtml += '<div class="output-modified-warning">' +
                '\u26A0 ' + _DICT_STALE_ROW_LABELS[sKey] + ': ' +
                fnEscapeHtml(listNames.join(", ")) + '</div>';
        });
        return sHtml;
    }

    /* --- Hierarchical level sections (Step Viewer, 2026-07-18) ---
       The expanded detail is three expandable sections — Level 1
       (the workbench: the step's own artifacts ARE its
       self-consistency surface), Level 2 and Level 3 (requirement
       rows). Every row renders the cell's ``listRequirements``
       breakdown shipped by the levelGates projection — the SAME
       list its counts derive from, never a second computation.
       Project-scoped remedies name their Project-block section
       rather than duplicating the action here; the github/zenodo
       rows reuse the shared .wf-verify-remote handler. */

    var _DICT_STEP_LEVEL_NAMES = {
        1: "Level 1 — Self-Consistent",
        2: "Level 2 — Published",
        3: "Level 3 — Reproducible",
    };

    var _DICT_REQUIREMENT_LABELS = {
        "sUnitTest": "Unit tests pass",
        /* A category is answered by tests that pass or by a stated
           reason, so its row does not say "pass" alone: a row met by
           a reason would then claim a test that does not exist. */
        "sIntegrity": "Integrity tests pass, or a reason is stated",
        "sQualitative": "Qualitative tests pass, or a reason is stated",
        "sQuantitative": "Quantitative tests pass, or a reason is stated",
        "user-attestation": "Your sign-off recorded",
        "timing-clean": "Nothing changed since verification",
        "input-data-declared": "Input data declared",
        "dependencies-reconciled": "No undeclared dependencies",
        "upstream-at-level-one": "Steps it uses hold Level 1",
        // "Outputs" until 2026-08-25, when the projection behind
        // these rows widened from the step's output arrays to every
        // path it declares — inputs, scripts, test standards,
        // generated tests, and the AI declaration are all compared
        // against the remote, so a label naming only outputs
        // understated what a check here claims.
        "github-mirror": "Published files match the GitHub mirror",
        "zenodo-deposit": "Published files match the Zenodo deposit",
        "figure-frozen": "Manuscript figures frozen in Overleaf",
        "unique-basenames": "File names unique across the deposit",
        "ai-declaration-attested": "AI declaration signed off",
        "missing-from-manifest": "Outputs pinned in the manifest",
        "script-not-pinned": "Scripts match the manifest",
        "nondeterminism-undeclared": "Randomness seeded or declared",
        "binary-not-declared": "Invoked binaries declared",
        "binary-not-captured": "Binary versions captured",
        "binary-drifted": "Binaries match their captured hashes",
    };

    var _DICT_UNMET_REQUIREMENT_HINTS = {
        "figure-frozen": "Freeze via each plot file's Overleaf " +
            "badge, then re-verify",
        "unique-basenames": "A Zenodo deposit is flat: rename one " +
            "of the files that share this name",
        "ai-declaration-attested": "Sign off in the declaration " +
            "body above",
        "missing-from-manifest": "Refresh the manifest (Project " +
            "block → Artifacts)",
        "script-not-pinned": "Script changed since the manifest " +
            "was written — re-run or refresh the manifest " +
            "(Project block → Artifacts)",
        "nondeterminism-undeclared": "Seed the RNG or declare the " +
            "randomness (Project block → Determinism)",
        "binary-not-declared": "Declare the binary (Project block " +
            "→ Software)",
        "binary-not-captured": "Capture its version + SHA " +
            "(Project block → Software)",
        "binary-drifted": "Re-run with the current binary and " +
            "re-capture, or restore the published binary",
    };

    // Row name -> the blocker-wire criterion that carries its
    // offending-file list.
    var _DICT_REQUIREMENT_BLOCKER_CRITERIA = {
        "github-mirror": "not-in-github-mirror",
        "zenodo-deposit": "not-in-zenodo-deposit",
        "figure-frozen": "figure-not-frozen",
        "unique-basenames": "basename-collision",
    };

    var _DICT_VERIFY_SERVICE_BY_REQUIREMENT = {
        "github-mirror": "github",
        "zenodo-deposit": "zenodo",
    };

    function _fdictStepLevelCell(dictContext, iIndex, iLevel) {
        var dictLevels = (dictContext.dictStepLevels || {})[
            String(iIndex)] || {};
        var dictCell = dictLevels["s" + iLevel];
        return (dictCell && typeof dictCell === "object")
            ? dictCell : null;
    }

    /* A test axis that passed but whose recorded digests the poll
       could not compare with the files. Said once, shown by the
       badge, the requirement row and the warning cell alike: the
       sentence is the server's verdict put into words, never a
       second judgment. Clicking any of them runs the diagnosis. */
    var _S_FRESHNESS_UNCHECKED_TITLE = "The tests passed, but vaibify " +
        "could not check whether the files still match that run. " +
        "This is not a failure, and nothing is marked stale. " +
        "Click to run a diagnosis.";

    var _DICT_TEST_AXIS_BY_APPROVER = {
        "unitTest": "sUnitTest",
        "integrity": "sIntegrity",
        "qualitative": "sQualitative",
        "quantitative": "sQuantitative",
    };

    function _fbIsTestAxisRequirement(sName) {
        return Object.keys(_DICT_TEST_AXIS_BY_APPROVER).some(
            function (sApprover) {
                return _DICT_TEST_AXIS_BY_APPROVER[sApprover] === sName;
            });
    }

    function _fbStepAxisPassIsUnchecked(dictContext, iIndex, sApprover) {
        /* The server's verdict for one axis: its Level 1 requirement
           row reads unknown (bMet null) exactly when the pass could
           not be compared with the files. Read from the row rather
           than from the step's blocker because the blocker list keeps
           only the DOMINANT criterion per step, and a step that is
           also script-stale would otherwise show a plain Passed. */
        var sAxis = _DICT_TEST_AXIS_BY_APPROVER[sApprover];
        var dictCell = _fdictStepLevelCell(dictContext, iIndex, 1);
        if (!sAxis || !dictCell) return false;
        return (dictCell.listRequirements || []).some(
            function (dictReq) {
                return dictReq.sName === sAxis && dictReq.bMet === null;
            });
    }

    function _fsBuildUncheckedBadge() {
        return '<span class="verification-badge state-unchecked ' +
            'freshness-unchecked-diagnose" role="button" ' +
            'tabindex="0" title="' +
            fnEscapeHtml(_S_FRESHNESS_UNCHECKED_TITLE) + '">' +
            "? Passed, couldn't check freshness</span>";
    }

    /* A dependency scan that no longer describes the step's scripts:
       unknown, and not for the reason a stale remote verify is. */
    var _S_DEPENDENCIES_REQUIREMENT = "dependencies-reconciled";
    var _S_DEPENDENCIES_UNCHECKED_TITLE = "Not checked against the " +
        "current scripts yet";

    function _fsBuildRequirementMark(bMet, sName) {
        if (bMet === true) {
            return VaibifyUtilities.fsBuildAttainedFavicon(
                "met", "Requirement met");
        }
        if (bMet === false) {
            return '<span class="envelope-warn" title="Requirement ' +
                'not met">&#9888;</span>';
        }
        if (_fbIsTestAxisRequirement(sName)) {
            return '<span class="envelope-light envelope-light-unknown ' +
                'freshness-unchecked-diagnose" role="button" ' +
                'tabindex="0" title="' +
                fnEscapeHtml(_S_FRESHNESS_UNCHECKED_TITLE) +
                '"></span>';
        }
        if (sName === _S_DEPENDENCIES_REQUIREMENT) {
            return '<span class="envelope-light envelope-light-unknown"' +
                ' title="' +
                fnEscapeHtml(_S_DEPENDENCIES_UNCHECKED_TITLE) +
                '"></span>';
        }
        return '<span class="envelope-light envelope-light-unknown"' +
            ' title="Not verifiable right now — the last remote ' +
            'verify is stale"></span>';
    }

    function _fsRequirementLabel(sName) {
        return _DICT_REQUIREMENT_LABELS[sName] || sName;
    }

    function _fsLevelSectionCounts(dictContext, iIndex, iLevel) {
        // Compact "6/7" summary; the header's cell carries the
        // not-applicable dash and the tooltip carries the prose, so
        // an empty string is honest for those cases.
        var sState = dictContext.fsLevelCellState(iIndex, iLevel);
        if (sState === "not-applicable") return "";
        var dictCell = _fdictStepLevelCell(dictContext, iIndex, iLevel);
        if (!dictCell) return "";
        return dictCell.iSatisfied + "/" + dictCell.iTotal;
    }

    function _fsRenderStepLevelSectionHeader(
        iIndex, iLevel, dictContext, bExpanded
    ) {
        return '<div class="step-level-section-header"' +
            ' data-step="' + iIndex + '"' +
            ' data-level="' + iLevel + '">' +
            '<span class="step-level-section-caret">' +
            (bExpanded ? "&#9662;" : "&#9656;") + '</span>' +
            fsBuildLevelCell(
                dictContext.fsLevelCellState(iIndex, iLevel),
                dictContext.fsLevelCellTooltip(iIndex, iLevel)) +
            '<span class="step-level-section-title">' +
            _DICT_STEP_LEVEL_NAMES[iLevel] + '</span>' +
            '<span class="step-level-section-counts">' +
            fnEscapeHtml(
                _fsLevelSectionCounts(dictContext, iIndex, iLevel)) +
            '</span>' +
            '<span class="step-level-info"' +
            ' data-step="' + iIndex + '"' +
            ' data-level="' + iLevel + '"' +
            ' title="Show every Level ' + iLevel +
            ' requirement for this step">&#9432;</span>' +
            '</div>';
    }

    function _flistRequirementOffenders(dictReq, iIndex, iLevel,
        dictContext) {
        var dictBlockerMap = iLevel === 2
            ? dictContext.dictBlockersByStepLevel2
            : dictContext.dictBlockersByStepLevel3;
        var dictEntry = (dictBlockerMap || {})[iIndex];
        if (!dictEntry) return [];
        var sCriterion =
            _DICT_REQUIREMENT_BLOCKER_CRITERIA[dictReq.sName]
            || dictReq.sName;
        if (dictEntry.sCriterion !== sCriterion) return [];
        return dictEntry.listOffendingFiles || [];
    }

    function _fsServerDeclarationHint(dictReq, iIndex, dictContext) {
        // A stale or uncheckable sign-off carries the server's own
        // sentence naming its cause; the static hint would say only
        // "sign off", which is not why the requirement is unmet.
        if (dictReq.sName !== "ai-declaration-attested") return "";
        var dictEntry = (dictContext.dictBlockersByStepLevel2 ||
            {})[iIndex];
        if (!dictEntry || (dictEntry.sCriterion !==
                "ai-declaration-stale" && dictEntry.sCriterion !==
                "ai-declaration-uncheckable")) {
            return "";
        }
        return dictEntry.sRemediationHint || "";
    }

    function _fsDependencyScanNotCurrentHtml(dictEntry, dictContext) {
        /* A changed script is rescanned by the hub, and the row says
           so only while the poll reports that scan in flight. The
           sentence names the project, not the step: a scan in flight
           covers the steps that had changed when it started. Every
           other case names the server's reason, and offers the scan
           unless the script lies outside the project repository,
           where no scan can read it. */
        if (dictEntry.sDependencyCause === "changed" &&
                dictContext.bDependencyScanRunning === true) {
            return '<div class="step-level-requirement-hint ' +
                'dependency-scan-running">Scanning this project\'s ' +
                'scripts for undeclared dependencies…</div>';
        }
        var sReasonHtml = fnEscapeHtml("Dependency scan not current: " +
            (dictEntry.sDependencyReason || "unknown reason") + ".");
        if (dictEntry.sDependencyCause === "outside-repository") {
            return '<div class="step-level-requirement-hint">' +
                sReasonHtml + '</div>';
        }
        return '<div class="step-level-requirement-hint">' +
            sReasonHtml + ' <button class="btn btn-small ' +
            'wf-rescan-dependencies">Scan again</button></div>';
    }

    function _fsDependencyFindingsHtml(dictReq, iIndex, dictContext) {
        /* The scan's own findings, reason and cause, carried on the
           step's Level 1 blocker whichever criterion dominates it.
           Each unreconciled read is declared in the workflow or
           dismissed by the researcher. */
        var dictEntry = (dictContext.dictBlockersByStep || {})[iIndex] ||
            {};
        if (dictReq.bMet === null) {
            return _fsDependencyScanNotCurrentHtml(dictEntry, dictContext);
        }
        return (dictEntry.listDependencyFindings || []).map(
            function (dictFinding) {
                return '<div class="step-level-requirement-hint">' +
                    fnEscapeHtml(dictFinding.sScriptPath + " reads " +
                        dictFinding.sScannedPath + " (" +
                        dictFinding.sUpstreamStepId + "'s " +
                        dictFinding.sMatchedOutput + ") — declare it " +
                        "with {step:" + dictFinding.sUpstreamStepId +
                        ".<stem>} or dismiss it.") +
                    ' <button class="btn btn-small ' +
                    'wf-dismiss-dependency" data-step="' + iIndex +
                    '" data-scanned="' +
                    fnEscapeHtml(dictFinding.sScannedPath) +
                    '" data-upstream="' +
                    fnEscapeHtml(dictFinding.sUpstreamStepId) +
                    '">Dismiss</button></div>';
            }).join("");
    }

    function _fsRequirementHintHtml(dictReq, iIndex, iLevel,
        dictContext) {
        if (dictReq.bMet === true) return "";
        if (dictReq.sName === "dependencies-reconciled") {
            return _fsDependencyFindingsHtml(dictReq, iIndex, dictContext);
        }
        var listParts = [];
        var listOffenders = _flistRequirementOffenders(
            dictReq, iIndex, iLevel, dictContext);
        if (listOffenders.length > 0) {
            listParts.push("Differs: " + listOffenders.map(
                function (sPath) {
                    return sPath.split("/").pop();
                }).join(", "));
        }
        var sHint = _fsServerDeclarationHint(dictReq, iIndex,
            dictContext) || _DICT_UNMET_REQUIREMENT_HINTS[dictReq.sName];
        if (sHint) listParts.push(sHint);
        if (listParts.length === 0) return "";
        return '<div class="step-level-requirement-hint">' +
            fnEscapeHtml(listParts.join(" — ")) + '</div>';
    }

    function _fsRequirementActionHtml(dictReq) {
        // Only actions with an existing shared handler render here;
        // everything else stays a hint so the one real control is
        // never duplicated.
        var sService =
            _DICT_VERIFY_SERVICE_BY_REQUIREMENT[dictReq.sName];
        if (!sService || dictReq.bMet === true) return "";
        return ' <button class="btn wf-verify-remote ' +
            'step-level-verify" data-service="' + sService +
            '">Verify now</button>';
    }

    function _fsRenderLevelRequirementRows(iIndex, iLevel,
        dictContext) {
        var dictCell = _fdictStepLevelCell(dictContext, iIndex, iLevel);
        var listRequirements =
            (dictCell && dictCell.listRequirements) || [];
        if (listRequirements.length === 0) {
            return '<div class="detail-note">This step has no ' +
                'requirements at this level.</div>';
        }
        var sHtml = "";
        listRequirements.forEach(function (dictReq) {
            sHtml += '<div class="step-level-requirement-row">' +
                _fsBuildRequirementMark(dictReq.bMet, dictReq.sName) +
                '<span class="step-level-requirement-label">' +
                fnEscapeHtml(_fsRequirementLabel(dictReq.sName)) +
                '</span>' +
                _fsRequirementActionHtml(dictReq) +
                '</div>' +
                _fsRequirementHintHtml(
                    dictReq, iIndex, iLevel, dictContext);
        });
        return sHtml;
    }

    function _fsRequirementMarkMeaning(bMet, sName) {
        if (bMet === true) return "(check = requirement met)";
        if (bMet === false) return "(⚠ = requirement not met)";
        if (_fbIsTestAxisRequirement(sName)) {
            return "(hollow circle = the tests passed, but could not " +
                "be checked against the files right now)";
        }
        if (sName === _S_DEPENDENCIES_REQUIREMENT) {
            return "(hollow circle = not checked against the current " +
                "scripts yet)";
        }
        return "(hollow circle = not verifiable right now — " +
            "the last remote verify is stale)";
    }

    function fsBuildLevelRequirementsListHtml(dictCell, iLevel) {
        // The ⓘ modal body: every requirement of one rung with its
        // live mark — built from the same wire list the cell counts
        // derive from — and a parenthetical spelling the mark out.
        var listRequirements = dictCell.listRequirements || [];
        if (listRequirements.length === 0) {
            return '<div class="detail-note">This step has no ' +
                'Level ' + iLevel + ' requirements.</div>';
        }
        return listRequirements.map(function (dictReq) {
            return '<div class="step-level-requirement-row">' +
                _fsBuildRequirementMark(dictReq.bMet, dictReq.sName) +
                '<span class="step-level-requirement-label">' +
                fnEscapeHtml(_fsRequirementLabel(dictReq.sName)) +
                '</span>' +
                '<span class="step-level-requirement-meaning">' +
                fnEscapeHtml(_fsRequirementMarkMeaning(
                    dictReq.bMet, dictReq.sName)) +
                '</span></div>';
        }).join("");
    }

    function _fsBuildSkippedDataMarker(step, bInteractive) {
        /* An execution setting, not a warning, so it sits beside the
           name rather than in the level strip: a Plot only step that
           has data commands never runs them, and nothing else on the
           collapsed row says so. Matches the runner, which skips only
           on an explicit true. */
        if (bInteractive || step.bPlotOnly !== true ||
                (step.saDataCommands || []).length === 0) {
            return "";
        }
        return '<span class="step-execution-setting" title="' +
            'This step is set to Plot only, so its data commands ' +
            'do not run. Untick Plot only in its Level 1 section ' +
            'to run them.">Data commands skipped (plots only)</span>';
    }

    function fsRenderStepItem(step, iIndex, dictVars, dictContext) {
        var bInteractive = fbStepIsInteractive(step);
        // The run light is EXECUTION-ONLY (its original meaning):
        // queued / running / how the last run ended. Verification
        // lives entirely in the ⚠ + L1/L2/L3 strip; the light and
        // the run checkbox form the execution cluster on the left
        // (intent + fact, side by side).
        var sRunStatus = dictContext.dictStepStatus[iIndex] || "";
        var bRunEnabled = step.bRunEnabled !== false;
        var bSelected = iIndex === dictContext.iSelectedStepIndex;
        var bExpanded = dictContext.setExpandedSteps.has(iIndex);

        var sStepNumber = dictContext.fsComputeStepLabel(iIndex);

        var sHtml = '<div class="step-wrapper" '
            + 'data-step-index="' + iIndex + '">' +
            '<div class="step-item' + (bSelected ? " selected" : "") +
            (bInteractive ? " interactive" : "") +
            '" data-index="' + iIndex + '" draggable="true">' +
            '<input type="checkbox" class="step-checkbox" ' +
            'title="Include this step when running the project"' +
            (bRunEnabled ? " checked" : "") + ">" +
            (fbStepRunsNoCommands(step)
                ? _fsBuildNoExecutionCell()
                : _fsBuildStepStatusCell(
                    sRunStatus,
                    !!dictContext.dictStepTaint[iIndex])) +
            '<span class="step-number">' +
            sStepNumber + "</span>" +
            '<span class="step-name" title="' +
            fnEscapeHtml(step.sName) + '">' +
            fnEscapeHtml(step.sName) + "</span>" +
            _fsBuildSkippedDataMarker(step, bInteractive) +
            // Every warning the step carries — staleness, blockers,
            // unseeded randomness, regressions — is consolidated
            // into the ⚠ column of the level strip, one
            // plain-English tooltip line per reason. No inline
            // glyphs render beside the step name; the per-file ✎/⚠
            // marks in the expanded detail still identify *which*
            // file went stale or missing.
            _fsBuildStepLevelStrip(dictContext, iIndex) +
            "</div>";

        if (!bExpanded) {
            return sHtml + '</div>';
        }

        // Hierarchical detail (2026-07-18): an optional Description
        // block, then one expandable section per ladder rung. The
        // Level 1 body is the workbench — the step's own artifacts
        // ARE its self-consistency surface. No Directory display:
        // the rename cascade pins the directory to the step name,
        // so the row's name already says it.
        sHtml += '<div class="step-detail expanded' +
            '" data-index="' + iIndex + '">';

        var sResolvedDir = dictContext.fsResolveTemplate(
            step.sDirectory || "", dictVars);
        sHtml += _fsRenderStepDescriptionBlock(
            step, iIndex, dictContext);
        sHtml += fsRenderOutputContextNote(dictContext, iIndex);

        for (var iLevel = 1; iLevel <= 3; iLevel++) {
            sHtml += _fsRenderStepLevelSection(
                step, iIndex, iLevel, dictVars, dictContext,
                sResolvedDir);
        }

        sHtml += "</div>";
        sHtml += "</div>";
        return sHtml;
    }

    function fsRenderOutputContextNote(dictContext, iIndex) {
        /* Recorded facts, said neutrally: these outputs were produced
           under different execution settings or hardware, and these
           facts differ. Never "a different computer", and never styled
           as a failure -- the server decided every word of it. */
        var dictNote =
            (dictContext.dictOutputContextNotes || {})[String(iIndex)];
        if (!dictNote) return "";
        var listParts = (dictNote.listDifferences || []).map(
            function (dictDifference) {
                return dictDifference.sFact + ": was " +
                    dictDifference.sThere + ", now " +
                    dictDifference.sHere;
            });
        return '<div class="output-context-note">' +
            fnEscapeHtml(dictNote.sMessage +
                (listParts.length ? " (" + listParts.join("; ") + ")"
                    : "") + ".") + '</div>';
    }

    function _fsRenderStepLevelSection(
        step, iIndex, iLevel, dictVars, dictContext, sResolvedDir
    ) {
        var bExpanded = dictContext.fbIsStepLevelExpanded
            ? dictContext.fbIsStepLevelExpanded(iIndex, iLevel)
            : iLevel === 1;
        var sHtml = '<div class="step-level-section">' +
            _fsRenderStepLevelSectionHeader(
                iIndex, iLevel, dictContext, bExpanded);
        if (!bExpanded) {
            return sHtml + '</div>';
        }
        sHtml += '<div class="step-level-section-body">';
        if (iLevel === 1) {
            sHtml += step.sStepKind === "ai-declaration"
                ? '<div class="detail-note">This step has no ' +
                    'requirements at this level.</div>'
                : _fsRenderLevelOneBody(
                    step, iIndex, dictVars, dictContext,
                    sResolvedDir);
        } else {
            if (iLevel === 2 && step.sStepKind === "ai-declaration") {
                sHtml += fsRenderAiDeclarationBody(
                    step, iIndex, dictContext);
            }
            sHtml += _fsRenderLevelRequirementRows(
                iIndex, iLevel, dictContext);
        }
        return sHtml + '</div></div>';
    }

    function _fsRenderLevelOneBody(
        step, iIndex, dictVars, dictContext, sResolvedDir
    ) {
        var bInteractive = fbStepIsInteractive(step);
        var sHtml = "";
        if (!bInteractive) {
            sHtml += '<div class="detail-label plot-only-row">' +
                '<label class="plot-only-toggle">' +
                '<input type="checkbox" class="plot-only-checkbox"' +
                ' data-step="' + iIndex + '"' +
                (step.bPlotOnly !== false ? " checked" : "") + '>' +
                ' Plot only (skip data analysis)</label></div>';
        }

        if (bInteractive) {
            var bHasPlots = (step.saPlotCommands || []).length > 0;
            sHtml += '<div class="interactive-run-section">' +
                '<button class="btn btn-interactive-run" ' +
                'data-index="' + iIndex + '">' +
                '&#9654; Run in Terminal</button>';
            if (bHasPlots) {
                sHtml += ' <button class="btn btn-interactive-plots" ' +
                    'data-index="' + iIndex + '">' +
                    '&#9654; Run Plots</button>';
            }
            sHtml += '<div class="detail-note">This step requires ' +
                'human judgment. It will run in the terminal; a ' +
                'window can open on your screen only if this project ' +
                'sets x11Forwarding.</div></div>';
        }

        sHtml += fsRenderInputDataSection(
            step, iIndex, dictVars, dictContext
        );

        sHtml += fsRenderTrackedFileSection(
            "Scripts", "saStepScripts",
            step.saStepScripts || [], iIndex, dictVars,
            sResolvedDir, dictContext
        );

        sHtml += fsRenderSectionLabel(
            "Data Analysis Commands", iIndex, "saDataCommands"
        );
        if (step.saDataCommands) {
            step.saDataCommands.forEach(function (sCmd, iCmdIdx) {
                sHtml += fsRenderDetailItem(
                    sCmd, dictVars, "command", "saDataCommands",
                    iIndex, iCmdIdx, sResolvedDir, dictContext
                );
            });
        }
        if ((step.saDataCommands || []).length > 0) {
            sHtml += '<button class="btn btn-run-data" ' +
                'data-step="' + iIndex +
                '">Run Data Analysis</button>';
        }

        if ((step.saDataCommands || []).length > 0) {
            sHtml += '<div class="timestamp-field">' +
                fsRenderDataMtime(iIndex, dictContext) + '</div>';
        }

        sHtml += fsRenderSectionLabel(
            "Output Data", iIndex, "saOutputDataFiles"
        );
        if (step.saOutputDataFiles) {
            step.saOutputDataFiles.forEach(function (sFile, iFileIdx) {
                sHtml += fsRenderDetailItem(
                    sFile, dictVars, "output", "saOutputDataFiles",
                    iIndex, iFileIdx, sResolvedDir, dictContext
                );
            });
        }

        sHtml += fsRenderSectionLabel(
            "Plot Commands", iIndex, "saPlotCommands"
        );
        if (step.saPlotCommands) {
            step.saPlotCommands.forEach(function (sCmd, iCmdIdx) {
                sHtml += fsRenderDetailItem(
                    sCmd, dictVars, "command", "saPlotCommands",
                    iIndex, iCmdIdx, sResolvedDir, dictContext
                );
            });
        }
        if ((step.saPlotCommands || []).length > 0) {
            sHtml += '<button class="btn btn-run-plots" ' +
                'data-step="' + iIndex +
                '">Run Plots</button>';
        }

        sHtml += fsRenderSectionLabel(
            "Plot Files", iIndex, "saPlotFiles"
        );
        if (step.saPlotFiles) {
            step.saPlotFiles.forEach(function (sFile, iFileIdx) {
                sHtml += fsRenderDetailItem(
                    sFile, dictVars, "output", "saPlotFiles",
                    iIndex, iFileIdx, sResolvedDir, dictContext
                );
            });
        }

        if ((step.saPlotFiles || []).length > 0) {
            sHtml += fsRenderPlotStandardButtons(iIndex);
        }

        if ((step.saPlotFiles || []).length > 0) {
            sHtml += '<div class="timestamp-field">' +
                fsRenderPlotMtime(iIndex, dictContext) + '</div>';
        }

        sHtml += fsRenderTrackedFileSection(
            "Test Standards", "saTestStandards",
            step.saTestStandards || [], iIndex, dictVars,
            sResolvedDir, dictContext
        );

        sHtml += fsRenderVerificationBlock(step, iIndex, dictContext);
        sHtml += fsRenderDiscoveredOutputs(iIndex, dictContext);
        sHtml += fsRenderRunStepButton(step, iIndex);
        sHtml += fsRenderLastRunLine(step, iIndex, dictContext);
        return sHtml;
    }

    function _fsRenderStepDescriptionBlock(step, iIndex, dictContext) {
        // Optional researcher/agent-authored prose on what the step
        // does (sDescription). The header always renders so the
        // affordance is discoverable; the body opens seeded on
        // existing text, and clicking the text opens the inline
        // editor.
        var bExpanded = dictContext.fbIsStepDescriptionExpanded
            ? dictContext.fbIsStepDescriptionExpanded(iIndex)
            : false;
        var sHtml = '<div class="step-description-block">' +
            '<div class="step-description-header"' +
            ' data-step="' + iIndex + '"' +
            ' title="A brief note on what this step does — ' +
            'optional, written by you or an agent">' +
            '<span class="step-level-section-caret">' +
            (bExpanded ? "&#9662;" : "&#9656;") + '</span>' +
            '<span class="step-level-section-title">' +
            'Description</span></div>';
        if (!bExpanded) {
            return sHtml + '</div>';
        }
        var sText = (step.sDescription || "").trim();
        sHtml += '<div class="step-description-body"' +
            ' data-step="' + iIndex + '">' +
            '<div class="step-description-text' +
            (sText ? "" : " step-description-placeholder") + '"' +
            ' data-step="' + iIndex + '"' +
            ' title="Click to edit">' +
            (sText
                ? fnEscapeHtml(sText)
                : "Add a few sentences on what this step " +
                    "does…") +
            '</div></div>';
        return sHtml + '</div>';
    }

    function fsRenderRunStepButton(step, iIndex) {
        if (fbStepIsInteractive(step)) return "";
        var bHasDataCmds = (step.saDataCommands || []).length > 0;
        var bHasPlotCmds = (step.saPlotCommands || []).length > 0;
        if (!bHasDataCmds && !bHasPlotCmds) return "";
        return '<button class="btn btn-primary btn-run-step" ' +
            'data-step="' + iIndex +
            '">&#9654; Run Step</button>';
    }

    function fsRenderVerificationBlock(step, iIndex, dictContext) {
        /* The Unit Tests row is drawn for the steps the hub gives a
           verdict to, with that verdict; "" is a step that need not
           answer and has no test, which gets no row. */
        var sUnitState = dictContext.fsStepTestVerdict(iIndex);
        var dictVerify = dictContext.fdictGetVerification(step);
        var sHtml = '<div class="detail-label">Verification</div>';
        sHtml += '<div class="verification-block" data-step="' +
            iIndex + '">';
        var listModified = dictVerify.listModifiedFiles || [];
        if (listModified.length > 0) {
            var listNames = listModified.map(function (sPath) {
                return sPath.split("/").pop();
            });
            sHtml += '<div class="output-modified-warning">' +
                '\u26A0 Modified: ' +
                fnEscapeHtml(listNames.join(", ")) + '</div>';
        }
        sHtml += fsRenderStaleArtifactRows(
            dictContext, iIndex);
        if (sUnitState === "failed") {
            sHtml += '<div class="output-modified-warning">' +
                '\u26A0 Unit tests failing</div>';
        }
        if (sUnitState) {
            sHtml += fsRenderVerificationRow(
                "Unit Tests", sUnitState, "unitTest", iIndex,
                dictContext
            );
            var sMarkerMtime = (
                dictContext.dictMarkerMtimeByStep || {}
            )[String(iIndex)];
            sHtml += '<div class="timestamp-field">' +
                fsRenderVerificationTimestamp(
                    "Last run",
                    sMarkerMtime ?
                        fsFormatUnixTimestamp(sMarkerMtime) : "") +
                '</div>';
            if (dictContext.setGeneratingInFlight.has(iIndex)) {
                sHtml += '<div class="unit-tests-expanded">' +
                    '<button class="btn-generate-test" disabled>' +
                    '<span class="spinner"></span> ' +
                    'Building Tests\u2026</button></div>';
            } else if (dictContext.setExpandedUnitTests.has(iIndex)) {
                sHtml += fsRenderUnitTestsExpanded(
                    step, iIndex, dictContext);
            }
        }
        var bHasDeps = dictContext.flistDependencyEdgesOfStep(
            iIndex).length > 0;
        if (bHasDeps) {
            var sDepsState = dictContext.fsStepDependencyVerdict(iIndex);
            sHtml += fsRenderVerificationRow(
                "Dependencies", sDepsState, "deps", iIndex,
                dictContext
            );
            sHtml += '<div class="timestamp-field">' +
                fsRenderVerificationTimestamp(
                    "Last checked", dictVerify.sLastDepsCheck) +
                '</div>';
            if (dictContext.setExpandedDeps.has(iIndex)) {
                sHtml += fsRenderDepsExpanded(iIndex, dictContext);
            }
        }
        sHtml += _fsRenderUndeclaredDependenciesRow(iIndex, dictContext);
        sHtml += fsRenderVerificationRow(
            dictContext.sUserName, dictVerify.sUser, "user", iIndex,
            dictContext
        );
        sHtml += '<div class="timestamp-field">' +
            fsRenderVerificationTimestamp(
                "Last updated", dictVerify.sLastUserUpdate) +
            '</div>';
        sHtml += _fsRenderSignOffStaleReason(
            iIndex, dictVerify, dictContext);
        sHtml += '</div>';
        return sHtml;
    }

    function _fsRenderSignOffStaleReason(iIndex, dictVerify, dictContext) {
        /* Why the researcher's sign-off went stale, in the server's
           words, under the badge it explains. The step's blocker can
           carry the same sentence, but another blocker hides it. */
        var sReason = (dictContext.dictSignOffStaleReasons ||
            {})[String(iIndex)];
        if (dictVerify.sUser !== "stale" || !sReason) return "";
        return '<div class="output-modified-warning ' +
            'sign-off-stale-reason">\u26A0 ' + fnEscapeHtml(sReason) +
            '</div>';
    }

    function _fsRenderUndeclaredDependenciesRow(iIndex, dictContext) {
        /* What the dependency scan found in this step's scripts, where
           the researcher works. Drawn only while the Level 1 cell
           itself carries the requirement (the server lists it only
           when it fails or is unknown), so the row and the cell fail
           on the same set; a step with no declared dependency is the
           usual case, so it does not hang off the Dependencies row. */
        var dictCell = _fdictStepLevelCell(dictContext, iIndex, 1);
        var dictReq = ((dictCell && dictCell.listRequirements) || [])
            .filter(function (dictEach) {
                return dictEach.sName === _S_DEPENDENCIES_REQUIREMENT;
            })[0];
        if (!dictReq || dictReq.bMet === true) return "";
        return '<div class="undeclared-dependencies-row" data-step="' +
            iIndex + '"><div class="step-level-requirement-row">' +
            _fsBuildRequirementMark(dictReq.bMet, dictReq.sName) +
            '<span class="step-level-requirement-label">' +
            'Undeclared dependencies</span></div>' +
            _fsDependencyFindingsHtml(dictReq, iIndex, dictContext) +
            '</div>';
    }

    function fsRenderUnitTestsExpanded(step, iIndex, dictContext) {
        var sHtml = '<div class="unit-tests-expanded">';
        var listCategories = [
            "qualitative", "quantitative", "integrity"];
        var bAnyTests = false;
        for (var i = 0; i < listCategories.length; i++) {
            var sCategory = listCategories[i];
            var dictAnswer = _fdictCategoryAnswer(
                dictContext, iIndex, sCategory);
            var sCatState = _fsCategoryDisplayState(
                dictAnswer, dictContext.fsGetCategoryState(step, sCategory));
            var sLabel = dictContext.fsTestCategoryLabel(sCategory);
            var dictTests = dictContext.fdictGetTests(step);
            var sCatKey = "dict" +
                sCategory.charAt(0).toUpperCase() +
                sCategory.slice(1);
            sHtml += fsRenderSubTestRow(
                sLabel, sCatState, sCategory, iIndex, dictContext);
            sHtml += _fsRenderGeneratorNote(dictTests[sCatKey]);
            sHtml += _fsRenderCategoryAnswerNote(dictAnswer);
            var setExp = dictContext.fsetGetExpandedCategory(
                sCategory);
            if (setExp.has(iIndex)) {
                sHtml += fsRenderSubTestExpanded(
                    step, iIndex, sCategory, dictContext);
            }
            if (((dictTests[sCatKey] || {}).saCommands ||
                []).length > 0) {
                bAnyTests = true;
            }
        }
        if (bAnyTests) {
            sHtml += '<button class="btn btn-run-all-tests" ' +
                'data-step="' + iIndex +
                '">Run All Tests</button>';
        }
        sHtml += fsRenderGenerateButton(step, iIndex, dictContext);
        sHtml += '</div>';
        return sHtml;
    }

    var SET_VERIFICATION_STATE_CLASSES = new Set([
        "untested", "passed", "failed", "error", "stale", "unnecessary",
        "passed-from-marker", "outputs-changed", "outputs-missing",
        "unanswered",
    ]);

    function _fdictCategoryAnswer(dictContext, iIndex, sCategory) {
        /* The hub's answer for one test category of a step, or null
           until one has been delivered. */
        var dictAnswers = dictContext.fdictStepTestAnswers
            ? dictContext.fdictStepTestAnswers(iIndex) : null;
        return ((dictAnswers || {}).dictCategories || {})[sCategory] ||
            null;
    }

    function _fsCategoryDisplayState(dictAnswer, sAxisState) {
        /* A category's badge, from the hub's answer for it. A tested
           category shows the hub's result; one with a stated reason,
           or on a step that need not answer, is N/A; one with neither
           tests nor a reason reads "No tests". With no answer
           delivered yet the hub's stored word is shown as it stands. */
        if (!dictAnswer) return sAxisState;
        if (dictAnswer.sAnswer === "unanswered") return "unanswered";
        if (dictAnswer.sAnswer === "tested") return sAxisState;
        return "unnecessary";
    }

    function fsVerificationStateClass(sState) {
        /* A state word from project data becomes a CSS class only if
           it is in the vocabulary the label and icon functions know;
           anything else renders as the "Untested" those functions
           already show for it, never as raw text in an attribute. */
        return SET_VERIFICATION_STATE_CLASSES.has(sState)
            ? sState : "untested";
    }

    function fsRenderSubTestRow(
        sLabel, sState, sCategory, iIndex, dictContext
    ) {
        var setExp = dictContext.fsetGetExpandedCategory(sCategory);
        var bExpanded = setExp.has(iIndex);
        var sTriangle = '<span class="expand-triangle">' +
            (bExpanded ? "\u25BE" : "\u25B8") + '</span> ';
        var sStateClass = fsVerificationStateClass(sState);
        var sBadge = '<span class="verification-badge state-' +
            sStateClass + '">' +
            dictContext.fsVerificationStateIcon(sState) + ' ' +
            dictContext.fsVerificationStateLabel(sState) +
            '</span>';
        if (_fbStepAxisPassIsUnchecked(dictContext, iIndex, sCategory)) {
            sBadge = _fsBuildUncheckedBadge();
        }
        return '<div class="sub-test-row expandable" data-step="' +
            iIndex + '" data-approver="' + sCategory + '">' +
            '<span class="verification-label">' +
            sTriangle + fnEscapeHtml(sLabel) + '</span>' +
            '<span class="sub-test-row-end">' + sBadge +
            _fsBuildCategoryMenuButton(
                dictContext, iIndex, sCategory, sLabel) +
            '</span></div>' +
            _fsRenderUnrunFilesNote(sState, sCategory, iIndex, dictContext) +
            _fsRenderUndeclaredPassingNote(sCategory, iIndex, dictContext) +
            _fsRenderUnneededTierNote(sState, sCategory, iIndex, dictContext) +
            _fsRenderDeleteUnusedButtons(sCategory, iIndex, dictContext) +
            _fsRenderNeverRunNote(sState, sCategory, iIndex, dictContext) +
            _fsRenderFailedTierRemedy(sState, sCategory, iIndex);
    }

    function _fsBuildCategoryMenuButton(dictContext, iIndex, sCategory,
        sLabel) {
        /* The menu for a category the hub says has no tests: with no
           answer it offers "Not applicable…", and with a stated
           reason it offers to change or withdraw it. Always on the
           row, never revealed on hover. A category with tests, or on a
           step that need not answer, has no such menu. */
        var dictAnswer = _fdictCategoryAnswer(dictContext, iIndex, sCategory);
        var sAnswer = (dictAnswer || {}).sAnswer;
        if (sAnswer !== "unanswered" && sAnswer !== "not-applicable") {
            return "";
        }
        return '<button type="button" class="row-overflow-btn ' +
            'category-menu-btn" aria-haspopup="menu" aria-label="' +
            fnEscapeHtml("Actions for " + sLabel) +
            '" title="More actions" data-step="' + iIndex +
            '" data-category="' + sCategory + '">⋯</button>';
    }

    var _SET_RERECORDABLE_CATEGORIES = new Set(["quantitative", "qualitative"]);

    function _fsRenderFailedTierRemedy(sState, sCategory, iIndex) {
        /* A failed tier names where to look and what can be done: its
           output, which names each failing check, and for a tier that
           compares outputs with recorded values, re-recording them.
           That is a judgment, so the button asks before it acts. */
        if (sState !== "failed") return "";
        var sHtml = '<div class="sub-test-note test-failed-tier-note">' +
            'Some of these tests failed. Their output names each ' +
            'failing check.</div><div class="sub-test-actions">' +
            '<button type="button" class="btn btn-show-tier-output" ' +
            'data-step="' +
            iIndex + '" data-category="' + sCategory +
            '">Show the output</button>';
        if (_SET_RERECORDABLE_CATEGORIES.has(sCategory)) {
            sHtml += '<button type="button" class="btn ' +
                'btn-rerecord-tier" data-step="' + iIndex +
                '" data-category="' + sCategory +
                '">Re-record from current outputs…</button>';
        }
        return sHtml + '</div>';
    }

    function _fsRenderUnneededTierNote(sState, sCategory, iIndex,
        dictContext) {
        /* The hub's note about test files left in a tier the step does
           not need. Information beside the grey N/A, never a warning:
           orange text, no glyph. */
        if (sState !== "unnecessary" || !dictContext.fsUnneededTierFilesNote) {
            return "";
        }
        var sNote = dictContext.fsUnneededTierFilesNote(iIndex, sCategory);
        if (!sNote) return "";
        return '<div class="sub-test-note test-unneeded-tier-note">' +
            fnEscapeHtml(sNote) + '</div>';
    }

    function _fsRenderDeleteUnusedButtons(sCategory, iIndex, dictContext) {
        /* The remedy the notes above name, one click from them: a
           Delete button for each file the hub proved no test command
           names. The hub checks each name again before it deletes. */
        if (!dictContext.flistDeletableTestFiles) return "";
        var listFiles = dictContext.flistDeletableTestFiles(iIndex, sCategory);
        if (!listFiles.length) return "";
        return '<div class="sub-test-actions">' + listFiles.map(
            function (sFile) {
                return '<button type="button" class="btn ' +
                    'btn-delete-unused-test" data-step="' + iIndex +
                    '" data-file="' + fnEscapeHtml(sFile) + '">Delete ' +
                    fnEscapeHtml(sFile) + '</button>';
            }).join("") + '</div>';
    }

    var _DICT_MODEL_GENERATOR_NOTES = {
        "llm-fallback": "Written by a language model because vaibify " +
            "could not read this step's outputs. Review it before " +
            "relying on it.",
        "llm": "Written by a language model at your request. Review " +
            "it before relying on it.",
    };

    function _fsRenderGeneratorNote(dictCategory) {
        /* Who wrote a tier is recorded by the generator (sGenerator);
           a model-written tier says so, because its standards are the
           published criteria that judge outputs whose bytes moved.
           Vaibify's own derivation needs no note. */
        var sNote = _DICT_MODEL_GENERATOR_NOTES[
            (dictCategory || {}).sGenerator];
        return sNote ? '<div class="sub-test-note">' +
            fnEscapeHtml(sNote) + '</div>' : "";
    }

    var _DICT_REASON_AUTHOR_PHRASES = {
        researcher: "Not applicable (your reason): ",
        generator: "Not applicable (found by the test generator): ",
    };

    function _fsRenderCategoryAnswerNote(dictAnswer) {
        /* What the hub says of a category with no tests: the stated
           reason and whose it is, beside the grey N/A it explains, or
           the hub's own sentence for a category with no answer or on a
           step that need not give one. Without it, N/A could be read
           as a tier nobody got round to. */
        if (!dictAnswer) return "";
        var sText = dictAnswer.sNote || "";
        if (dictAnswer.sAnswer === "not-applicable") {
            sText = (_DICT_REASON_AUTHOR_PHRASES[dictAnswer.sReasonBy] ||
                "Not applicable: ") + (dictAnswer.sReason || "");
        }
        if (!sText) return "";
        return '<div class="sub-test-note test-not-applicable-note">' +
            _fsRenderCategoryWarningGlyph(dictAnswer) +
            fnEscapeHtml(sText) +
            _fsRenderCategoryWarningText(dictAnswer) + '</div>';
    }

    function _fsRenderCategoryWarningGlyph(dictAnswer) {
        /* The hub's warning on a category's answer, such as a reason
           only the test generator stated. The hub decides which
           answers carry one; the page draws the glyph where it does. */
        if (!dictAnswer.sWarning) return "";
        return '<span class="test-category-warning-glyph">⚠</span> ';
    }

    function _fsRenderCategoryWarningText(dictAnswer) {
        if (!dictAnswer.sWarning) return "";
        return ' <span class="test-category-warning-text">' +
            fnEscapeHtml(dictAnswer.sWarning) + '</span>';
    }

    function _flistCategoryWarnings(iIndex, dictContext) {
        /* Every warning the hub put on this step's category answers,
           in the hub's words and its category order. */
        var dictAnswers = dictContext.fdictStepTestAnswers
            ? dictContext.fdictStepTestAnswers(iIndex) : null;
        var dictCategories = (dictAnswers || {}).dictCategories || {};
        return Object.keys(dictCategories).map(function (sCategory) {
            return (dictCategories[sCategory] || {}).sWarning || "";
        }).filter(Boolean);
    }

    function _fsRenderUnrunFilesNote(sState, sCategory, iIndex,
        dictContext) {
        /* The hub's own sentence about this tier's test files that no
           test command is known to run. Such a file holds the tier
           back whatever the step's tests do, so "run tests" cannot
           clear it; the sentence says what can. Shown beside a failed
           tier too: the failing file may be the one nothing runs. */
        if (sState === "unnecessary" || !dictContext.fsUnrunTestFilesNote) {
            return "";
        }
        var sNote = dictContext.fsUnrunTestFilesNote(iIndex, sCategory);
        if (!sNote) return "";
        return '<div class="sub-test-note test-unrun-files-note">' +
            fnEscapeHtml(sNote) + '</div>';
    }

    function _fsRenderUndeclaredPassingNote(sCategory, iIndex, dictContext) {
        /* The hub's warning about this tier's test files that no test
           command names and whose last results still pass. Nothing is
           held back, so the badge above is unchanged: the note says
           what will happen when the step's outputs next change. The
           hub decides which tiers it applies to; nothing is judged
           here. */
        if (!dictContext.fsUndeclaredPassingTestFilesNote) return "";
        var sNote = dictContext.fsUndeclaredPassingTestFilesNote(
            iIndex, sCategory);
        if (!sNote) return "";
        return '<div class="sub-test-note test-undeclared-passing-note">' +
            '<span class="test-undeclared-passing-glyph">⚠</span> ' +
            '<span class="test-undeclared-passing-text">' +
            fnEscapeHtml(sNote) + '</span></div>';
    }

    function _fsUnitTestsWarningGlyph(iIndex, dictContext) {
        /* The warning glyph on the Unit Tests row, so the researcher
           can follow it down to the tier's note without opening every
           row. Drawn only for the hub's own warnings, in the hub's
           words. Two kinds reach it. A test file no command names is
           also on the step banner, because its results will go out of
           date. A reason only the test generator stated is shown here
           and on its category, never on the banner: nothing about the
           step will change, and the researcher sees it on opening the
           step. A reason the researcher stated explains a badge and
           earns no glyph. */
        var listNotes = (dictContext.flistUndeclaredPassingTestFileNotes
            ? dictContext.flistUndeclaredPassingTestFileNotes(iIndex) : []
        ).concat(_flistCategoryWarnings(iIndex, dictContext));
        if (!listNotes.length) return "";
        return ' <span class="unit-tests-warning-glyph" title="' +
            fnEscapeHtml(listNotes.join(" ")) + '">⚠</span>';
    }

    function _fsRenderNeverRunNote(sState, sCategory, iIndex, dictContext) {
        /* The server's list of this tier's test files that no run has
           ever recorded. One such file holds the tier at untested no
           matter how often the others pass, so the row names it
           rather than leaving a bare "Untested" nobody can clear. */
        if (sState === "failed" || sState === "unnecessary" ||
                !dictContext.flistNeverRunTestFiles) {
            return "";
        }
        var listNames = dictContext.flistNeverRunTestFiles(
            iIndex, sCategory);
        if (!listNames.length) return "";
        return '<div class="sub-test-note">' +
            fnEscapeHtml(listNames.join(", ")) +
            (listNames.length === 1 ? " has" : " have") +
            " never run, so this tier cannot pass. Run " +
            (listNames.length === 1 ? "it" : "them") +
            ", or remove " + (listNames.length === 1 ? "it" : "them") +
            " if left over.</div>";
    }

    function fsRenderSubTestExpanded(
        step, iIndex, sCategory, dictContext
    ) {
        var dictTests = dictContext.fdictGetTests(step);
        var sCatKey = "dict" +
            sCategory.charAt(0).toUpperCase() +
            sCategory.slice(1);
        var dictCat = dictTests[sCatKey] || {};
        var sStandardsPath = dictCat.sStandardsPath || "";
        /* No remote badges here: the standards file has its own row,
           with its badges, under Test Standards. A second set drawn
           here sat outside any file row, so it floated over whatever
           row was nearest, looked the file up by a step-relative path
           the badge map does not key, and did nothing when clicked. */
        var sHtml = '<div class="sub-test-expanded sub-test-column">';
        if (sStandardsPath) {
            sHtml += '<div><span class="test-standards-link" ' +
                'data-step="' + iIndex +
                '" data-category="' + sCategory +
                '" data-path="' +
                fnEscapeHtml(sStandardsPath) +
                '">Standards</span></div>';
        }
        var sLastOutput = dictCat.sLastOutput || "";
        if (sLastOutput) {
            sHtml += '<div><span class="test-log-link" ' +
                'data-step="' + iIndex +
                '" data-category="' + sCategory +
                '" data-log="' +
                fnEscapeHtml(sCategory) +
                '">Log</span></div>';
        }
        if ((dictCat.saCommands || []).length > 0) {
            sHtml += '<div><button class="btn btn-run-category" ' +
                'data-step="' + iIndex +
                '" data-category="' + sCategory +
                '">Run</button></div>';
        }
        sHtml += fsRenderTestSourceMtimeLine(
            iIndex, sCategory, dictContext);
        if (sCategory === "quantitative") {
            sHtml += fsRenderFalsificationBlock(iIndex, dictContext);
        }
        sHtml += '</div>';
        return sHtml;
    }

    /* --- Falsification attestation (non-gating) ---
       Renders the mutation-testing row inside the Quantitative
       Tests block. Honesty rules: "not applicable" is grey, never
       green; a recorded kill-rate states the tests' fault-detection
       sensitivity, never the result's accuracy; a digest-stale
       record renders stale, not fresh. */

    function _fsFalsificationRow(sBadgeState, sBadgeLabel) {
        return '<div class="sub-test-row">' +
            '<span class="verification-label">Falsification</span>' +
            '<span class="verification-badge state-' + sBadgeState +
            '">' + fnEscapeHtml(sBadgeLabel) + '</span></div>';
    }

    function _fsFalsificationNote(sText) {
        return '<div class="detail-note">' +
            fnEscapeHtml(sText) + '</div>';
    }

    function _fsFalsificationRunButton(iIndex, sLabel) {
        return '<div><button class="btn btn-run-falsification" ' +
            'data-step="' + iIndex + '">' + fnEscapeHtml(sLabel) +
            '</button></div>';
    }

    function fsRenderFalsificationBlock(iIndex, dictContext) {
        var dictState = dictContext.fdictGetFalsificationState ?
            dictContext.fdictGetFalsificationState(iIndex) : null;
        var sHtml = '<div class="falsification-block">';
        if (!dictState) {
            sHtml += _fsFalsificationRow("untested", "not checked");
        } else if (dictState.dictInFlight) {
            sHtml += _fsFalsificationRow(
                "stale", "running…");
            sHtml += _fsFalsificationNote(
                "Mutation testing in progress: injecting faults " +
                "and re-running the step per mutant.");
        } else if (!dictState.dictApplicability ||
                   !dictState.dictApplicability.bApplicable) {
            sHtml += _fsFalsificationRow("untested", "not applicable");
            sHtml += _fsFalsificationNote(
                (dictState.dictApplicability || {}).sReason ||
                "This step cannot be mutation-tested.");
        } else {
            sHtml += _fsRenderFalsificationVerdict(
                iIndex, dictState);
        }
        sHtml += '</div>';
        return sHtml;
    }

    function _fsRenderFalsificationVerdict(iIndex, dictState) {
        var dictRecord = dictState.dictRecord;
        if (!dictRecord) {
            return _fsFalsificationRow("untested", "not run") +
                _fsFalsificationNote(
                    "Would these tests notice if this step's code " +
                    "broke? Mutation testing answers by injecting " +
                    "deliberate faults.") +
                _fsFalsificationRunButton(iIndex, "Check test teeth");
        }
        if (dictRecord.sStatus === "error") {
            return _fsFalsificationRow("failed", "error") +
                _fsFalsificationNote(dictRecord.sReason ||
                    "The mutation run failed.") +
                _fsFalsificationRunButton(iIndex, "Retry");
        }
        if (!dictState.bRecordCurrent) {
            return _fsFalsificationRow("stale", "stale") +
                _fsFalsificationNote(
                    "The step's code or standards changed since " +
                    "this kill-rate was recorded.") +
                _fsFalsificationRunButton(iIndex, "Re-check test teeth");
        }
        return _fsRenderFalsificationKillRate(iIndex, dictRecord);
    }

    function _fsRenderFalsificationKillRate(iIndex, dictRecord) {
        var iPercent = Math.round((dictRecord.fKillRate || 0) * 100);
        var sHtml = _fsFalsificationRow(
            "passed", iPercent + "% killed");
        sHtml += _fsFalsificationNote(
            dictRecord.iMutantsKilled + " of " +
            dictRecord.iMutantsTotal + " injected faults were " +
            "detected by the quantitative tests (" +
            dictRecord.iMutantsSurvived + " survived). This " +
            "measures the tests' fault-detection sensitivity, not " +
            "the result's accuracy; surviving mutants may be " +
            "equivalent (no observable effect).");
        var listSurvivors = dictRecord.listSurvivors || [];
        for (var i = 0; i < listSurvivors.length && i < 5; i++) {
            sHtml += _fsFalsificationNote(
                "survivor: " + listSurvivors[i].sModulePath + ":" +
                listSurvivors[i].iLine + " (" +
                listSurvivors[i].sOperator + ")");
        }
        if (listSurvivors.length > 5) {
            sHtml += _fsFalsificationNote(
                "… and " + (listSurvivors.length - 5) +
                " more survivors (see the record in " +
                ".vaibify/falsification/).");
        }
        sHtml += _fsFalsificationRunButton(
            iIndex, "Re-check test teeth");
        return sHtml;
    }

    function fsRenderTestSourceMtimeLine(
        iIndex, sCategory, dictContext
    ) {
        var dictByStep = dictContext.dictTestCategoryMtimes || {};
        var dictCats = dictByStep[String(iIndex)] || {};
        if (!dictCats.hasOwnProperty(sCategory)) return "";
        var sFormatted = VaibifyUtilities.fsFormatEpochUtc(
            dictCats[sCategory]);
        if (!sFormatted) return "";
        return '<div class="test-source-mtime ' +
            'detail-note">Test file modified: ' +
            fnEscapeHtml(sFormatted) + '</div>';
    }

    function fsRenderDepsExpanded(iIndex, dictContext) {
        /* One item per dependency the HUB lists for the step, with
           the hub's verdict on each; the page judges none. */
        var listEdges = dictContext.flistDependencyEdgesOfStep(iIndex);
        var sHtml = '<div class="deps-expanded">';
        for (var i = 0; i < listEdges.length; i++) {
            var iDep = listEdges[i].iUpstreamStep;
            var depStep = dictContext.dictWorkflow.listSteps[iDep];
            if (!depStep) continue;
            sHtml += fsRenderDepItem(iIndex, iDep, depStep, dictContext);
        }
        sHtml += '<button class="btn btn-small btn-add-deps" ' +
            'data-step="' + iIndex + '" ' +
            'style="margin-top:6px">Update Dependencies</button>';
        sHtml += ' <button class="btn btn-small btn-show-deps" ' +
            'data-step="' + iIndex + '" ' +
            'style="margin-top:6px">Show Dependencies</button>';
        sHtml += '</div>';
        return sHtml;
    }

    function fsRenderDepItem(iIndex, iDep, depStep, dictContext) {
        var tStates = dictContext.ftComputeDepAxisStates(
            iIndex, iDep);
        var sNum = dictContext.fsComputeStepLabel(iDep);
        var sGlyph = "";
        if (dictContext.fbUpstreamStepIsL1Offending &&
            dictContext.fbUpstreamStepIsL1Offending(iIndex, iDep)) {
            var sHint = (dictContext.fsBlockerHintForStep &&
                dictContext.fsBlockerHintForStep(iIndex)) ||
                "Upstream outputs newer than this step; re-run to clear";
            sGlyph = " " + dictContext.fsBuildL1FailureGlyph(sHint);
        }
        return '<div class="dep-item">' +
            '<div class="dep-header"><span class="dep-label">' +
            sNum + ' ' + fnEscapeHtml(depStep.sName) + sGlyph +
            '</span></div>' +
            fsRenderDepAxisRow(
                "Step Status", tStates.sStepStatus, "", dictContext) +
            fsRenderDepAxisRow(
                "Up to date", tStates.sUpToDate, tStates.sReason,
                dictContext) +
            '</div>';
    }

    function fsRenderDepAxisRow(sLabel, sState, sDetail, dictContext) {
        var sBadgeState = fsVerificationStateClass(
            sState === "unknown" ? "" : sState);
        var sStateLabel = sState === "unknown" ? "—" :
            dictContext.fsVerificationStateLabel(sState);
        var sIcon = sState === "unknown" ? "" :
            dictContext.fsVerificationStateIcon(sState) + " ";
        var sHtml = '<div class="dep-axis-row">' +
            '<span class="dep-axis-label">' +
            fnEscapeHtml(sLabel) + '</span>' +
            '<span class="verification-badge state-' +
            sBadgeState + '">' + sIcon + sStateLabel +
            '</span></div>';
        if (sDetail && sState === "unknown") {
            /* A row with no verdict explains its dash in the hub's
               words; it is a note, not a warning. */
            sHtml += '<div class="dep-axis-note">' +
                fnEscapeHtml(sDetail) + '</div>';
        } else if (sDetail) {
            sHtml += '<div class="dep-axis-warning">' +
                '&#9888; ' + fnEscapeHtml(sDetail) + '</div>';
        }
        return sHtml;
    }

    function fsRenderVerificationRow(
        sLabel, sState, sApprover, iIndex, dictContext
    ) {
        /* The researcher's own row is not a click target: its badge
           is a button that opens the sign-off menu. The other rows
           expand. */
        var sClickClass = sApprover === "user" ? "" : " expandable";
        var sTriangle = "";
        var sLabelGlyph = "";
        if (sApprover === "unitTest") {
            var bExpanded = dictContext.setExpandedUnitTests.has(
                iIndex);
            sTriangle = '<span class="expand-triangle">' +
                (bExpanded ? "\u25BE" : "\u25B8") + '</span> ';
            sLabelGlyph = _fsUnitTestsWarningGlyph(iIndex, dictContext);
        }
        if (sApprover === "deps") {
            var bDepsExpanded = dictContext.setExpandedDeps.has(
                iIndex);
            sTriangle = '<span class="expand-triangle">' +
                (bDepsExpanded ? "\u25BE" : "\u25B8") + '</span> ';
        }
        var sStateClass = fsVerificationStateClass(sState);
        var sBadge = '<span class="verification-badge state-' +
            sStateClass + '">' +
            dictContext.fsVerificationStateIcon(sState) + ' ' +
            dictContext.fsVerificationStateLabel(sState) +
            '</span>';
        if (_fbStepAxisPassIsUnchecked(dictContext, iIndex, sApprover)) {
            sBadge = _fsBuildUncheckedBadge();
        }
        if (sApprover === "user") {
            sBadge = _fsBuildSignOffButton(sState, iIndex, dictContext);
        }
        return '<div class="verification-row' + sClickClass +
            '" data-step="' + iIndex +
            '" data-approver="' + sApprover + '">' +
            '<span class="verification-label">' +
            sTriangle + fnEscapeHtml(sLabel) + sLabelGlyph + '</span>' +
            sBadge + '</div>';
    }

    function _fsBuildSignOffButton(sState, iIndex, dictContext) {
        /* The researcher's sign-off, as a real button so it works from
           the keyboard and reads as a control. It opens a menu and
           changes nothing itself: a click used to step the sign-off
           through passed, failed and error, so undoing a sign-off took
           three saves and passed through two verdicts nobody meant.
           Its border is the plain button border, never orange, which
           on this page means "needs attention". */
        var sStateClass = fsVerificationStateClass(sState);
        return '<button type="button" class="verification-badge ' +
            'sign-off-button state-' + sStateClass +
            '" aria-haspopup="menu" data-step="' + iIndex + '">' +
            dictContext.fsVerificationStateIcon(sState) + ' ' +
            dictContext.fsVerificationStateLabel(sState) + '</button>';
    }

    function fsRenderGenerateButton(step, iIndex, dictContext) {
        if ((step.saDataCommands || []).length === 0) return "";
        if (dictContext.setGeneratingInFlight.has(iIndex)) {
            return '<button class="btn-generate-test" data-step="' +
                iIndex + '" id="btnGenTest' + iIndex +
                '" disabled>' +
                '<span class="spinner"></span> Building Tests' +
                '</button>';
        }
        var bDisabled = !dictContext.setStepsWithData.has(iIndex);
        var bHasExistingTests =
            (step.saTestCommands || []).length > 0;
        var sLabel;
        if (bDisabled) {
            sLabel = "No Data for Tests";
        } else if (bHasExistingTests) {
            sLabel = "Replace Tests";
        } else {
            sLabel = "Generate Tests";
        }
        return '<button class="btn-generate-test" data-step="' +
            iIndex + '"' +
            (bDisabled ? " disabled" : "") +
            ' id="btnGenTest' + iIndex + '">' +
            sLabel + '</button>';
    }

    function fsRenderTestSection(
        sLabel, listItems, iIndex, sType, dictContext
    ) {
        var sHtml = '<div class="test-section-label">' + sLabel +
            ' <button class="section-add test-add" data-step="' +
            iIndex + '" data-test-type="' + sType +
            '" title="Add">+</button></div>';
        if (!listItems || listItems.length === 0) return sHtml;
        for (var i = 0; i < listItems.length; i++) {
            var sCls = sType === "file" ?
                "test-file-item" : "test-command-item";
            sHtml += '<div class="' + sCls + '" data-step="' +
                iIndex + '" data-idx="' + i + '">' +
                '<span class="test-item-text">' +
                fnEscapeHtml(dictContext.fsResolveTemplate(
                    listItems[i],
                    dictContext.fdictBuildClientVariables())) +
                '</span>' +
                '<span class="test-item-actions">' +
                '<button class="btn-icon test-edit-cmd" ' +
                'data-step="' + iIndex + '" data-idx="' + i +
                '" title="Edit test file">&#9998;</button>' +
                '<button class="btn-icon test-delete-cmd" ' +
                'data-step="' + iIndex + '" data-idx="' + i +
                '" title="Delete test">&times;</button>' +
                '</span></div>';
        }
        return sHtml;
    }

    function _fsLastRunOutcome(step, iIndex, dictContext) {
        // This session's live status wins; otherwise the persisted
        // exit code speaks; stats recorded before outcomes were
        // kept yield no outcome claim at all.
        var sSession = dictContext.dictStepStatus[iIndex] || "";
        if (sSession === "running" || sSession === "queued"
            || sSession === "overBudget") {
            return "in progress";
        }
        if (sSession === "pass") return "succeeded";
        if (sSession === "fail") return "failed";
        var dictStats = step.dictRunStats || {};
        if (dictStats.iExitCode !== undefined) {
            return dictStats.iExitCode === 0 ? "succeeded" : "failed";
        }
        return "";
    }

    function fsRenderLastRunLine(step, iIndex, dictContext) {
        // The banner's run light went alarm-only (2026-07-17), so
        // this line is where a successful run's record lives:
        // outcome, finish stamp, and durations.
        // No guard for commandless steps here, deliberately: this is
        // reached only from _fsRenderLevelOneBody, and a declaration
        // step takes the "no requirements at this level" branch
        // instead, so its expanded body already makes no run claim.
        // A guard would be unreachable code implying otherwise.
        var dictStats = step.dictRunStats || {};
        var sOutcome = _fsLastRunOutcome(step, iIndex, dictContext);
        if (!sOutcome && dictStats.fWallClock === undefined) {
            return '<div class="step-last-run">Last run: ' +
                'never run on this machine</div>';
        }
        var listParts = [];
        if (sOutcome) listParts.push(sOutcome);
        if (dictStats.sFinishedUtc) {
            listParts.push("finished " + fsFormatIsoTimestamp(
                dictStats.sFinishedUtc));
        }
        if (dictStats.fWallClock !== undefined) {
            listParts.push("wall-clock " +
                fsFormatDuration(dictStats.fWallClock));
        }
        if (dictStats.fCpuTime !== undefined) {
            listParts.push("CPU " +
                fsFormatDuration(dictStats.fCpuTime));
        }
        return '<div class="step-last-run">Last run: ' +
            fnEscapeHtml(listParts.join(" \u00b7 ")) + '</div>';
    }

    function fsRenderDataMtime(iIndex, dictContext) {
        var sMtime = (
            dictContext.dictMaxDataMtimeByStep || {}
        )[String(iIndex)];
        if (!sMtime) return "";
        return '<div class="run-stats"><span class="run-stat">' +
            'Output data last modified: ' +
            fsFormatUnixTimestamp(sMtime) +
            '</span></div>';
    }

    function fsRenderPlotMtime(iIndex, dictContext) {
        var sMtime = (
            dictContext.dictMaxPlotMtimeByStep || {}
        )[String(iIndex)];
        if (!sMtime) return "";
        return '<div class="run-stats"><span class="run-stat">' +
            'Plot files last modified: ' +
            fsFormatUnixTimestamp(sMtime) +
            '</span></div>';
    }

    function fsRenderOutputMtime(iIndex, dictContext) {
        var sOutputMtime = dictContext.dictOutputMtimes[String(iIndex)];
        if (!sOutputMtime) return "";
        return '<div class="run-stats"><span class="run-stat">' +
            'Outputs modified: ' +
            fsFormatUnixTimestamp(sOutputMtime) +
            '</span></div>';
    }

    function fsFormatDuration(fSeconds) {
        if (fSeconds < 60) return fSeconds.toFixed(1) + "s";
        var iMinutes = Math.floor(fSeconds / 60);
        var fRemainder = (fSeconds % 60).toFixed(0);
        if (iMinutes < 60) return iMinutes + "m " + fRemainder + "s";
        var iHours = Math.floor(iMinutes / 60);
        iMinutes = iMinutes % 60;
        return iHours + "h " + iMinutes + "m";
    }

    function fsFormatIsoTimestamp(sIso) {
        // "2026-07-17T14:02:09Z" -> "2026-07-17 14:02 UTC";
        // an unparseable stamp passes through verbatim.
        var d = new Date(sIso);
        if (isNaN(d.getTime())) return sIso;
        return fsFormatUnixTimestamp(String(
            Math.floor(d.getTime() / 1000)));
    }

    function fsFormatUnixTimestamp(sEpoch) {
        var d = new Date(parseInt(sEpoch, 10) * 1000);
        var sPad = function (i) {
            return String(i).padStart(2, "0");
        };
        return d.getUTCFullYear() + "-" +
            sPad(d.getUTCMonth() + 1) + "-" +
            sPad(d.getUTCDate()) + " " +
            sPad(d.getUTCHours()) + ":" +
            sPad(d.getUTCMinutes()) + " UTC";
    }

    function fsRenderVerificationTimestamp(sLabel, sTimestamp) {
        return '<div class="verification-timestamp">' +
            fnEscapeHtml(sLabel) + ": " +
            fnEscapeHtml(sTimestamp || "\u2014") + '</div>';
    }

    function fsRenderSectionLabel(sLabel, iStepIdx, sArrayKey) {
        return '<div class="detail-label">' +
            '<span>' + sLabel + '</span>' +
            '<button class="section-add" data-step="' + iStepIdx +
            '" data-array="' + sArrayKey +
            '" title="Add item">+</button>' +
            '</div>';
    }

    function fsRenderReadOnlySectionLabel(sLabel) {
        return '<div class="detail-label"><span>' +
            fnEscapeHtml(sLabel) + '</span></div>';
    }

    function fsRenderTrackedFileItem(
        sRaw, dictVars, sArrayKey, iStepIdx, iItemIdx,
        sWorkdir, dictContext
    ) {
        var sResolved = dictContext.fsResolveTemplate(sRaw, dictVars);
        var sHtml = '<div class="detail-item tracked-file" ' +
            'data-step="' + iStepIdx +
            '" data-array="' + sArrayKey +
            '" data-idx="' + iItemIdx +
            '" data-raw="' + fnEscapeHtml(sRaw) +
            '" data-resolved="' + fnEscapeHtml(sResolved) +
            '" data-workdir="' + fnEscapeHtml(sWorkdir || "") + '">';
        sHtml += _fsBuildTrackedFileBadgeRow(
            sResolved, sArrayKey, "");
        var sDisplayPath = dictContext.fsShortenPath(
            sResolved, sWorkdir);
        sHtml += '<div class="detail-text" title="' +
            fnEscapeHtml(sResolved) + '">' +
            fnEscapeHtml(sDisplayPath) + '</div>';
        sHtml += _fsBuildRowOverflowButton(
            iStepIdx, sArrayKey, iItemIdx, sResolved);
        sHtml += '</div>';
        return sHtml;
    }

    function _fsBuildRowOverflowButton(
        iStepIdx, sArrayKey, iItemIdx, sResolved
    ) {
        return '<button type="button" class="row-overflow-btn" ' +
            'aria-label="More actions" title="More actions" ' +
            'data-resolved="' + fnEscapeHtml(sResolved) +
            '" data-step="' + iStepIdx +
            '" data-array="' + fnEscapeHtml(sArrayKey) +
            '" data-idx="' + iItemIdx +
            '">⋯</button>';
    }

    function _fsBuildTrackedFileBadgeRow(
        sResolved, sArrayKey, sWorkdir
    ) {
        if (typeof VaibifyGitBadges === "undefined") return "";
        var dictTriple = VaibifyGitBadges.fdictGetBadgesForFile(
            sResolved, sWorkdir || ""
        );
        var aRemoteKeys = _DICT_CATEGORY_TO_REMOTE_KEYS[sArrayKey]
            || ["sGithub", "sZenodo"];
        return VaibifyGitBadges.fsRenderBadgeRow(
            dictTriple, aRemoteKeys);
    }

    /* Input Data: raw files a step consumes that no step produces.
       Entries are repo-relative, so rows resolve against the project
       repo root, never the step directory. The section renders even
       when empty so the + button and the explicit "No input data
       needed" declaration are always reachable — an undeclared step
       (no files listed, box unchecked) cannot reach PROOF Level 1. */
    function fsRenderInputDataSection(
        step, iIndex, dictVars, dictContext
    ) {
        var sHtml = fsRenderSectionLabel(
            "Input Data", iIndex, "saInputDataFiles"
        );
        var listInputs = step.saInputDataFiles || [];
        listInputs.forEach(function (sFile, iFileIdx) {
            sHtml += fsRenderTrackedFileItem(
                sFile, dictVars, "saInputDataFiles", iIndex,
                iFileIdx, dictContext.sProjectRepoPath || "",
                dictContext
            );
        });
        if (listInputs.length === 0) {
            sHtml += fsRenderNoInputDataRow(step, iIndex);
        }
        return sHtml;
    }

    function fsRenderNoInputDataRow(step, iIndex) {
        var bDeclaredNone = step.bNoInputData === true;
        var sHtml = '<div class="detail-label plot-only-row">' +
            '<label class="plot-only-toggle" title="Check to declare' +
            ' explicitly that this step consumes no raw input data.' +
            ' A step reaches Level 1 only when it lists input files' +
            ' or carries this declaration.">' +
            '<input type="checkbox" class="no-input-data-checkbox"' +
            ' data-step="' + iIndex + '"' +
            (bDeclaredNone ? " checked" : "") + '>' +
            ' No input data needed</label></div>';
        if (!bDeclaredNone) {
            sHtml += '<div class="detail-note input-undeclared-note">' +
                '<span class="input-undeclared-glyph" ' +
                'title="This step cannot reach Level 1 until its ' +
                'input contract is declared">⚠</span> ' +
                'Input data undeclared &mdash; list the raw files this ' +
                'step reads, or check the box above.</div>';
        }
        return sHtml;
    }

    function fsRenderTrackedFileSection(
        sLabel, sArrayKey, listFiles, iStepIdx, dictVars,
        sWorkdir, dictContext
    ) {
        if (!listFiles || listFiles.length === 0) return "";
        var sHtml = fsRenderReadOnlySectionLabel(sLabel);
        listFiles.forEach(function (sFile, iFileIdx) {
            sHtml += fsRenderTrackedFileItem(
                sFile, dictVars, sArrayKey, iStepIdx, iFileIdx,
                sWorkdir, dictContext
            );
        });
        return sHtml;
    }

    function fbIsInvalidOutputPath(sRaw, sResolved, sWorkdir) {
        if (!sResolved || sResolved.length === 0) return true;
        if (sRaw.includes("{")) return false;
        if (sResolved.startsWith("/")) return false;
        if (sWorkdir) return false;
        return true;
    }

    function fsRenderDetailItem(
        sRaw, dictVars, sType, sArrayKey, iStepIdx, iItemIdx,
        sWorkdir, dictContext
    ) {
        var sResolved = dictContext.fsResolveTemplate(sRaw, dictVars);
        if (sType === "output" && sWorkdir &&
            !sResolved.startsWith("/")) {
            sResolved = dictContext.fsJoinPath(sWorkdir, sResolved);
        }
        var sFileClass = "";
        var bInvalid = false;
        if (sType === "output") {
            if (fbIsInvalidOutputPath(sRaw, sResolved, sWorkdir)) {
                sFileClass = " file-invalid";
                bInvalid = true;
            }
        }

        var sHtml = '<div class="detail-item ' + sType +
            '" data-step="' + iStepIdx +
            '" data-array="' + sArrayKey +
            '" data-idx="' + iItemIdx +
            '" data-raw="' + fnEscapeHtml(sRaw) +
            '" data-resolved="' + fnEscapeHtml(sResolved) +
            '" data-workdir="' + fnEscapeHtml(sWorkdir || "") + '">';

        if (sType === "output" && !bInvalid) {
            sFileClass = " " + dictContext.fsInitialFileStatusClass(
                iStepIdx, sArrayKey, sRaw
            );
        }
        if (sType === "output" && !bInvalid &&
            (sArrayKey === "saOutputDataFiles" ||
                sArrayKey === "saPlotFiles") &&
            dictContext.fbFileIsL1Offending &&
            dictContext.fbFileIsL1Offending(iStepIdx, sRaw)) {
            var sFileHint = (dictContext.fsBlockerHintForFile &&
                dictContext.fsBlockerHintForFile(iStepIdx, sRaw)) ||
                "Blocking L1: re-run step to clear";
            sHtml += dictContext.fsBuildFileMarkGlyph
                ? dictContext.fsBuildFileMarkGlyph(
                    iStepIdx, sRaw, sFileHint)
                : dictContext.fsBuildL1FailureGlyph(sFileHint);
        }
        if ((sArrayKey === "saPlotFiles" ||
            sArrayKey === "saOutputDataFiles") && !bInvalid) {
            sHtml += _fsBuildTrackedFileBadgeRow(
                sResolved, sArrayKey, sWorkdir);
        }
        var sDisplayPath = dictContext.fsShortenPath(
            sResolved, sWorkdir);
        if (bInvalid) {
            sHtml += '<div class="detail-text file-invalid' +
                '" title="Output path is not absolute">' +
                '<em>' + fnEscapeHtml(sResolved) + '</em></div>';
        } else {
            sHtml += '<div class="detail-text' + sFileClass +
                '" title="' + fnEscapeHtml(sResolved) + '">' +
                fnEscapeHtml(sDisplayPath) + '</div>';
        }

        sHtml += _fsBuildRowOverflowButton(
            iStepIdx, sArrayKey, iItemIdx, sResolved);

        sHtml += '</div>';
        return sHtml;
    }

    function fsRenderPlotStandardButtons(iStepIndex) {
        return '<div class="plot-standard-button-row">' +
            '<button class="btn btn-make-standard" ' +
            'data-step="' + iStepIndex +
            '">Make Standard</button>' +
            '<button class="btn btn-compare-standard" ' +
            'data-step="' + iStepIndex +
            '">Compare to Standard</button></div>';
    }

    function fsRenderDiscoveredOutputs(iIndex, dictContext) {
        var dictDisc = dictContext.dictDiscoveredOutputs[iIndex];
        if (!dictDisc) return "";
        var listDiscovered = dictDisc.listDiscovered || [];
        if (listDiscovered.length === 0) return "";
        var iTotal = (typeof dictDisc.iTotalDiscovered === "number") ?
            dictDisc.iTotalDiscovered : listDiscovered.length;
        var sHtml = '<div class="detail-label discovered-label">' +
            'Discovered Outputs</div>';
        for (var i = 0; i < listDiscovered.length; i++) {
            var sFile = listDiscovered[i].sFilePath;
            sHtml += '<div class="discovered-item" data-step="' +
                iIndex + '" data-file="' +
                fnEscapeHtml(sFile) + '">' +
                '<span class="discovered-file">[+] ' +
                fnEscapeHtml(sFile) + '</span>' +
                '<button class="btn-discovered" ' +
                'data-target="saOutputDataFiles">Add as data</button>' +
                '<button class="btn-discovered" ' +
                'data-target="saPlotFiles">Add as plot</button>' +
                '</div>';
        }
        if (iTotal > listDiscovered.length) {
            sHtml += '<div class="discovered-summary">' +
                'Showing ' + listDiscovered.length + ' of ' + iTotal +
                '. To see them all, raise iDiscoveryMaxDepth on this ' +
                'step or add a glob to saOutputDataFiles / saPlotFiles.' +
                '</div>';
        }
        return sHtml;
    }

    /* --- AI Declaration step kind ---
       A step with sStepKind === "ai-declaration" holds a markdown
       file path under sDeclarationFile and only an sUser attestation
       badge — no data/test/plot commands. The renderer below is the
       complete body for the expanded step detail; the standard step
       header (number, name, status dot) is unchanged. */

    function fsRenderGhostAiDeclarationRow() {
        // The step list is the AI Declaration's ONLY home (2026-08-27
        // ruling — the Project-block row double-counted it). When the
        // step is missing, this ghost row is where the requirement
        // surfaces and where the add action lives; deleting it would
        // leave a project with no way to create the step from the UI.
        return '<div class="ghost-ai-declaration-row">' +
            '<span class="ghost-ai-declaration-label">' +
            'AI Declaration step — required for Level 2, ' +
            'not yet added</span>' +
            '<button class="btn btn-add-ai-declaration-step" ' +
            'type="button">Add AI declaration step</button></div>';
    }

    function fsRenderAiDeclarationBody(step, iIndex, dictContext) {
        var sFilePath = (step.sDeclarationFile || "").trim();
        var sHtml = '<div class="ai-declaration-block" ' +
            'data-step="' + iIndex + '">';
        sHtml += '<div class="detail-label">' +
            'AI Usage Declaration</div>';
        sHtml += fsRenderAiDeclarationFileSlot(sFilePath, iIndex);
        sHtml += fsRenderAiDeclarationAttestation(
            step, iIndex, dictContext);
        sHtml += '</div>';
        return sHtml;
    }

    function _fbDeclarationFileIsTracked(sFilePath) {
        // Tracked states (clean, modified, staged) offer removal;
        // untracked, no repo, or badges not yet loaded hide it —
        // there is nothing in git to remove.
        //
        // Reads sGitState, NOT sGithub. It read sGithub until
        // 2026-08-25, when that key stopped being local git truth and
        // became agreement with the published copy — at which point
        // this gate would have offered "Remove from repo" based on
        // whether a remote verify had matched, and hidden it for a
        // tracked file that simply had not been pushed. The question
        // here is genuinely local: does git hold this file.
        if (typeof VaibifyGitBadges === "undefined") return false;
        var dictBadges = VaibifyGitBadges.fdictGetBadgesForFile(
            sFilePath, "");
        var sState = (dictBadges && dictBadges.sGitState) || "";
        return sState === "synced" || sState === "dirty" ||
            sState === "drifted";
    }

    function _fsBuildDeclarationGitButtons(sFilePath, iIndex) {
        // Both actions coexist (researcher ruling 2026-07-02): an
        // updated declaration needs recommitting even while tracked,
        // so commit is always offered (pale blue, routine) and
        // removal appears once git tracks the file (orange, danger).
        var sHtml = ' <button class="btn btn-ai-declaration-commit" ' +
            'data-step="' + iIndex + '" ' +
            'data-file="' + fnEscapeHtml(sFilePath) + '" ' +
            'type="button" ' +
            'title="The declaration is a canonical file: it ' +
            'must be committed and pushed to count as ' +
            'published. This checks the repo and offers to ' +
            'commit just this file.">' +
            'Commit to repo&#8230;</button>';
        if (_fbDeclarationFileIsTracked(sFilePath)) {
            sHtml += ' <button class="btn btn-ai-declaration-untrack" ' +
                'data-step="' + iIndex + '" ' +
                'data-file="' + fnEscapeHtml(sFilePath) + '" ' +
                'type="button" ' +
                'title="Removes the declaration from git tracking — ' +
                'the file stays on disk, but it no longer counts ' +
                'as published.">' +
                'Remove from repo&#8230;</button>';
        }
        return sHtml;
    }

    function fsRenderAiDeclarationFileSlot(sFilePath, iIndex) {
        // Which buttons belong here depends on whether the file
        // EXISTS, and only the server can answer that. The slot is
        // filled by _fnFillDeclarationFileSlot once the answer is in;
        // a failed preview is never read as "absent", because a
        // stopped container fails a preview exactly as a missing
        // file does, and only "absent" may offer Generate.
        return '<div class="ai-declaration-file-slot" ' +
            'data-step="' + iIndex + '" ' +
            'data-file="' + fnEscapeHtml(sFilePath) + '">' +
            'Checking the declaration file&#8230;</div>';
    }

    function _fsRenderDeclarationChooseButton(iIndex, sLabel) {
        return ' <button class="btn btn-ai-declaration-choose" ' +
            'data-step="' + iIndex + '" type="button">' +
            sLabel + '</button>';
    }

    function _fsRenderDeclarationGenerateButton(iIndex, sPath) {
        return '<button class="btn btn-primary ' +
            'btn-ai-declaration-generate" ' +
            'data-step="' + iIndex + '" ' +
            'data-file="' + fnEscapeHtml(sPath) + '" type="button">' +
            'Generate template (' + fnEscapeHtml(sPath) + ')</button>';
    }

    function _fsRenderAttachedPresentFile(sFilePath, iIndex) {
        return '<div class="ai-declaration-file" ' +
            'data-step="' + iIndex + '">' +
            '<span class="ai-declaration-label">File:</span> ' +
            '<code>' + fnEscapeHtml(sFilePath) + '</code>' +
            _fsRenderDeclarationChooseButton(
                iIndex, "Choose different file") +
            _fsBuildDeclarationGitButtons(sFilePath, iIndex) +
            '</div>' +
            fsRenderAiDeclarationViewer(sFilePath, iIndex);
    }

    function _fsRenderAttachedAbsentFile(sFilePath, iIndex) {
        return '<div class="ai-declaration-empty" ' +
            'data-step="' + iIndex + '">' +
            '<div class="ai-declaration-empty-message">' +
            '<code>' + fnEscapeHtml(sFilePath) + '</code> does not ' +
            'exist in the project repository.</div>' +
            _fsRenderDeclarationGenerateButton(iIndex, sFilePath) +
            _fsRenderDeclarationChooseButton(
                iIndex, "Choose existing file") +
            '</div>';
    }

    function _fsRenderUnattachedFile(dictState, iIndex) {
        // Nothing is attached; the server answered about the default
        // path. Generate only where nothing is there to overwrite.
        var sDefault = dictState.sRelativePath;
        var sHtml = '<div class="ai-declaration-empty" ' +
            'data-step="' + iIndex + '">' +
            '<div class="ai-declaration-empty-message">' +
            'No declaration file is set for this step.</div>';
        if (dictState.sFileState === "absent") {
            sHtml += _fsRenderDeclarationGenerateButton(
                iIndex, sDefault);
        } else {
            sHtml += '<button class="btn btn-primary ' +
                'btn-ai-declaration-attach" ' +
                'data-step="' + iIndex + '" ' +
                'data-file="' + fnEscapeHtml(sDefault) + '" ' +
                'type="button">Use ' + fnEscapeHtml(sDefault) +
                '</button>';
        }
        return sHtml + _fsRenderDeclarationChooseButton(
            iIndex, "Choose existing file") + '</div>';
    }

    function fsRenderAiDeclarationFileRow(sFilePath, iIndex, dictState) {
        if (!sFilePath) return _fsRenderUnattachedFile(dictState, iIndex);
        if (dictState.sFileState === "present") {
            return _fsRenderAttachedPresentFile(sFilePath, iIndex);
        }
        return _fsRenderAttachedAbsentFile(sFilePath, iIndex);
    }

    function _fnRenderDeclarationUncheckable(elSlot, sReason) {
        // Neither Generate nor Choose: both act on a repository that
        // could not be read, and "could not check" is not "absent".
        elSlot.textContent = "";
        var elMessage = document.createElement("div");
        elMessage.className = "ai-declaration-unknown";
        elSlot.appendChild(elMessage);
        VaibifyDiagnosis.fnRenderFailureInline(
            elMessage, "Could not check the declaration file. ",
            {dictDetail: {sMessage: sReason ||
                "The server did not say why."}});
    }

    function _fnFillDeclarationFileSlot(elSlot) {
        var sContainerId = VaibifyApp.fsGetContainerId();
        if (!sContainerId) return;
        var sFilePath = elSlot.dataset.file || "";
        var iIndex = parseInt(elSlot.dataset.step, 10);
        var sUrl = "/api/workflow/" + encodeURIComponent(sContainerId) +
            "/ai-declaration/file-state";
        if (sFilePath) {
            sUrl += "?sRelativePath=" + encodeURIComponent(sFilePath);
        }
        VaibifyApi.fdictGet(sUrl).then(function (dictState) {
            if (dictState.sFileState === "unknown") {
                _fnRenderDeclarationUncheckable(
                    elSlot, dictState.sReason);
                return;
            }
            /* Held while a pointer is down: this answer once landed
               between the mousedown and the mouseup of a sign-off
               click, replaced the row, and the click was lost. */
            VaibifyUtilities.fnRenderWhenNoPointerIsDown(function () {
                elSlot.innerHTML = fsRenderAiDeclarationFileRow(
                    sFilePath, iIndex, dictState);
                _fnFillDeclarationPreviewShells(elSlot);
            });
        }).catch(function (error) {
            _fnRenderDeclarationUncheckable(
                elSlot, VaibifyDiagnosis.fsExplainError(error));
        });
    }

    function fsRenderAiDeclarationViewer(sFilePath, iIndex) {
        if (!sFilePath) return "";
        return '<div class="ai-declaration-viewer" ' +
            'data-step="' + iIndex + '" ' +
            'data-file="' + fnEscapeHtml(sFilePath) + '">' +
            '<pre class="ai-declaration-preview" ' +
            'data-file="' + fnEscapeHtml(sFilePath) + '">' +
            'Loading declaration preview…</pre>' +
            ' <button class="btn btn-ai-declaration-open" ' +
            'data-step="' + iIndex + '" ' +
            'data-file="' + fnEscapeHtml(sFilePath) + '" ' +
            'type="button">Open in viewer</button>' +
            '</div>';
    }

    var _I_DECLARATION_PREVIEW_LINES = 8;

    function fnFillAiDeclarationPreviews() {
        // Async fill of the file slots fsRenderAiDeclarationFileSlot
        // rendered; a slot whose file is present then renders its
        // preview shell and fills it. Each slot is filled once per
        // render of its card; re-renders (hash change) produce a
        // fresh slot and a fresh question, so the buttons and the
        // preview track the file's real state.
        var listSlots = document.querySelectorAll(
            ".ai-declaration-file-slot");
        for (var i = 0; i < listSlots.length; i++) {
            if (listSlots[i].dataset.bFilled === "1") continue;
            listSlots[i].dataset.bFilled = "1";
            _fnFillDeclarationFileSlot(listSlots[i]);
        }
    }

    function fnRefreshAiDeclarationFileSlots() {
        // A generate or attach can leave the step's own fields as they
        // were (the template written at the path already attached), so
        // the card does not re-render; its slot must ask again.
        var listSlots = document.querySelectorAll(
            ".ai-declaration-file-slot");
        for (var i = 0; i < listSlots.length; i++) {
            listSlots[i].dataset.bFilled = "";
        }
        fnFillAiDeclarationPreviews();
    }

    function _fnFillDeclarationPreviewShells(elSlot) {
        var listShells = elSlot.querySelectorAll(
            ".ai-declaration-preview[data-file]");
        for (var i = 0; i < listShells.length; i++) {
            if (listShells[i].dataset.bFilled === "1") continue;
            listShells[i].dataset.bFilled = "1";
            _fnFetchDeclarationPreview(listShells[i]);
        }
    }

    function _fnFetchDeclarationPreview(elShell) {
        var sContainerId = VaibifyApp.fsGetContainerId();
        if (!sContainerId) return;
        var sFilePath = elShell.dataset.file.replace(/^\/+/, "");
        var sRepoRoot = VaibifyApp.fdictBuildClientVariables()
            .sRepoRoot || "";
        var sUrl = "/api/figure/" + sContainerId + "/" + sFilePath +
            "?sWorkdir=" + encodeURIComponent(sRepoRoot);
        VaibifyApi.fsGetText(sUrl).then(function (sText) {
            // textContent assignment never parses HTML, so the file
            // body cannot inject markup into the dashboard. Held while
            // a pointer is down: the preview growing by eight lines
            // moves the sign-off row out from under a press.
            VaibifyUtilities.fnRenderWhenNoPointerIsDown(function () {
                elShell.textContent = _fsTruncateToLines(
                    sText, _I_DECLARATION_PREVIEW_LINES);
            });
        }).catch(function () {
            elShell.textContent =
                "Declaration file could not be read.";
        });
    }

    function _fsTruncateToLines(sText, iMaxLines) {
        var listLines = (sText || "").split("\n");
        if (listLines.length <= iMaxLines) return sText;
        return listLines.slice(0, iMaxLines).join("\n") + "\n…";
    }

    function fsRenderAiDeclarationAttestation(
        step, iIndex, dictContext
    ) {
        var dictVerify = dictContext.fdictGetVerification(step);
        var sUserState = dictVerify.sUser || "untested";
        var sHtml = '<div class="verification-block ' +
            'ai-declaration-attestation" data-step="' +
            iIndex + '">';
        sHtml += fsRenderVerificationRow(
            dictContext.sUserName, sUserState, "user", iIndex,
            dictContext
        );
        sHtml += '<div class="timestamp-field">' +
            fsRenderVerificationTimestamp(
                "Last updated", dictVerify.sLastUserUpdate) +
            '</div>';
        sHtml += _fsRenderDeclarationFreshness(
            dictContext.dictAiDeclarationFreshness);
        sHtml += '</div>';
        return sHtml;
    }

    var _DICT_DECLARATION_FRESHNESS_LINES = {
        "stale": {sClass: "ai-declaration-freshness-stale",
            sPrefix: "\u26A0 "},
        "unknown": {sClass: "ai-declaration-freshness-unknown",
            sPrefix: "Could not check: "},
        "untracked": {sClass: "ai-declaration-freshness-untracked",
            sPrefix: ""},
    };

    function _fsRenderDeclarationFreshness(dictFreshness) {
        // Renders the server's verdict and the server's sentence; a
        // fresh or unsigned declaration needs no line.
        var dictLine = _DICT_DECLARATION_FRESHNESS_LINES[
            (dictFreshness || {}).sVerdict];
        if (!dictLine || !dictFreshness.sMessage) return "";
        return '<div class="ai-declaration-freshness ' +
            dictLine.sClass + '">' +
            fnEscapeHtml(dictLine.sPrefix + dictFreshness.sMessage) +
            '</div>';
    }

    return {
        fsRenderStepItem: fsRenderStepItem,
        fsRenderOutputContextNote: fsRenderOutputContextNote,
        fsBuildLevelStrip: fsBuildLevelStrip,
        fsRenderStepColumnHeader: fsRenderStepColumnHeader,
        fsRenderEmptyStepListNotice: fsRenderEmptyStepListNotice,
        fsRenderDetailItem: fsRenderDetailItem,
        fsRenderVerificationBlock: fsRenderVerificationBlock,
        fsRenderRunStepButton: fsRenderRunStepButton,
        fsRenderLastRunLine: fsRenderLastRunLine,
        fsBuildLevelRequirementsListHtml:
            fsBuildLevelRequirementsListHtml,
        fsRenderOutputMtime: fsRenderOutputMtime,
        fsRenderDataMtime: fsRenderDataMtime,
        fsRenderPlotMtime: fsRenderPlotMtime,
        fsRenderSectionLabel: fsRenderSectionLabel,
        fsRenderPlotStandardButtons: fsRenderPlotStandardButtons,
        fsRenderDiscoveredOutputs: fsRenderDiscoveredOutputs,
        fsRenderTestSection: fsRenderTestSection,
        fsRenderGenerateButton: fsRenderGenerateButton,
        fsFormatDuration: fsFormatDuration,
        fsFormatUnixTimestamp: fsFormatUnixTimestamp,
        fsRenderAiDeclarationBody: fsRenderAiDeclarationBody,
        fsRenderGhostAiDeclarationRow: fsRenderGhostAiDeclarationRow,
        fnFillAiDeclarationPreviews: fnFillAiDeclarationPreviews,
        fnRefreshAiDeclarationFileSlots: fnRefreshAiDeclarationFileSlots,
    };
})();
