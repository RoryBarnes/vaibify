/* Vaibify — Project requirements block (VaibifyWorkflowRequirements)

   L1 is a per-step property; L2 ("Published") and L3 ("Reproducible")
   are project-wide gates. This module owns the "Project" block:
   an at-a-glance L1/L2/L3 banner plus two concern groups — Publication
   (GitHub / Zenodo / arXiv / AI Declaration) and Reproducibility
   (manifest, dependency lock, environment digest, Dockerfile,
   reproduce.sh, determinism, software binaries, rebuild attestation).

   Each requirement is a step-like expandable row: a status light on the
   banner and, when expanded, file rows with the relevant remote badges
   or the declared values, plus one plain-English "how to" line.

   Everything renders verbatim from the poll's
   ``dictWorkflowEnvelopeDetail`` (the four render sections plus the
   project-wide booleans bRebuildAttestationCurrent / bOverleafBound /
   bArxivConfigured / bAiModelsDeclared / bPersonalLayerDeclared /
   bProjectContextFileExists and the declared
   dictAiProvenance block for the Replay-axis AI section).
   bAiDeclarationAttested still rides the wire but no project-level
   row reads it: the AI Declaration is a step, and its state renders
   on the step's own row only (2026-08-27 ruling).
   A null remote-sync cache renders the hollow "never verified"
   light — never green (the dashboard-ground-truth honesty rule).

   This block lives in its own ``#projectBlock`` container and is
   rebuilt unconditionally on every render, so it never participates in
   the incremental step-hash memoization. If a future maintainer ever
   memoizes it, the requirement group/row expansion Sets
   (setExpandedRequirementGroups / setExpandedRequirementRows) MUST be
   folded into that signature. */

var VaibifyWorkflowRequirements = (function () {
    "use strict";

    var fnEscapeHtml = VaibifyUtilities.fnEscapeHtml;
    var fsBuildLevelCell = VaibifyUtilities.fsBuildLevelCell;
    var fsBuildAttainedFavicon =
        VaibifyUtilities.fsBuildAttainedFavicon;

    var _DICT_ENVELOPE_ARTIFACT_LABELS = {
        manifest: "Manifest (MANIFEST.sha256)",
        dependencyLock: "Dependency lock (requirements.lock)",
        environmentSnapshot: "Environment snapshot",
        dockerfile: "Dockerfile",
        reproduceScript: "Reproduce script (reproduce.sh)",
    };

    var _LIST_ENVELOPE_SYNC_SERVICES = [
        "github", "zenodo", "overleaf", "arxiv"];

    /* --- Shared status-mark vocabulary (honesty rule) --- */

    function _fsBuildEnvelopeMark(sState, sTooltip) {
        // Pass renders the theme-tinted vaibify check (its color
        // follows --highlight-color, which climbs with the PROOF
        // ladder); failures render warning glyphs; only "unknown"
        // keeps the hollow never-verified circle.
        if (sState === "green") {
            // The passing mark is the vaibify favicon — the same
            // "attained" glyph the step level cells use — not a bare
            // check character.
            return fsBuildAttainedFavicon("met", sTooltip);
        }
        if (sState === "red") {
            return '<span class="envelope-warn" title="' +
                fnEscapeHtml(sTooltip) + '">&#9888;</span>';
        }
        if (sState === "orange") {
            return '<span class="envelope-warn-orange" title="' +
                fnEscapeHtml(sTooltip) + '">&#9888;</span>';
        }
        return '<span class="envelope-light envelope-light-unknown"' +
            ' title="' + fnEscapeHtml(sTooltip) + '"></span>';
    }

    function _fsLightStateFromBoolean(bValue) {
        if (bValue === true) return "green";
        if (bValue === false) return "red";
        return "unknown";
    }

    function _fsSummaryStateFromCounts(iSatisfied, iTotal) {
        // The section mark mirrors the level-cell vocabulary: all
        // requirements met = check, none = red, some = orange.
        if (iSatisfied >= iTotal) return "green";
        if (iSatisfied === 0) return "red";
        return "orange";
    }

    /* --- Per-requirement status derivation --- */

    function _fsArtifactStateFromDetail(dictArtifact) {
        var bPresent = dictArtifact.bPresent === true;
        var bSatisfied = dictArtifact.bSatisfied === true;
        if (bSatisfied) return "green";
        if (bPresent) return "orange";
        return "red";
    }


    /* --- Remote check state (poll key dictRemoteChecks) ---
       The verify of a remote reaches the network, so it cannot run in
       the poll; the dashboard starts one per configured remote on
       project open and on reconnect, and the poll reports only where
       each has got to. A service this hub process never started a
       check for is ABSENT from the map, which is how an unconfigured
       remote avoids pulsing for an answer that is not coming. */

    var _S_CHECK_CHECKING = "checking";
    var _S_CHECK_UNCHECKABLE = "uncheckable";

    function _fdictCheckForService(dictChecks, sService) {
        return (dictChecks || {})[sService] || null;
    }

    function _fbCheckIsRunning(dictCheck) {
        return Boolean(dictCheck) &&
            dictCheck.sState === _S_CHECK_CHECKING;
    }

    function _fsDescribeCheck(dictCheck) {
        /* One line above the cached counts, and only when there is
           something to say. "Could not check" is deliberately not a
           divergence claim: nothing was compared, so the cached
           record stands and the light keeps whatever colour the last
           real verify earned. */
        if (!dictCheck) return "";
        if (dictCheck.sState === _S_CHECK_CHECKING) {
            return "Checking this remote now\u2026";
        }
        if (dictCheck.sState === _S_CHECK_UNCHECKABLE) {
            return "Could not check \u2014 " +
                (dictCheck.sReason || "no reason was reported") +
                ". Nothing below was compared just now; it is the " +
                "last completed verify.";
        }
        return "";
    }

    function _fsSyncRowState(dictSync) {
        // A null cache means the remote was never verified; the hollow
        // grey mark is the honest rendering — never a pass.
        if (!dictSync) return "unknown";
        if ((dictSync.iTotalFiles || 0) === 0) {
            // A verify that compared zero files demonstrated nothing:
            // "0 of 0 matching" must never render as attained
            // (vacuous-attainment rule). Legacy cache entries can
            // carry this shape; the backend now refuses to write it.
            return "unknown";
        }
        if ((dictSync.iDivergedCount || 0) > 0) {
            // Some files already match the remote → partial progress
            // (orange), not "nothing published" (red). Only a total
            // miss — nothing matching the remote — is red. Mirrors the
            // level-cell none/partial/attained vocabulary and the
            // group-summary rule; the L2 gate still needs a full match
            // (levelGates._fbCachedSyncStatusFullMatch), so orange
            // honestly denies attainment without erasing the progress.
            return (dictSync.iMatching || 0) > 0 ? "orange" : "red";
        }
        if (dictSync.bStale === true) return "orange";
        // Verified completely, but against an older definition of what
        // "published" covers — so files now in scope were never looked
        // at, and their silence is not agreement. Orange, not red: the
        // researcher has published nothing wrong, they just have no
        // evidence about the newly-covered files yet.
        if (dictSync.bScopeStale === true) return "orange";
        return "green";
    }

    function _fsDescribeSyncState(dictSync) {
        if (!dictSync) {
            return "Never verified — refresh remote status from the " +
                "Repos panel";
        }
        if ((dictSync.iTotalFiles || 0) === 0) {
            return "The last verification compared no files — " +
                "verify again" +
                (dictSync.sLastVerified
                    ? " · last attempted " + dictSync.sLastVerified
                    : "");
        }
        var sText = (dictSync.iMatching || 0) + " of " +
            (dictSync.iTotalFiles || 0) + " files matching";
        if ((dictSync.iDivergedCount || 0) > 0) {
            sText += ", " + dictSync.iDivergedCount + " diverged";
        }
        if (dictSync.bStale === true) {
            sText += " · stale — re-verify";
        }
        // Says WHY the count is not enough. Without it the row reads
        // "all files matching" beside an amber mark and an orange
        // badge on a file the count never included, which is the
        // shape a researcher reasonably reads as a bug.
        if (dictSync.bScopeStale === true) {
            sText += " · more files are covered now — verify again";
        }
        if (dictSync.sLastVerified) {
            sText += " · last verified " + dictSync.sLastVerified;
        }
        return sText;
    }

    /* --- Reused detail-row renderers (envelope marks) --- */

    function _fsRenderEnvelopeMarkHeader(listColumns) {
        var sMarks = "";
        for (var i = 0; i < listColumns.length; i++) {
            sMarks += '<span class="envelope-mark-slot ' +
                'envelope-mark-header" title="' +
                fnEscapeHtml(listColumns[i][1]) + '">' +
                listColumns[i][0] + '</span>';
        }
        return '<div class="envelope-row-header">' +
            '<span class="envelope-row-marks">' + sMarks +
            '</span></div>';
    }

    function _fsWrapEnvelopeMarkSlot(sMarkHtml) {
        return '<span class="envelope-mark-slot">' + sMarkHtml +
            '</span>';
    }

    function _fsVersionMarkState(dictBinary) {
        // Hollow means "never checked". Once a capture exists (a real
        // hash was recorded) but no version could be read, the
        // version-match requirement is checked-and-not-demonstrated —
        // that is a red, not an unknown.
        if (dictBinary.bVersionMatch === true) return "green";
        if (dictBinary.bVersionMatch === false) return "red";
        if (dictBinary.sCapturedSha256) return "red";
        return "unknown";
    }

    function _fsRenderEnvelopeBinaryRow(dictBinary) {
        return '<div class="envelope-binary-row">' +
            '<span class="envelope-binary-name">' +
            fnEscapeHtml(dictBinary.sBinaryPath || "") + '</span>' +
            '<span class="envelope-row-marks">' +
            _fsWrapEnvelopeMarkSlot(_fsBuildEnvelopeMark(
                _fsVersionMarkState(dictBinary),
                _fsDescribeVersionMatch(dictBinary))) +
            _fsWrapEnvelopeMarkSlot(_fsBuildEnvelopeMark(
                dictBinary.bHashCurrent === true ? "green" : "red",
                dictBinary.bHashCurrent === true
                    ? "Hash captured in the environment snapshot"
                    : "Hash not captured — use the 'Capture " +
                      "version + SHA' button below")) +
            '</span></div>';
    }

    function _fsDescribeVersionMatch(dictBinary) {
        var sVersions = "declared " +
            (dictBinary.sExpectedVersion || "none") + ", captured " +
            (dictBinary.sCapturedVersion || "none");
        if (dictBinary.bVersionMatch === true) {
            return "Version matches the declaration (" + sVersions +
                ")";
        }
        if (dictBinary.bVersionMatch === false) {
            return "Version differs from the declaration (" +
                sVersions + ") — fix the declaration or rebuild " +
                "the binary, then recapture";
        }
        if (dictBinary.sCapturedSha256) {
            return "Capture ran but the binary reported no readable " +
                "version (" + sVersions + ") — the version match " +
                "cannot be demonstrated. The hash still pins its " +
                "exact identity.";
        }
        return "Not captured yet (" + sVersions + ") — use the " +
            "'Capture version + SHA' button below";
    }



    function _fsStringifyEnvelopeValue(jsonValue) {
        if (jsonValue === null || jsonValue === undefined) return "—";
        if (typeof jsonValue === "object") {
            return JSON.stringify(jsonValue);
        }
        return String(jsonValue);
    }

    /* --- Requirement-row detail builders --- */

    // Only figure formats travel to a manuscript: the Overleaf and
    // arXiv rows must not list .npy / .json data files.
    // Deliberately divergent from VaibifyUtilities.fbIsFigureFile
    // (browser-viewable figures, no .eps): this list mirrors the
    // backend's manuscript-figure set _FROZENSET_OVERLEAF_EXTENSIONS
    // in vaibify/gui/syncDispatcher.py, which includes .eps because
    // LaTeX accepts it. Do not "fix" one to match the other.
    var _LIST_FIGURE_EXTENSIONS = [
        ".pdf", ".png", ".jpg", ".jpeg", ".eps", ".svg"];

    function _fbIsFigureFile(sPath) {
        var sLower = String(sPath || "").toLowerCase();
        for (var i = 0; i < _LIST_FIGURE_EXTENSIONS.length; i++) {
            if (sLower.slice(-_LIST_FIGURE_EXTENSIONS[i].length) ===
                    _LIST_FIGURE_EXTENSIONS[i]) {
                return true;
            }
        }
        return false;
    }

    /* --- Files grouped by disposition, within one remote ---
       The remote stays the OUTER grouping: the question a researcher
       brings to this block is "is my data published to Zenodo", so
       splitting one remote's answer across three disposition blocks
       would fragment it the way the L2/L3 scope split deliberately
       un-fragmented it. A file's disposition is also per-remote — the
       same file can be synced to GitHub and unknown to Zenodo — so
       there is no global bucket to sort into anyway.

       Order is by what the researcher must DO. The two groups nobody
       acts on come last and start closed, because they are the ones
       that grow: on a real project most files match, and a flat list
       made the researcher scroll past every one of them to find the
       four that did not. */

    var _LIST_FILE_DISPOSITIONS = [
        {sState: "drifted", sLabel: "Differs from the published copy",
         bOpenByDefault: true},
        {sState: "none", sLabel: "Not on the remote",
         bOpenByDefault: true},
        {sState: "unknown", sLabel: "Not checked yet",
         bOpenByDefault: true},
        {sState: "synced", sLabel: "Matching",
         bOpenByDefault: false},
        // Never a to-do: no verify compares these, so the researcher
        // has nothing to run. Closed, and labelled so the count is not
        // read as work.
        {sState: "not-compared", sLabel: "Not compared by vaibify",
         bOpenByDefault: false},
    ];

    // A cap, so one bad day cannot render ten thousand rows into a
    // string the block rebuilds on every change. The footer SAYS what
    // it is not showing -- a silent truncation reads as a complete
    // list, which is the same lie as a missing file.
    var _I_MAX_ROWS_PER_GROUP = 50;

    function _flistSelectRemoteFiles(sBadgeKey, listExcludePaths) {
        // Files this remote knows about. Manuscript remotes (Overleaf,
        // arXiv) list only figure files.
        var listFiles = VaibifyGitBadges.flistFilesForRemote(sBadgeKey);
        if (sBadgeKey === "sOverleaf" || sBadgeKey === "sArxiv") {
            listFiles = listFiles.filter(_fbIsFigureFile);
        }
        // The Published-copies rows are Level 2 rows, so the envelope
        // is not theirs to list: a researcher scanning them for why
        // their DATA is unpublished must not find reproduce.sh among
        // the answers. The excluded set comes from the backend, which
        // owns the partition; the Level 3 row lists these instead.
        if (listExcludePaths && listExcludePaths.length) {
            listFiles = listFiles.filter(function (sPath) {
                return listExcludePaths.indexOf(sPath) === -1;
            });
        }
        return listFiles;
    }

    function _fdictGroupFilesByDisposition(listFiles, sBadgeKey) {
        // Keyed by the badge vocabulary itself, so a state the badge
        // renderer knows and this list does not cannot vanish: an
        // unrecognized state lands in its own key and is reported by
        // the leftovers group rather than silently dropped.
        var dictGroups = {};
        listFiles.forEach(function (sPath) {
            var dictBadges = VaibifyGitBadges.fdictGetBadgesForFile(
                sPath, "") || {};
            var sState = dictBadges[sBadgeKey] || "unknown";
            (dictGroups[sState] = dictGroups[sState] || []).push(sPath);
        });
        return dictGroups;
    }

    function _fbFileGroupIsOpen(dictDisposition, sGroupKey, setToggled) {
        // The Set records a flip AWAY from the default, not the open
        // state itself: that way the defaults keep applying to groups
        // the researcher has never touched, including ones that did
        // not exist when they last looked.
        var bToggled = Boolean(setToggled) && setToggled.has(sGroupKey);
        return dictDisposition.bOpenByDefault !== bToggled;
    }

    function _fsRenderOneFileGroup(
        sBadgeKey, dictDisposition, listFiles, setToggled,
    ) {
        var sGroupKey = sBadgeKey + ":" + dictDisposition.sState;
        var bOpen = _fbFileGroupIsOpen(
            dictDisposition, sGroupKey, setToggled);
        var sHtml = '<div class="file-group">' +
            '<div class="file-group-header" data-file-group="' +
            fnEscapeHtml(sGroupKey) + '">' +
            _fsExpandTriangle(bOpen) +
            fnEscapeHtml(dictDisposition.sLabel) +
            ' <span class="file-group-count">' +
            listFiles.length + '</span></div>';
        if (!bOpen) return sHtml + '</div>';
        var listShown = listFiles.slice(0, _I_MAX_ROWS_PER_GROUP);
        for (var i = 0; i < listShown.length; i++) {
            sHtml += _fsRenderFileRowWithBadges(
                listShown[i], [sBadgeKey]);
        }
        if (listFiles.length > listShown.length) {
            sHtml += '<div class="file-group-truncated">Showing ' +
                listShown.length + ' of ' + listFiles.length +
                ' — open the Repos panel to see them all.</div>';
        }
        return sHtml + '</div>';
    }

    function _fsRenderRemoteFileRows(
        sBadgeKey, listExcludePaths, setToggled,
    ) {
        var listFiles = _flistSelectRemoteFiles(
            sBadgeKey, listExcludePaths);
        if (listFiles.length === 0) {
            return '<div class="envelope-empty-note">' +
                'No files tracked for this remote yet.</div>';
        }
        var dictGroups = _fdictGroupFilesByDisposition(
            listFiles, sBadgeKey);
        var sHtml = "";
        var setRendered = {};
        _LIST_FILE_DISPOSITIONS.forEach(function (dictDisposition) {
            setRendered[dictDisposition.sState] = true;
            var listGroup = dictGroups[dictDisposition.sState];
            if (!listGroup || listGroup.length === 0) return;
            sHtml += _fsRenderOneFileGroup(
                sBadgeKey, dictDisposition, listGroup, setToggled);
        });
        return sHtml + _fsRenderUnknownDispositions(
            dictGroups, setRendered, sBadgeKey, setToggled);
    }

    function _fsRenderUnknownDispositions(
        dictGroups, setRendered, sBadgeKey, setToggled,
    ) {
        // A badge state this list does not know about still has files
        // behind it. Rendering them under their own raw state name is
        // ugly and correct; dropping them would make the group counts
        // disagree with the row's own total, which is the shape that
        // reads as a bug in vaibify rather than a gap in this list.
        var sHtml = "";
        Object.keys(dictGroups).sort().forEach(function (sState) {
            if (setRendered[sState]) return;
            sHtml += _fsRenderOneFileGroup(
                sBadgeKey,
                {sState: sState, sLabel: sState, bOpenByDefault: true},
                dictGroups[sState], setToggled);
        });
        return sHtml;
    }

    function _fsRenderSyncRequirementDetail(dictSync, sBadgeKey,
                                            sHowto, sExtraHtml,
                                            listExcludePaths,
                                            dictCheck, setToggled) {
        var sCheck = _fsDescribeCheck(dictCheck);
        return '<div class="requirement-row-detail">' +
            (sCheck
                ? '<div class="requirement-row-check">' +
                  fnEscapeHtml(sCheck) + '</div>'
                : '') +
            '<div class="requirement-row-status">' +
            fnEscapeHtml(_fsDescribeSyncState(dictSync)) + '</div>' +
            _fsRenderRemoteFileRows(
                sBadgeKey, listExcludePaths, setToggled) +
            '<div class="requirement-row-howto">' +
            fnEscapeHtml(sHowto) + ' ' +
            '<a href="#" class="envelope-open-repos">' +
            'Open the Repos panel</a></div>' +
            (sExtraHtml || '') + '</div>';
    }

    function _fsRenderArtifactDetail(sKey, dictArtifact, sHowto,
                                     dictImageCurrency) {
        // Every artifact shows its repo location (with git/Zenodo
        // badges — these files are canonical), plain-English guidance,
        // and a direct action where one exists: envelope artifacts
        // regenerate on demand, reproduce.sh has its generator, the
        // manifest additionally offers a hash check, and the
        // Dockerfile can be composed from the image's own build chain.
        var sActions = _fsRenderImageCurrencyWarning(
            sKey, dictImageCurrency || {}) +
            '<div class="requirement-row-howto">' +
            fnEscapeHtml(sHowto) + '</div>';
        // The server's own sentence, verbatim: why a file kept at an
        // earlier vaibify's version still counts as current.
        if (dictArtifact.sNote) {
            sActions += '<div class="requirement-row-howto ' +
                'envelope-artifact-note">' +
                fnEscapeHtml(dictArtifact.sNote) + '</div>';
        }
        if (_SET_REGENERABLE_ARTIFACTS[sKey] === true) {
            sActions += _fsRenderRegenerateButton(dictImageCurrency || {});
        }
        if (sKey === "manifest") {
            sActions += _fsRenderActionButton(
                "verify-manifest", "",
                "Check files against manifest");
        }
        if (sKey === "dependencyLock") {
            sActions += _fsRenderActionButton(
                "verify-dependency-lock", "",
                "Check dependencies");
        }
        if (sKey === "reproduceScript") {
            sActions += _fsRenderActionButton(
                "generate-reproduce-script", "",
                "Generate reproduce.sh");
        }
        if (sKey === "dockerfile") {
            // The image is built from vaibify's own packaged
            // Dockerfiles, which are not in the researcher's repo, so
            // this row used to be red with nothing to click. The
            // action composes the real chain (base + enabled overlays,
            // in order) into one multi-stage file. It refuses to
            // overwrite a Dockerfile vaibify did not generate, so it
            // is safe to offer unconditionally.
            sActions += _fsRenderActionButton(
                "copy-image-dockerfile", "",
                "Copy image Dockerfile into repo");
        }
        return '<div class="requirement-row-detail">' +
            _fsRenderArtifactFileRow(sKey) +
            '<div class="requirement-row-howto detail-badge-scope">' +
            fnEscapeHtml(_S_BADGE_SCOPE_NOTE) + '</div>' +
            _fsRenderEnvelopeMarkHeader([
                ["F", "File — does this artifact exist in the " +
                    "project repository?"],
                ["R", "Requirement — does it satisfy its Level 3 " +
                    "check?"],
            ]) +
            '<div class="envelope-artifact-row">' +
            '<span class="envelope-artifact-name">' +
            fnEscapeHtml(_DICT_ENVELOPE_ARTIFACT_LABELS[sKey]) +
            '</span><span class="envelope-row-marks">' +
            _fsWrapEnvelopeMarkSlot(_fsBuildEnvelopeMark(
                _fsLightStateFromBoolean(
                    dictArtifact.bPresent === true),
                dictArtifact.bPresent === true
                    ? "File exists in the project repository"
                    : "File missing")) +
            _fsWrapEnvelopeMarkSlot(_fsBuildEnvelopeMark(
                _fsLightStateFromBoolean(
                    dictArtifact.bSatisfied === true),
                dictArtifact.bSatisfied === true
                    ? "Meets its Level 3 requirement"
                    : "Does not meet its Level 3 check yet — the " +
                      "guidance below says how to fix it")) +
            '</span></div>' + sActions + '</div>';
    }



    // The controls for the question: its answers as radios, in the
    // backend's words, with nothing chosen until the researcher
    // chooses. The profile an answer names is written by the server,
    // so the form sends the answer and nothing else.
    function _fsRenderDeterminismQuestionForm(dictQuestion, dictDetail) {
        var sName = "determinism-answer-" + dictQuestion.sKey;
        var sHtml = '<div class="determinism-form" ' +
            'data-question="' + fnEscapeHtml(dictQuestion.sKey) + '" ' +
            'data-answer-key="' +
            fnEscapeHtml(dictQuestion.sAnswerKey) + '">';
        (dictQuestion.listChoices || []).forEach(function (dictChoice) {
            sHtml += '<label class="determinism-form-row">' +
                '<input type="radio" name="' + fnEscapeHtml(sName) +
                '" class="determinism-answer" value="' +
                fnEscapeHtml(dictChoice.sAnswer) + '"' +
                (dictQuestion.sAnswer === dictChoice.sAnswer
                    ? ' checked' : '') +
                '> <strong>' + fnEscapeHtml(dictChoice.sLabel) +
                '</strong>' +
                (dictChoice.bRecommended
                    ? ' <em class="determinism-recommended">' +
                      'Recommended for most projects.</em>' : '') +
                '<div class="determinism-choice-description">' +
                fnEscapeHtml(dictChoice.sDescription || "") +
                '</div></label>';
        });
        return sHtml + _fsRenderDeterminismConsequence(
            dictQuestion, dictDetail) + _fsRenderActionButton(
            "declare-determinism", "", "Save this answer") + '</div>';
    }

    function _fsRenderDeterminismConsequence(dictQuestion, dictDetail) {
        /* What an answer does, said BEFORE saving: it changes how steps
           run, not what Level 3 requires, and changing it retires a
           current attestation -- named here when one is on file, so
           the researcher learns it from the form and not from a row
           that turned orange after the click. */
        var sHtml = '<div class="requirement-row-howto ' +
            'determinism-consequence">' +
            fnEscapeHtml(dictQuestion.sConsequence || "") + '</div>';
        if (dictQuestion.bAnswered &&
                dictDetail.bRebuildAttestationCurrent === true) {
            sHtml += '<div class="determinism-retires-attestation">' +
                "You have a current Level 3 attestation. Saving a " +
                "different answer retires it; the record is kept as " +
                "history.</div>";
        }
        return sHtml;
    }

    function _fsRenderDeterminismWhy(dictQuestion) {
        if (!dictQuestion.sWhy) return "";
        return '<details class="determinism-why">' +
            '<summary>Why does this matter?</summary>' +
            '<div class="requirement-row-howto">' +
            fnEscapeHtml(dictQuestion.sWhy) + '</div></details>';
    }

    function _fsRenderMathsLibraryEvidence(dictDetail) {
        /* Which maths library is underneath NumPy, read from the
           dependency lock: the profiles cover OpenBLAS and not Intel
           MKL, and the backend says which this project declares, with
           its own limits. Rendered verbatim rather than summarised
           into a claim the evidence does not support. */
        var dictMaths = dictDetail.dictMathsLibrary;
        if (!dictMaths || !dictMaths.sNote) return "";
        return '<div class="determinism-evidence">' +
            fnEscapeHtml(dictMaths.sNote) + '</div>' +
            (dictMaths.sUncoveredNote ?
                '<div class="determinism-evidence">' +
                fnEscapeHtml(dictMaths.sUncoveredNote) + '</div>' : "");
    }

    function _fsRenderDeterminismScanHint(dictDetail) {
        return '<div class="requirement-row-howto">Not sure? Scan the ' +
            'step scripts for things that would make a rerun differ — ' +
            'random seeds taken from the clock, or values read from ' +
            'the operating system\u2019s randomness source. A clean ' +
            'scan means none of those were found; it is not proof ' +
            'that the project is repeatable.</div>' +
            _fsRenderActionButton("scan-determinism", "",
                "Scan scripts for non-determinism") +
            _fsRenderDeterminismRecordedEntry(dictDetail);
    }

    function _fsRenderDeterminismRecordedEntry(dictDetail) {
        /* The raw entry, behind a disclosure and labelled as raw. It
           used to sit open in the middle of the row with the key
           names presented as if they were the vocabulary -- which is
           what made this section unreadable. Kept at all because a
           researcher publishing a project is entitled to see the
           exact bytes their declaration became. */
        var dictBlock = dictDetail.dictDeterminism;
        if (!dictBlock) return "";
        return '<details class="determinism-raw-disclosure">' +
            '<summary>What is stored in project.json</summary>' +
            '<div class="requirement-row-howto">Shown so you can see ' +
            'what was recorded, not so you edit it by hand. There is ' +
            'no separate rules file.</div>' +
            '<pre class="determinism-raw">' +
            fnEscapeHtml(JSON.stringify(dictBlock, null, 2)) +
            '</pre></details>';
    }


    /* Render-time context: the reason the row being rendered must
       wait, or "" when it need not. Set around ONE call --
       `dictRow.fsDetail()` in _fsRenderRequirementRow -- because the
       alternative is threading a parameter through every row's detail
       closure to reach the handful that draw a button, and every one
       of those closures would then carry a concern that is not its
       own. Renders here are synchronous, so the value cannot outlive
       the row it describes. */
    var _sBlockedActionReason = "";

    /* {sRowKey: sReason} from the poll's dictBlockedRows: every
       endgame row whose action is premature right now. Empty below
       Level 2, where a row's Level 2 actions are the remedy and must
       stay live -- the backend enforces that, and this map only ever
       echoes it. */
    var _dictBlockedRowReasons = {};

    function _fsRenderActionButton(
        sAction, sArg, sLabel, bDestructive, bCaution,
    ) {
        // A button that runs a project action in place (the
        // functionality that used to live only on the PROOF card).
        // bDestructive paints it red — the same signal
        // .container-menu-item.danger already uses — so an action that
        // discards work does not look like the one beside it that
        // records work. Both still confirm before acting; this is the
        // signal available BEFORE the click.
        // DISABLED, not merely dimmed. An action the ordering says
        // must wait is one whose effect the researcher would have to
        // undo -- publishing an unproven envelope into an immutable
        // Zenodo version is the standing example -- and a control
        // that looks unavailable and still fires is worse than one
        // that looks available. The reason rides the title, because a
        // greyed button with no explanation is a dead end
        // (researcher-requested, 2026-09-16).
        var bBlocked = Boolean(_sBlockedActionReason);
        return '<div class="requirement-row-actions">' +
            '<button type="button" class="btn wf-action-btn' +
            (bDestructive ? ' wf-action-danger' : '') +
            (bCaution ? ' wf-action-caution' : '') +
            (bBlocked ? ' wf-action-blocked' : '') + '" ' +
            (bBlocked ? 'disabled title="' +
                fnEscapeHtml(_sBlockedActionReason) + '" ' : '') +
            'data-wf-action="' + fnEscapeHtml(sAction) + '" ' +
            'data-wf-arg="' + fnEscapeHtml(sArg || "") + '">' +
            fnEscapeHtml(sLabel) + '</button></div>';
    }

    var S_SANDBOX_WARNING_TOOLTIP = "Not a permanent archive";

    function _fbIsSandboxDeposit(sPermanence) {
        /* The BACKEND classifies permanence, from the deposit record's
           own recorded instance. Re-deriving it here from the DOI
           string would make the frontend a second authority on a
           question that has one — and the string alone cannot answer
           it: a DOI that is not recognizably a sandbox DOI is not
           thereby a production one. "unknown" renders as today. */
        return sPermanence === "sandbox";
    }

    function _fsRenderPermanenceNote(sPermanence, sWhat, sAction) {
        /* The explanation and the offer, in the expanded detail.
           Sandbox and production are separate systems: nothing
           transfers, so "make permanent" can only mean depositing
           again on zenodo.org and recording the new DOI. Saying so
           here is what stops the button reading as "move my
           archive". */
        if (!_fbIsSandboxDeposit(sPermanence)) return "";
        return '<div class="permanence-warning">\u26a0 ' +
            fnEscapeHtml(
                sWhat + " is on Zenodo's SANDBOX, which mints test " +
                "DOIs and makes no preservation promise \u2014 " +
                "Zenodo may clear it at any time. Sandbox and " +
                "production are separate systems and nothing " +
                "transfers between them, so making this permanent " +
                "means depositing again on zenodo.org under a " +
                "production token and recording the new DOI. The " +
                "sandbox record stays where it is.") +
            '</div>' +
            _fsRenderActionButton(sAction, "", "Make Permanent",
                false, true);
    }

    function _fsRenderPlainDetail(sStatusText, sHowto) {
        return '<div class="requirement-row-detail">' +
            '<div class="requirement-row-status">' +
            fnEscapeHtml(sStatusText) + '</div>' +
            '<div class="requirement-row-howto">' +
            fnEscapeHtml(sHowto) + '</div></div>';
    }

    /* --- Row descriptors, grouped into the four envelope categories
       (Software / Artifacts / Determinism / Published copies) plus the
       Attestation section. --- */

    function _fsBasename(sPath) {
        var listParts = String(sPath || "").split("/");
        return listParts[listParts.length - 1] || String(sPath || "");
    }

    function _fsBinaryState(dictBinary) {
        var bVersion = dictBinary.bVersionMatch === true;
        var bHash = dictBinary.bHashCurrent === true;
        if (bVersion && bHash) return "green";
        if (bVersion || bHash) return "orange";
        return "red";
    }

    function _fdictNoBinariesRow(bWaived) {
        /* An empty list is not an answer, and this row used to render
           one as "?" forever while its guidance offered only "Add
           package…". The L3 gate accepts exactly two coherent states —
           a waiver, or a non-empty declaration — so a project with no
           binaries (most pure-Python ones) had no reachable way to
           satisfy it except declaring a package and deleting it, which
           set the waiver as a side effect nobody could guess. */
        if (bWaived) {
            return {
                sKey: "software-none", iLevel: 3,
                sTitle: "No standalone binaries (declared)",
                sState: "green",
                fsDetail: function () {
                    return _fsRenderPlainDetail(
                        "You have declared that this project calls " +
                        "no standalone scientific binaries, so there " +
                        "are no external versions or hashes to pin.",
                        "Adding a package below retracts the " +
                        "declaration automatically.");
                }};
        }
        return {
            sKey: "software-none", iLevel: 3,
            sTitle: "No declared binaries",
            sState: "unknown",
            fsDetail: function () {
                return '<div class="requirement-row-detail">' +
                    '<div class="requirement-row-howto">' +
                    fnEscapeHtml(
                        "Level 3 asks one question here, and an empty " +
                        "list does not answer it: does this project " +
                        "call standalone scientific binaries? If it " +
                        "does, add each one below and capture its " +
                        "version and hash. If it does not — a " +
                        "pure-Python project, say — declare that, and " +
                        "the row is satisfied.") +
                    '</div>' +
                    _fsRenderActionButton(
                        "declare-no-binaries", "",
                        "This project uses no standalone binaries") +
                    '</div>';
            }};
    }

    function _flistSoftwareRows(dictDetail) {
        var listBinaries = dictDetail.listBinaries || [];
        if (listBinaries.length === 0) {
            return [_fdictNoBinariesRow(
                dictDetail.bNoStandaloneBinaries === true)];
        }
        return listBinaries.map(function (dictBinary) {
            return {
                sKey: "binary:" + (dictBinary.sBinaryPath || ""),
                iLevel: 3,
                sTitle: _fsBasename(dictBinary.sBinaryPath),
                sState: _fsBinaryState(dictBinary),
                fsDetail: function () {
                    return '<div class="requirement-row-detail">' +
                        _fsRenderEnvelopeMarkHeader([
                            ["V", "Version matches the declaration?"],
                            ["H", "Hash captured in the snapshot?"],
                        ]) +
                        _fsRenderEnvelopeBinaryRow(dictBinary) +
                        '<div class="requirement-row-actions">' +
                        '<button type="button" ' +
                        'class="btn wf-action-btn" ' +
                        'data-wf-action="capture-binary" ' +
                        'data-wf-arg="' + fnEscapeHtml(
                            dictBinary.sBinaryPath || "") + '">' +
                        'Capture version + SHA</button> ' +
                        '<button type="button" ' +
                        'class="btn wf-action-btn wf-action-danger" ' +
                        'data-wf-action="remove-binary" ' +
                        'data-wf-arg="' + fnEscapeHtml(
                            dictBinary.sBinaryPath || "") + '">' +
                        'Remove package…</button></div></div>';
                }};
        });
    }

    function _flistArtifactRows(dictDetail) {
        var dictArtifacts = dictDetail.dictArtifacts || {};
        var dictImageCurrency = dictDetail.dictImageCurrency || {};
        return Object.keys(_DICT_ENVELOPE_ARTIFACT_LABELS).map(
            function (sKey) {
                return _fdictArtifactRow(
                    sKey, dictArtifacts[sKey] || {}, dictImageCurrency,
                    dictDetail);
            });
    }

    var _DICT_ARCHIVE_STATE_TITLES = {
        attained: "Environment archive",
        none: "Environment archive",
        running: "Environment archive (depositing)",
        unknown: "Environment archive",
        diverged: "Environment archive (does not match)",
        closed: "Environment archive (no longer possible)",
        "not-applicable": "Environment archive",
    };

    /* Backend row state -> this list's mark vocabulary. Four of the
       six already have a word here; the other two are why this map
       exists. The list's vocabulary has ONE red, and this row needs
       two that differ in SHAPE: `diverged` says the deposit on record
       failed a comparison and the researcher can fix it, `closed`
       says the image is gone and nothing can be. Folding both into
       "red" is what the browser lane caught — every Python test
       passed while the screen showed one mark for two opposite
       remedies. */
    var _DICT_ARCHIVE_STATE_MARKS = {
        attained: "green",
        none: "red",
        running: "running",
        unknown: "unknown",
        diverged: "diverged",
        closed: "closed",
    };

    function _fdictArchiveReasonByLevel(dictArchive, sState) {
        /* The reason this row is the colour it is -- the ACTUAL
           cause of the current state, not a list of things that
           could be wrong. Each state has exactly one thing to say:

           - unchecked: nothing was compared, and the envelope field
             that is missing is the whole answer;
           - not archived: no deposit exists, which is one fact;
           - mismatched: the deposit disagrees, and the FIRST
             difference is named with a count of any others rather
             than a paragraph -- the expanded row lists them all;
           - closed: the answer and the vanished image together, since
             either alone would misstate why nothing can be done.

           A tooltip that enumerated possibilities would make the
           researcher do the diagnosis vaibify has already done. */
        var listIssues = dictArchive.listIssues || [];
        var dictReasonByLevel = {
            2: dictArchive.bAnswered === true
                ? "you have answered this question"
                : "you have not answered this question yet",
        };
        if (sState === "unknown") {
            if (dictArchive.sUncheckedReason) {
                dictReasonByLevel[3] = dictArchive.sUncheckedReason;
            }
        } else if (sState === "closed") {
            dictReasonByLevel[3] = "you declined to archive this " +
                "image, and it is no longer on this machine";
        } else if (listIssues.length === 1) {
            dictReasonByLevel[3] = listIssues[0];
        } else if (listIssues.length > 1) {
            dictReasonByLevel[3] = listIssues[0] + " (and " +
                (listIssues.length - 1) + " more difference" +
                (listIssues.length > 2 ? "s" : "") + ")";
        } else if (_fbIsSandboxDeposit(dictArchive.sPermanence)) {
            /* LAST, so a divergence keeps the reason: a deposit that
               fails its comparison is red for that, and the sandbox
               is why an otherwise-matching one is not green. */
            dictReasonByLevel[3] = "this deposit is on Zenodo's " +
                "sandbox, which promises to keep nothing";
        }
        return dictReasonByLevel;
    }

    function _flistEnvironmentArchiveRows(dictDetail) {
        /* One row for a question with two blocks, and it now carries
           a cell for EACH: Level 2 asks whether the researcher
           ANSWERED (declining passes), Level 3 whether a matching
           archive EXISTS.

           It used to be filed at level 3 alone, on the grounds that
           this was the stronger of the two claims and the Level 2
           half showed in the PROOF tab's own list. The cost was a
           permanent n/a dash in the L2 column of the one row that
           owns the question -- `_fsRenderLevelStrip` fills every
           level a row does not claim with the dash, so the row read
           "not applicable at Level 2" while `image-archive-unanswered`
           was being emitted as an L2 blocker behind it. A dash where
           the honest answer is red is the shape of the
           Published-copies projection bug: a narrow true statement
           that reads as a broad false one.

           `bAnswered` is the GATE's verdict, shipped in the poll --
           never re-derived here from `dictRecord` or `sState`. The
           two halves are different questions and the L3 criterion
           deliberately never consults the answer, so an L2 cell
           computed from the L3 state would be wrong in exactly the
           case that matters: a decline leaves L2 met and L3 unmet. */
        var dictArchive = dictDetail.dictImageArchive;
        if (!dictArchive) return [];
        var sState = dictArchive.sState || "unknown";
        if (sState === "not-applicable") return [];
        var dictStateByLevel = {};
        // Absent (an older hub, or a payload that predates the field)
        // is UNKNOWN, never a pass: silence is not an answer, and a
        // green cell here would claim the researcher decided.
        dictStateByLevel[2] = dictArchive.bAnswered === true
            ? "attained"
            : (dictArchive.bAnswered === false ? "none" : "unknown");
        /* Permanence is part of the Level 3 answer for THIS archive,
           and for this archive only. It used to ride on the Rebuild
           attestation row through the combined sandbox gate, where
           neither Make Permanent button lives -- so a sandbox project
           deposit reddened the attestation and a sandbox IMAGE
           deposit left this row green. The mark is downgraded rather
           than reddened: the bytes really are deposited and really do
           match; what is missing is the promise to keep them, which
           is partially met, not failed. */
        var sMark = _DICT_ARCHIVE_STATE_MARKS[sState] || "unknown";
        var bSandbox = _fbIsSandboxDeposit(dictArchive.sPermanence);
        if (bSandbox && sMark === "green") sMark = "orange";
        dictStateByLevel[3] =
            _DICT_MARK_TO_LEVEL_STATE[sMark] || "unknown";
        return [{
            sKey: "environmentArchive",
            iLevel: 3,
            // A deposit is a save, a compress and an upload -- minutes
            // on a real image. The orange circle alone is a static
            // mark and reads as a settled state; the pulse is what
            // says work is under way, and the rebuild-attestation row
            // beside it has said so all along.
            bChecking: sState === "running",
            dictStateByLevel: dictStateByLevel,
            dictReasonByLevel: _fdictArchiveReasonByLevel(
                dictArchive, sState),
            sTitle: _DICT_ARCHIVE_STATE_TITLES[sState] ||
                "Environment archive",
            sWarning: bSandbox ? S_SANDBOX_WARNING_TOOLTIP : "",
            sState: sMark,
            fsDetail: function () {
                return _fsRenderEnvironmentArchiveDetail(dictArchive);
            }}];
    }

    function _fsRenderEnvironmentArchiveDetail(dictArchive) {
        var sHtml = '<div class="requirement-row-detail">' +
            '<div class="requirement-row-status">' +
            fnEscapeHtml(_fsDescribeArchiveState(dictArchive)) +
            '</div>';
        sHtml += _fsRenderArchiveIssues(dictArchive);
        sHtml += _fsRenderArchiveDepositProgress(dictArchive);
        sHtml += _fsRenderArchiveRecord(dictArchive);
        sHtml += _fsRenderDepositedDoiRow(dictArchive);
        sHtml += _fsRenderPermanenceNote(
            dictArchive.sPermanence, "This image deposit",
            "promote-environment-archive");
        return sHtml + _fsRenderArchiveForm(dictArchive) + '</div>';
    }

    function _fsDescribeArchiveState(dictArchive) {
        var sState = dictArchive.sState || "unknown";
        if (sState === "attained") {
            /* "a permanent archive" is a CLAIM, and it is false for a
               sandbox deposit — which is exactly the state that made
               this sentence worth splitting. The bytes really do
               match either way; what changes is whether anyone has
               promised to keep them. */
            return "The container image these results were produced " +
                "in is deposited " +
                (_fbIsSandboxDeposit(dictArchive.sPermanence)
                    ? "on Zenodo's SANDBOX, which is not a permanent " +
                      "archive, and the deposit"
                    : "in a permanent archive, and the deposit") +
                " covers the image and platform this " +
                "project's envelope pins.";
        }
        if (sState === "running") {
            return "Vaibify is depositing the container image now.";
        }
        if (sState === "diverged") {
            return "A deposit is on record, but it does not cover " +
                "the image this project's envelope pins.";
        }
        if (sState === "closed") {
            return "You declined to archive this image, and the " +
                "image is no longer on this machine. Level 3 cannot " +
                "be reached for this result.";
        }
        if (sState === "unknown") {
            return "Vaibify could not check the environment " +
                "archive. Nothing was compared, so this is not a " +
                "report that anything is wrong.";
        }
        return "The container image these results were produced in " +
            "is not in a permanent archive. A registry digest names " +
            "bytes somebody else is storing; when the registry " +
            "forgets them, reproduce.sh fails and the result stops " +
            "being checkable.";
    }

    function _fsRenderArchiveIssues(dictArchive) {
        var listIssues = dictArchive.listIssues || [];
        if (!listIssues.length) return "";
        return '<ul class="requirement-row-issues">' +
            listIssues.map(function (sIssue) {
                return '<li>' + fnEscapeHtml(sIssue) + '</li>';
            }).join("") + '</ul>';
    }

    function _fsRenderArchiveDepositProgress(dictArchive) {
        /* A silent multi-minute upload reads as a hang from the
           chair. The bytes are the only thing that distinguishes a
           deposit that is working from one that stopped. */
        var dictDeposit = dictArchive.dictDeposit;
        if (!dictDeposit) return "";
        return _fsRenderFailedUploadAttempts(dictDeposit) +
            _fsRenderDepositPhase(dictDeposit) +
            _fsRenderDepositStopControl(dictArchive);
    }

    function _fsRenderDepositStopControl(dictArchive) {
        /* A deposit can be stopped up to the publish, and not after:
           the publish mints a DOI. The hub decides both (bStoppable,
           and the phase it refuses a stop in); the row only offers
           what the hub would accept. A requested stop takes effect at
           the next checkpoint -- within one MiB of the upload -- so
           the row says it is under way rather than claiming it done. */
        var dictDeposit = dictArchive.dictDeposit;
        if (dictArchive.sState !== "running" || !dictDeposit.bStoppable ||
                dictDeposit.sPhase === "publishing") {
            return "";
        }
        if (dictDeposit.bStopRequested) {
            return '<div class="requirement-row-status">' +
                fnEscapeHtml("Stopping the deposit at its next step\u2026") +
                '</div>';
        }
        return _fsRenderActionButton(
            "stop-environment-archive-deposit", "", "Stop the deposit",
            false, true);
    }

    function _fsRenderDepositPhase(dictDeposit) {
        if (dictDeposit.sPhase === "failed") {
            return '<div class="requirement-row-status">' +
                fnEscapeHtml("The deposit failed: " +
                    (dictDeposit.sReason || "no reason recorded")) +
                '</div>';
        }
        if (dictDeposit.sPhase === "saving") {
            return '<div class="requirement-row-status">' +
                fnEscapeHtml("Saving the image: " +
                    _fsFormatGigabytes(dictDeposit.iBytesRead) + " of " +
                    _fsFormatGigabytes(dictDeposit.iBytesTotal)) + '</div>';
        }
        if (dictDeposit.sPhase === "uploading") {
            return '<div class="requirement-row-status">' +
                fnEscapeHtml(_fsDescribeUploadProgress(dictDeposit)) +
                '</div>';
        }
        var sStep = _DICT_DEPOSIT_STEP_SENTENCES[dictDeposit.sPhase];
        return sStep
            ? '<div class="requirement-row-status">' +
              fnEscapeHtml(sStep) + '</div>'
            : "";
    }

    /* Every step of a deposit names itself. The steps between the
       byte counters used to show nothing but the row's pulse, so a
       researcher watched "depositing now" and then "uploading" with
       unexplained waits between (researcher-reported, 2026-09-29). */
    var _DICT_DEPOSIT_STEP_SENTENCES = {
        starting: "Starting the deposit.",
        "checking-agents": "Checking that the coding agents leave the " +
            "environment untouched. This reads the whole image and " +
            "usually takes under a minute.",
        "preparing-draft": "Preparing the Zenodo draft that will " +
            "receive the image.",
        verifying: "Checking that Zenodo holds exactly what was sent, " +
            "then publishing.",
        publishing: "Publishing on Zenodo. This step mints the DOI and " +
            "can no longer be stopped.",
        stopped: "You stopped the deposit. Nothing was published, and " +
            "you can deposit again at any time.",
    };

    var _DICT_UPLOAD_ATTEMPT_ENDINGS = {
        dropped: "the connection was dropped",
        "timed-out": "the upload stalled and timed out",
    };

    function _fsRenderFailedUploadAttempts(dictDeposit) {
        /* Each attempt that ended without Zenodo's answer stays on the
           row -- through the attempts after it and past a final
           failure -- so a researcher can judge from how far each got,
           and how long it ran, whether trying again is worthwhile
           (researcher-requested, 2026-09-29). */
        return (dictDeposit.listAttempts || []).map(function (dictAttempt) {
            return '<div class="requirement-row-status ' +
                'environment-archive-attempt">' +
                fnEscapeHtml(_fsDescribeFailedAttempt(dictAttempt)) +
                '</div>';
        }).join("");
    }

    function _fsDescribeFailedAttempt(dictAttempt) {
        var sEnding = _DICT_UPLOAD_ATTEMPT_ENDINGS[dictAttempt.sCause] ||
            ("Zenodo answered " + (dictAttempt.iStatus || "an error") +
             ", meaning its servers were overloaded");
        var fSeconds = dictAttempt.fSeconds || 0;
        var sDuration = fSeconds < 60
            ? Math.round(fSeconds) + " seconds"
            : (fSeconds / 60).toFixed(1) + " minutes";
        var sSent = dictAttempt.iBytesSent
            ? _fsFormatGigabytes(dictAttempt.iBytesSent) : "0.00 GB";
        return "Attempt " + dictAttempt.iAttempt + ": " + sEnding +
            " at " + sSent + " of " +
            _fsFormatGigabytes(dictAttempt.iBytesTotal) + ", after " +
            sDuration + ".";
    }

    function _fsDescribeUploadProgress(dictDeposit) {
        /* The upload is the longest silent stretch of a deposit, and a
           researcher who saw only "Uploading to Zenodo" for twenty
           minutes could not tell slow from stuck (researcher-reported,
           2026-09-29). A dropped connection restarts from zero, so a
           counter that went backwards says why. */
        if (!dictDeposit.iBytesTotal) return "Uploading to Zenodo";
        var sSent = dictDeposit.iBytesRead
            ? _fsFormatGigabytes(dictDeposit.iBytesRead) : "0.00 GB";
        return "Uploading to Zenodo: " + sSent + " of " +
            _fsFormatGigabytes(dictDeposit.iBytesTotal) + " sent" +
            (dictDeposit.iAttempt > 1
                ? " (the connection dropped, so this is attempt " +
                  dictDeposit.iAttempt + ")"
                : "");
    }

    function _fsFormatGigabytes(iBytes) {
        if (!iBytes) return "?";
        return (iBytes / (1024 * 1024 * 1024)).toFixed(2) + " GB";
    }

    function _fsRenderArchiveRecord(dictArchive) {
        var dictRecord = dictArchive.dictRecord;
        if (!dictRecord) return "";
        /* The DOI and the platform, never a bare check: a deposit
           that names neither is indistinguishable from a claim. */
        // A bare "?" for the architecture read as a glitch rather
        // than as the fact it is: the deposit covers a build nobody
        // recorded, so it can never be matched to this envelope. It
        // says so, and the deposit route now refuses to create such a
        // record in the first place.
        var sBuild = dictRecord.sArchitecture
            ? dictRecord.sArchitecture + " build"
            : "a build this envelope does not name";
        return '<div class="requirement-row-status">' +
            fnEscapeHtml(
                "Deposited " + sBuild +
                " under " + (dictRecord.sVersionDoi || "no DOI") +
                (dictRecord.sProvenance === "verified-equivalent"
                    ? " — this environment reproduces these results " +
                      "rather than being the one that produced them"
                    : "")) + '</div>';
    }

    function _fsRenderDepositedDoiRow(dictArchive) {
        /* The DOI of the deposit vaibify made, as its own selectable
           field. It was reported only inside a prose sentence, while
           the DOI input a few lines below still showed its
           placeholder -- so the screen looked like nothing had been
           recorded, and the one string a researcher needs to cite or
           paste was the hardest thing on the row to select
           (researcher-reported, 2026-09-09).

           READ-ONLY, and separate from the input beneath it. That
           input means "point at someone else's deposit"; this is the
           deposit this project made. Putting the value there would
           invite editing a field that is not its source -- the
           record in the envelope is. */
        var dictRecord = dictArchive.dictRecord;
        var sDoi = (dictRecord || {}).sVersionDoi || "";
        if (!sDoi) return "";
        // Which Zenodo holds it, beside the DOI itself: a permanent
        // deposit used to be marked only by the ABSENCE of a sandbox
        // warning, which is no mark at all.
        return '<label class="determinism-form-row ' +
            'environment-archive-deposited">' +
            '<span class="environment-archive-doi-label">' +
            fnEscapeHtml("Deposited DOI, on " +
                _fsDescribeDepositPermanence(dictArchive.sPermanence)) +
            '</span>' +
            '<input type="text" readonly ' +
            'class="input-modal-field environment-archive-doi-value" ' +
            'value="' + fnEscapeHtml(sDoi) + '">' +
            '</label>';
    }

    /* --- Where a deposit goes, and which way is recommended ---

       The row used to offer "Deposit this image in Zenodo" while the
       route read the project's Zenodo setting: nothing said sandbox or
       permanent, nor whether the upload would continue the record
       this project had already deposited. Every choice below comes
       from the poll's dictDepositPlan, which the route resolves the
       researcher's choice through -- the row names destinations, it
       never decides them (researcher-reported, 2026-09-28). */

    var _DICT_ZENODO_SERVICE_PHRASES = {
        zenodo: "zenodo.org (permanent)",
        sandbox: "the Zenodo sandbox (testing only; not permanent)",
    };

    var _DICT_PERMANENCE_PHRASES = {
        permanent: "zenodo.org (permanent)",
        sandbox: "the Zenodo sandbox (not permanent)",
    };

    function _fsDescribeZenodoService(sService) {
        return _DICT_ZENODO_SERVICE_PHRASES[sService] ||
            "a Zenodo vaibify cannot identify";
    }

    function _fsDescribeDepositPermanence(sPermanence) {
        return _DICT_PERMANENCE_PHRASES[sPermanence] ||
            "a Zenodo vaibify cannot identify";
    }

    function _fsNamePreviousRecord(dictPrevious) {
        /* The version DOI is what a paper citing that image cites; the
           concept DOI, when recorded, is the record that groups every
           version. */
        return dictPrevious.sConceptDoi
            ? "the record " + dictPrevious.sConceptDoi
            : dictPrevious.sVersionDoi;
    }

    function _fsRenderPreviousDeposit(dictArchive) {
        var dictPrevious = (dictArchive.dictDepositPlan || {})
            .dictPreviousDeposit;
        if (!dictPrevious || dictArchive.sState === "attained") return "";
        return '<div class="requirement-row-status ' +
            'environment-archive-previous">' + fnEscapeHtml(
                "This project has deposited its environment before: " +
                dictPrevious.sVersionDoi + " on " +
                _fsDescribeDepositPermanence(dictPrevious.sPermanence) +
                (dictPrevious.sConceptDoi
                    ? ", a version of the record " +
                      dictPrevious.sConceptDoi + " (all versions)"
                    : "") + ".") + '</div>';
    }

    function _fsExplainRecommendation(dictPlan) {
        var dictPrevious = dictPlan.dictPreviousDeposit;
        if (dictPlan.sRecommendedChoice === "new-version") {
            return "Recommended: deposit a new version of " +
                _fsNamePreviousRecord(dictPrevious) + " on " +
                _fsDescribeZenodoService(
                    dictPlan.listChoices[0].sZenodoService) +
                ". Anyone citing the record reaches every version, " +
                "this image gets its own version DOI, and a " +
                "permanent archive is what Level 3 requires.";
        }
        var sWhy = "Level 3 requires a permanent archive.";
        if (dictPrevious && dictPrevious.sPermanence === "sandbox") {
            sWhy = "Your earlier deposit is on the Zenodo sandbox, " +
                "which keeps nothing permanently and cannot be " +
                "continued on zenodo.org, and Level 3 requires a " +
                "permanent archive.";
        } else if (dictPrevious && !dictPrevious.bCanContinue) {
            sWhy = "Vaibify cannot continue your earlier deposit " +
                "because it cannot tell which Zenodo holds it, and " +
                "Level 3 requires a permanent archive.";
        }
        return "Recommended: start a new record on zenodo.org. " +
            sWhy + " Choose the sandbox only to practice a deposit.";
    }

    function _fsRenderArchiveGuidance(dictArchive) {
        var dictPlan = dictArchive.dictDepositPlan || {};
        var sHtml = _fsRenderPreviousDeposit(dictArchive);
        if (!dictPlan.sRecommendedChoice) return sHtml;
        return sHtml + '<div class="environment-archive-guidance">' +
            fnEscapeHtml(_fsExplainRecommendation(dictPlan)) + '</div>';
    }

    function _fdictDescribeDepositChoice(dictOffered, dictPrevious) {
        /* Everything the row says about one destination: the option,
           the line beneath it, the button, and the confirmation. One
           place, so the four cannot disagree about where it goes. */
        var sService = dictOffered.sZenodoService;
        var bPermanent = sService === "zenodo";
        var sWhere = _fsZenodoSitePhrase(sService);
        var sConsequence = bPermanent
            ? "Deleting a zenodo.org deposit later requires contacting " +
              "Zenodo, and the DOI is tombstoned rather than removed."
            : "The sandbox mints test DOIs and makes no preservation " +
              "promise, so this deposit does not satisfy Level 3.";
        var dictDescription = {sButton: "", sLabel: "", sDetail: "",
            sOutcome: ""};
        if (dictOffered.sChoice === "new-version") {
            var sRecord = _fsNamePreviousRecord(dictPrevious);
            dictDescription.sLabel = "Deposit a new version of " +
                sRecord + " on " + _fsDescribeZenodoService(sService);
            dictDescription.sDetail = "Keeps this project's images in " +
                "one record: its DOI reaches every version, and this " +
                "image gets its own version DOI.";
            dictDescription.sButton = "Deposit new version on " +
                sWhere + "…";
            dictDescription.sOutcome = "a NEW VERSION of " + sRecord +
                " on " + sWhere + ", with its own version DOI";
        } else {
            dictDescription.sLabel = "Start a new record on " +
                _fsDescribeZenodoService(sService);
            dictDescription.sDetail = bPermanent
                ? "A separate record with its own permanent DOI" +
                  (dictPrevious ? ", unconnected to " +
                      dictPrevious.sVersionDoi : "") + "."
                : "For practicing a deposit. Zenodo may clear the " +
                  "sandbox at any time, and nothing there can later " +
                  "become a version of a zenodo.org record.";
            dictDescription.sButton = "Deposit on " + sWhere +
                (bPermanent ? " (permanent)" : " (testing)") + "…";
            dictDescription.sOutcome = "a NEW RECORD on " + sWhere +
                (bPermanent ? ", with a new permanent DOI"
                    : ", with a test DOI") +
                (dictPrevious ? ", unconnected to your earlier " +
                    "deposit " + dictPrevious.sVersionDoi : "");
        }
        dictDescription.sConfirm = "Vaibify will save this project's " +
            "container image, compress it, and publish it as " +
            dictDescription.sOutcome + ". " + sConsequence + " The " +
            "image is usually several gigabytes, so this takes " +
            "minutes and needs that much free disk space while it runs.";
        return dictDescription;
    }

    function _fsRenderArchiveChoice(dictChoice) {
        /* One option. Its button label, action and confirmation ride
           on the radio, so the button beneath the form follows
           whichever option is selected. */
        return '<label class="determinism-form-row">' +
            '<input type="radio" name="environment-archive-answer" ' +
            'class="environment-archive-answer" value="' +
            fnEscapeHtml(dictChoice.sValue) + '" ' +
            'data-archive-action="' + fnEscapeHtml(dictChoice.sAction) +
            '" data-archive-button="' + fnEscapeHtml(dictChoice.sButton) +
            '" data-archive-confirm="' +
            fnEscapeHtml(dictChoice.sConfirm || "") + '"' +
            (dictChoice.bChecked ? ' checked' : '') + '>' +
            '<span>' + fnEscapeHtml(dictChoice.sLabel) +
            (dictChoice.bRecommended
                ? ' <span class="environment-archive-recommended">' +
                  'Recommended</span>' : '') + '</span>' +
            (dictChoice.sDetail
                ? '<span class="environment-archive-choice-detail">' +
                  fnEscapeHtml(dictChoice.sDetail) + '</span>' : '') +
            '</label>';
    }

    function _flistBuildArchiveChoices(dictArchive, sSelected) {
        var dictPlan = dictArchive.dictDepositPlan || {};
        var listChoices = (dictPlan.listChoices || []).map(
            function (dictOffered) {
                var dictDescription = _fdictDescribeDepositChoice(
                    dictOffered, dictPlan.dictPreviousDeposit);
                return Object.assign(dictDescription, {
                    sValue: dictOffered.sChoice,
                    sAction: "deposit-environment-archive",
                    bRecommended:
                        dictOffered.sChoice === dictPlan.sRecommendedChoice,
                });
            });
        listChoices.push({
            sValue: "referenced", sAction: "answer-environment-archive",
            sButton: "Save this answer",
            sLabel: "Use a deposit that already holds this exact image",
            sDetail: "For a deposit made elsewhere of this same image. " +
                "Vaibify checks the record before accepting it.",
        });
        listChoices.push({
            sValue: "declined", sAction: "answer-environment-archive",
            sButton: "Save this answer",
            sLabel: "Decline — do not archive this image",
        });
        listChoices.forEach(function (dictChoice) {
            dictChoice.bChecked = dictChoice.sValue === sSelected;
        });
        return listChoices;
    }

    function _fsSelectArchiveChoice(dictArchive) {
        /* Show the recorded answer back -- the radios rendered blank on
           every open until 2026-09-08, which read as "the save did not
           take". Nothing else is ever pre-selected, the recommendation
           included: a default would put a decision in the researcher's
           mouth, and here the decision mints a public DOI. The
           recommendation is marked and explained instead. */
        var sAnswer = dictArchive.sAnswer || "";
        return (sAnswer === "referenced" || sAnswer === "declined")
            ? sAnswer : "";
    }

    function _fsRenderArchiveReferenceDoi(dictArchive) {
        // The DOI belongs to the RECORD, not the answer, so it is
        // restored only for "I pointed at an existing deposit". It is
        // never pre-filled with the earlier deposit: that one holds a
        // previous image, and the reference check would refuse it.
        var sDoiValue = "";
        if (dictArchive.sAnswer === "referenced" && dictArchive.dictRecord &&
                dictArchive.dictRecord.sVersionDoi) {
            sDoiValue = ' value="' + fnEscapeHtml(
                dictArchive.dictRecord.sVersionDoi) + '"';
        }
        return '<label class="determinism-form-row ' +
            'environment-archive-reference">' +
            '<input type="text" class="environment-archive-doi" ' +
            'placeholder="10.5281/zenodo.NNNNNNN (version DOI)"' +
            sDoiValue + '>' +
            '</label>';
    }

    function _fsRenderArchiveContinueButton(listChoices) {
        /* Disabled until an option is chosen, because until then it
           has nothing true to say about what it would do. */
        var dictSelected = listChoices.filter(function (dictChoice) {
            return dictChoice.bChecked;
        })[0];
        var sButton = _fsRenderActionButton(
            dictSelected ? dictSelected.sAction
                : "answer-environment-archive", "",
            dictSelected ? dictSelected.sButton : "Choose an option above")
            .replace('class="btn wf-action-btn',
                'class="btn wf-action-btn environment-archive-continue');
        return dictSelected ? sButton
            : sButton.replace('<button ', '<button disabled ');
    }

    function _fsRenderArchiveForm(dictArchive) {
        if (dictArchive.sState === "running") return "";
        var listChoices = _flistBuildArchiveChoices(
            dictArchive, _fsSelectArchiveChoice(dictArchive));
        var sHtml = _fsRenderArchiveGuidance(dictArchive) +
            '<div class="environment-archive-form">';
        listChoices.forEach(function (dictChoice) {
            sHtml += _fsRenderArchiveChoice(dictChoice);
            if (dictChoice.sValue === "referenced") {
                sHtml += _fsRenderArchiveReferenceDoi(dictArchive);
            }
        });
        return sHtml +
            // Declining is a complete answer to the Level 2 question
            // and a permanent bar on Level 3, and those two facts
            // pull opposite ways -- so the row says both, where the
            // choice is made. The Level 3 gate reads the deposit
            // RECORD and never this answer, which is what keeps
            // declining a decision rather than a lock.
            '<div class="environment-archive-decline-warning">' +
            'Declining answers the Level 2 question, but leaves this ' +
            'project unable to reach PROOF Level 3: that rung ' +
            'requires the image to EXIST in a permanent archive, ' +
            'not merely that you decided about it. You can change ' +
            'this answer and deposit later — nothing here is ' +
            'irreversible until the image is gone from this machine.' +
            '</div>' +
            _fsRenderArchiveContinueButton(listChoices) +
            // Only once something is recorded: a radio cannot be
            // unselected by clicking it, so without this the answer
            // was final in practice even though the Level 3 gate
            // never reads it.
            (dictArchive.sAnswer
                ? _fsRenderActionButton(
                    "clear-environment-archive-answer", "",
                    "Clear this answer", false, true)
                : "") +
            '</div>';
    }

    function fnFollowArchiveChoice(elRadio) {
        /* The button beneath the form names what it will do for the
           option now selected: a deposit names its destination, an
           answer says it saves. */
        var elForm = elRadio.closest(".environment-archive-form");
        var elButton = elForm &&
            elForm.querySelector(".environment-archive-continue");
        if (!elButton) return;
        elButton.dataset.wfAction = elRadio.dataset.archiveAction || "";
        elButton.textContent = elRadio.dataset.archiveButton || "";
        // A button the ordering blocked stays blocked; its title says why.
        if (!elButton.classList.contains("wf-action-blocked")) {
            elButton.disabled = false;
        }
    }

    function _fdictEnvelopeRemoteRowHealth(
        bMatched, sBadgeKey, listEnvelope,
    ) {
        /* The row summarizes the per-file badges beside it and must
           not contradict them: green = every file checked and
           matching; orange = partially — some files diverge while
           others still match, OR nothing has been compared yet; red =
           checked and NOTHING matches. Red used to fire on the first
           drifted file, so two changed envelope files over three
           matching ones painted total failure above a list that was
           mostly green (researcher-ruled, 2026-09-02): red is for a
           requirement that is fully failed, and "two of five differ"
           is the definition of partial.

           The GATE is unchanged and blocks on any divergence or
           unproven file: colour is granularity for the researcher,
           never a softer claim. listNeedsPush collects the files a
           push would actually fix — proven diverged, or proven absent
           from the remote — and deliberately NOT the merely-unproven,
           which want a verify, not a push. */
        var dictHealth = {
            sState: "orange", iSynced: 0, listNeedsPush: [],
        };
        if (bMatched) {
            dictHealth.sState = "green";
            return dictHealth;
        }
        for (var i = 0; i < listEnvelope.length; i++) {
            var dictBadges = VaibifyGitBadges.fdictGetBadgesForFile(
                listEnvelope[i], "") || {};
            var sBadge = dictBadges[sBadgeKey];
            if (sBadge === "synced") dictHealth.iSynced += 1;
            /* "none" is push-worthy ONLY in GitHub's five-state
               vocabulary, where it means "the verify looked and the
               mirror lacks the file". Zenodo's three-state badge
               spells "not tracked" with the same word — no claim at
               all — and counting that as divergence painted a
               never-verified project's archive row red (caught by
               testUnprovenEnvelopeIsNotAnAlarm). */
            if (sBadge === "drifted" ||
                    (sBadge === "none" && sBadgeKey === "sGithub")) {
                dictHealth.listNeedsPush.push(listEnvelope[i]);
            }
        }
        if (dictHealth.listNeedsPush.length > 0) {
            dictHealth.sState =
                dictHealth.iSynced > 0 ? "orange" : "red";
        }
        return dictHealth;
    }

    function _fdictProjectArchiveInfo(dictDetail) {
        /* The two halves of the Zenodo row, from two authorities on
           purpose. The DOI is the one the VERIFY compared against, so
           it must come from the cache that verify wrote; permanence
           and the button come from the CURRENT primary record, which
           the cache lags — the post-archive verify is best-effort, so
           a successful promotion can leave a sandbox cache in place
           and a button driven off it would offer a promotion the
           route then refuses. */
        var dictSyncs = dictDetail.dictRemoteSyncs || {};
        var dictZenodo = dictSyncs.zenodo || {};
        return {
            sPermanence: (dictDetail.dictArchivePermanence || {})
                .sProjectArchivePermanence || "",
            sArchivedDoi: dictZenodo.sZenodoDoiVerified || "",
            dictCrossInstance: dictDetail.dictZenodoCrossInstance || {},
            /* Whether to offer Verify here, read from the same two
               flags the Rebuild attestation row reads. */
            bOfferVerify: dictDetail.bRebuildAttestationCurrent !== true &&
                dictDetail.bRebuildAttestationRunning !== true,
            /* The gate's own tri-state verdict, not a re-derivation:
               "the archive carries an attestation covering its own
               manifest" is a Level 3 conjunct of THIS row, and the
               row that renders a gate must render the gate. Absent
               (an older payload) reads as not-compared, which is
               orange -- never red. */
            bCoversArchivedManifest:
                (dictDetail.dictArchivedAttestation || {})
                    .bCoversArchivedManifest,
            /* Which PROOF receipt the latest version carries, and
               whether to offer the completion: the server's verdict,
               rendered as it says. */
            dictProofReceipt: dictDetail.dictProofReceipt || null,
        };
    }

    function _fsRenderProofReceiptState(dictReceipt) {
        /* The receipt the latest archive version carries, in the
           server's words -- including "verification pending" after a
           completion, which is the truth until a verify of the new
           record succeeds -- and the completion button only when the
           server offers it. Nothing here is derived in the page. */
        if (!dictReceipt || !dictReceipt.sMessage) return "";
        var sHtml = '<div class="detail-note proof-receipt-state" ' +
            'data-receipt-state="' + fnEscapeHtml(dictReceipt.sState) +
            '">' + fnEscapeHtml(dictReceipt.sMessage) + '</div>';
        if (dictReceipt.bOfferCompletion === true) {
            sHtml += _fsRenderActionButton("archive-zenodo-completion", "",
                "Archive the completion receipt\u2026");
        }
        return sHtml;
    }

    function _fsRenderVerifyBeforePublishing(dictArchive) {
        /* The Zenodo half asks for an attestation IN the archive, and a
           version cannot be changed, so the verification belongs here
           too, where the researcher is about to publish: it lived only
           in the Run menu and the Attestation row, and was reported as
           hard to find (researcher-reported, 2026-10-27). The same
           "verify-l3" action, so the one confirmation opener still
           warns before anything is copied. */
        if (!dictArchive.bOfferVerify) return "";
        return '<div class="detail-note">Run this before you publish: ' +
            'publishing first costs a second Zenodo version.</div>' +
            _fsRenderButtonForAnotherRow(
                "rebuildAttestation", "verify-l3",
                "Verify Level 3 reproducibility");
    }

    function _fsRenderButtonForAnotherRow(sRowKey, sAction, sLabel) {
        /* A button that acts on ANOTHER row, so it waits only when that
           row does. Rendered inside the Zenodo row, the Verify control
           inherited the Zenodo row's wait -- "do this later, attest
           first" -- and was disabled by the very ordering it exists to
           satisfy (found in review, 2026-10-27). */
        var sOwnWait = _sBlockedActionReason;
        _sBlockedActionReason = _fsReasonThisRowMustWait({sKey: sRowKey});
        try {
            return _fsRenderActionButton(sAction, "", sLabel);
        } finally {
            _sBlockedActionReason = sOwnWait;
        }
    }

    function _fsZenodoSitePhrase(sService) {
        return sService === "zenodo" ? "zenodo.org" : "the Zenodo sandbox";
    }

    function _fsRenderCrossInstanceRemedy(dictCrossInstance) {
        /* Both remedies the refusal names, each a button. Setting the
           instance back used to have no control at all -- it lived in
           a settings dialog a researcher could not find -- and the one
           button offered, "Start a new concept", was Zenodo jargon for
           giving up the version chain (researcher-reported,
           2026-09-29). Each label says what the click DOES, and names
           the site it acts on (ruled 2026-10-27, superseding the short
           labels of 2026-09-29): "Deposit a new version" deposited
           nothing, it only changed where the next publish goes. */
        if (!dictCrossInstance || !dictCrossInstance.sMessage) return "";
        return '<div class="permanence-warning">\u26a0 ' +
            fnEscapeHtml(dictCrossInstance.sMessage) + '</div>' +
            _fsRenderActionButton(
                "publish-where-the-zenodo-record-is", "",
                "Publish to " + _fsZenodoSitePhrase(
                    dictCrossInstance.sRecordedService) +
                " from now on\u2026") +
            _fsRenderActionButton("start-new-zenodo-concept", "",
                "Start a separate record on " + _fsZenodoSitePhrase(
                    dictCrossInstance.sTargetService) + "\u2026",
                false, true);
    }

    function _fsRenderArchivedDoiRow(sDoi) {
        /* Read-only and selectable, like the environment archive's
           Deposited DOI beneath its record: this row reported a DOI
           nowhere at all, so the one string a researcher needs to
           cite was on the screen that names it and not on the row
           that checks it. */
        if (!sDoi) return "";
        return '<label class="determinism-form-row ' +
            'envelope-archived-doi">' +
            '<span class="environment-archive-doi-label">' +
            'Archived DOI</span>' +
            '<input type="text" readonly ' +
            'class="input-modal-field environment-archive-doi-value" ' +
            'value="' + fnEscapeHtml(sDoi) + '">' +
            '</label>';
    }

    function _fsApplyArchiveConjuncts(sState, dictArchiveInfo) {
        /* The Zenodo row asks THREE things of one immutable version,
           and all three have the same remedy: publish a new Zenodo
           version carrying the envelope and the attestation together.
           Judged on the envelope alone, this row went green while
           Level 3 failed on the archived attestation -- and with no
           unsatisfied publication row anywhere, the "Do this next"
           arrow fell silent at exactly the moment it was needed.

           Applies to the archive row only: the GitHub row passes no
           archive info, and GitHub is not an archive, so neither
           permanence nor the archived attestation is its question. */
        if (!dictArchiveInfo || sState !== "green") return sState;
        if (_fbIsSandboxDeposit(dictArchiveInfo.sPermanence)) {
            return "orange";
        }
        /* THREE-state, and the third must never be red. `false` is
           "a verify compared them and the attestation does not cover
           the archived manifest"; `null` is "no verify has looked",
           which is a claim nobody earned. */
        if (dictArchiveInfo.bCoversArchivedManifest === false) {
            return "red";
        }
        if (dictArchiveInfo.bCoversArchivedManifest !== true) {
            return "orange";
        }
        return "green";
    }

    function _fsRenderArchiveConjunctNote(
        bEnvelopeAgrees, sState, dictArchiveInfo
    ) {
        /* Says WHICH of the three is missing, and ONLY when the
           envelope itself agrees. Without that guard a row whose
           files genuinely differ would carry this note as well, so
           the researcher reads two complaints for one problem and
           the second one is about a check the first makes moot. */
        if (!dictArchiveInfo || !bEnvelopeAgrees) return "";
        if (sState === "green") return "";
        if (_fbIsSandboxDeposit(dictArchiveInfo.sPermanence)) return "";
        var bCovers = dictArchiveInfo.bCoversArchivedManifest;
        if (bCovers === false) {
            return '<div class="detail-note">The archived rebuild ' +
                'attestation does not cover the manifest in the same ' +
                'archive, so the published version does not show ' +
                'that this project re-runs. Verify Level 3, commit ' +
                'the attestation, then publish a Zenodo version ' +
                'carrying both.</div>';
        }
        if (bCovers !== true) {
            return '<div class="detail-note">No verify has checked ' +
                'whether the archived rebuild attestation covers the ' +
                'archived manifest, so vaibify cannot say. Nothing ' +
                'here is known to be missing. Run Verify now.</div>';
        }
        return "";
    }

    function _fsRenderEnvelopeLevelThreeHalf(
        sBadgeKey, listEnvelope, bMatched, dictHealth, sState,
        dictArchiveInfo, sMatchedNote, sDivergedNote,
    ) {
        /* The Level 3 half of a merged copies row: the envelope
           files against THIS remote, under their own heading so the
           researcher scanning for unpublished DATA never reads an
           envelope file as the answer. The row shell, the check
           line and the actions belong to the merged row. */
        var dictArchive = dictArchiveInfo || {};
        var sFiles = "";
        for (var i = 0; i < listEnvelope.length; i++) {
            sFiles += _fsRenderFileRowWithBadges(
                listEnvelope[i], [sBadgeKey]);
        }
        if (!sFiles) {
            sFiles = '<div class="envelope-empty-note">' +
                'No envelope files exist yet.</div>';
        }
        // Four notes for four situations. Telling a researcher
        // a file "differs" when nothing has compared it sends
        // them to push a file that may already be identical;
        // the unchecked case names the verify instead, and the
        // MIXED case says how much of the requirement still
        // stands rather than reading as total failure.
        var sNote = sDivergedNote;
        if (bMatched) {
            sNote = sMatchedNote;
        } else if (dictHealth.listNeedsPush.length > 0 &&
                dictHealth.iSynced > 0) {
            sNote = dictHealth.listNeedsPush.length +
                ' of these files differ from (or are missing ' +
                'from) the published copies; the rest match. ' +
                'Publish the changed files, then verify.';
        } else if (sState === "orange") {
            sNote = 'No verify has compared every envelope ' +
                'file against this remote yet, so vaibify ' +
                'cannot say whether they match. Nothing here ' +
                'is known to differ. Run Verify now.';
        }
        return '<div class="sync-level-three-envelope">' +
            '<div class="sync-scope-title">Reproducibility ' +
            'envelope (Level 3)</div>' +
            sFiles + '<div class="detail-note">' + sNote +
            '</div>' +
            _fsRenderArchiveConjunctNote(
                dictHealth.sState === "green", sState,
                dictArchiveInfo) +
            _fsRenderArchivedDoiRow(dictArchive.sArchivedDoi) +
            _fsRenderProofReceiptState(dictArchive.dictProofReceipt) +
            _fsRenderVerifyBeforePublishing(dictArchive) +
            _fsRenderCrossInstanceRemedy(
                dictArchive.dictCrossInstance) +
            _fsRenderPermanenceNote(
                dictArchive.sPermanence,
                "This project's Zenodo deposit",
                "promote-project-deposit") + '</div>';
    }

    function _flistPathsDriftedSinceTheVerify(
        sBadgeKey, listPaths,
    ) {
        /* Paths whose LIVE badge says "drifted" for this remote.
           Only "drifted": it is the one badge state that positively
           contradicts a recorded agreement. "unknown"/"not checked"
           contradict nothing (unchecked is never red), and "none"
           means different things per service. */
        return (listPaths || []).filter(function (sPath) {
            var dictBadges = VaibifyGitBadges.fdictGetBadgesForFile(
                sPath, "") || {};
            return dictBadges[sBadgeKey] === "drifted";
        });
    }

    function _fsDescribeStaleAgreement(iDriftedCount, sService) {
        /* The check stays -- a completed verify really did match --
           and this names what the check is silent about. The remedy
           differs per service, so the sentence does too. */
        var sRemedy = sService === "github"
            ? "Push, then verify."
            : "It re-agrees at your next published version.";
        return iDriftedCount + " file" +
            (iDriftedCount === 1 ? " has" : "s have") +
            " changed locally since the verify this \u2713 reports. " +
            sRemedy;
    }

    function _fdictMergedRemoteRow(dictArgs) {
        /* ONE row per remote, one cell per level (researcher's
           ruling, 2026-09-16, superseding the separate "Published
           envelope" section of 2026-08-26). The two sections shared
           their row titles, so the green Level 2 banner sat over red
           envelope badges with the explanation in a section the
           researcher had no reason to open. The Level 2 and Level 3
           verdicts stay separate CELLS backed by separate
           derivations -- merging the rows must never merge the
           levels. The Level 3 mark keeps the tri-state vocabulary:
           partial and unchecked map to "partial"/"unknown", never
           red -- red stays "checked and failing". */
        var dictHealth = _fdictEnvelopeRemoteRowHealth(
            dictArgs.bMatched, dictArgs.sBadgeKey,
            dictArgs.listEnvelope);
        var sLevelThreeMark = _fsApplyArchiveConjuncts(
            dictHealth.sState, dictArgs.dictArchiveInfo);
        var dictStateByLevel = {};
        dictStateByLevel[2] = _DICT_MARK_TO_LEVEL_STATE[
            _fsRemoteLevelTwoMark(dictArgs)] || "unknown";
        dictStateByLevel[3] = _DICT_MARK_TO_LEVEL_STATE[
            sLevelThreeMark] || "unknown";
        var dictArchive = dictArgs.dictArchiveInfo || {};
        /* A green cell standing on a cached verify, over live badges
           that contradict it, misread twice in one session (L2
           project.json after a directory align; the Zenodo twin of
           the same file). The verdict is the verify's to change --
           only a comparison moves a cell -- but the SILENCE is not:
           the row wears the drift where the check is. */
        var listDriftedSince = [];
        if (dictStateByLevel[2] === "attained" ||
                dictStateByLevel[3] === "attained") {
            listDriftedSince = _flistPathsDriftedSinceTheVerify(
                dictArgs.sBadgeKey,
                _flistSelectRemoteFiles(
                    dictArgs.sBadgeKey, dictArgs.listExcludePaths,
                ).concat(dictArgs.listEnvelope || []));
        }
        var listWarnings = [];
        if (_fbIsSandboxDeposit(dictArchive.sPermanence)) {
            listWarnings.push(S_SANDBOX_WARNING_TOOLTIP);
        }
        if ((dictArgs.dictAccessState || {}).sState === "not-public") {
            listWarnings.push("Not public: " +
                dictArgs.dictAccessState.sReason);
        }
        if (listDriftedSince.length > 0) {
            listWarnings.push(_fsDescribeStaleAgreement(
                listDriftedSince.length, dictArgs.sKey));
        }
        return {
            sKey: dictArgs.sKey, sTitle: dictArgs.sTitle,
            dictStateByLevel: dictStateByLevel,
            sWarning: listWarnings.join(" \u2014 "),
            // One verify answers both scopes in a single pass, so
            // one check pulses both cells: both really are being
            // re-asked.
            bChecking: _fbCheckIsRunning(dictArgs.dictCheck),
            fsDetail: function () {
                return _fsRenderMergedRemoteDetail(
                    dictArgs, dictHealth, sLevelThreeMark);
            }};
    }

    function _fsRemoteLevelTwoMark(dictArgs) {
        /* Two requirements per remote, answered by the backend's
           authorities: the copy matches, and a reader can retrieve it.
           Either one unknown -- a stale record, one about another
           remote, one written before vaibify asked what a reader is
           served, a withheld comparison -- is "?", never a count. A
           proven difference keeps the counts' partial/none split; a
           matching copy no reader can retrieve is half met. A hub that
           ships no states keeps the count-derived mark. */
        var dictCopy = dictArgs.dictCopyState;
        var dictAccess = dictArgs.dictAccessState;
        if (!dictCopy || !dictAccess) {
            return _fsSyncRowState(dictArgs.dictSync);
        }
        if (dictCopy.sState === "unknown" ||
                dictAccess.sState === "unknown") {
            return "unknown";
        }
        if (dictCopy.sState === "differs") {
            return _fsSyncRowState(dictArgs.dictSync) === "orange"
                ? "orange" : "red";
        }
        return dictAccess.sState === "public" ? "green" : "orange";
    }

    function _fsDescribeRemoteCopy(dictArgs) {
        // An unknown copy is described in the server's sentence --
        // "Not compared: ..." for a withheld or another remote's
        // comparison -- never as "0 of 0" or "N diverged".
        var dictCopy = dictArgs.dictCopyState;
        if (dictCopy && dictCopy.sState === "unknown" && dictCopy.sReason) {
            return dictCopy.sReason;
        }
        return _fsDescribeSyncState(dictArgs.dictSync);
    }

    var _DICT_READER_ACCESS_LABELS = {
        "public": "Public",
        "not-public": "Not public",
        "unknown": "Public access unknown",
    };

    function _fsRenderReaderAccessLine(dictAccess, dictCopy) {
        /* Whether a reader can retrieve this copy, with the backend's
           reason. Said once: when the copy is unknown for the same
           reason, the status line below already says it. */
        if (!dictAccess || !_DICT_READER_ACCESS_LABELS[dictAccess.sState]) {
            return "";
        }
        if (dictAccess.sState === "unknown" && dictCopy &&
                dictCopy.sReason === dictAccess.sReason) {
            return "";
        }
        return '<div class="requirement-row-access requirement-row-access-' +
            fnEscapeHtml(dictAccess.sState) + '">' +
            fnEscapeHtml(_DICT_READER_ACCESS_LABELS[dictAccess.sState] +
                " — " + (dictAccess.sReason || "")) + '</div>';
    }

    function _fsRenderMergedRemoteDetail(
        dictArgs, dictHealth, sLevelThreeMark,
    ) {
        /* The push button appears only on GitHub -- a Zenodo "sync"
           is a new immutable deposit version, its own deliberate act
           -- and only over files a push would actually fix: proven
           diverged or proven absent. Merely-unproven files want a
           verify, and pushing them would be acting on a claim nobody
           made (researcher-requested, 2026-09-02). */
        var sPush = "";
        if (dictArgs.sKey === "github" &&
                dictHealth.listNeedsPush.length > 0) {
            sPush = '<button type="button" class="btn ' +
                'wf-push-envelope" data-service="github" ' +
                'data-paths="' + fnEscapeHtml(
                    encodeURIComponent(JSON.stringify(
                        dictHealth.listNeedsPush))) + '">' +
                'Push changed files to GitHub</button> ';
        }
        var sActions = '<div class="requirement-row-actions">' +
            sPush +
            '<button type="button" class="btn wf-verify-remote" ' +
            'data-service="' + fnEscapeHtml(dictArgs.sKey) + '">' +
            'Verify now</button></div>';
        var sCheck = _fsDescribeCheck(dictArgs.dictCheck);
        var listDriftedSince = _flistPathsDriftedSinceTheVerify(
            dictArgs.sBadgeKey,
            _flistSelectRemoteFiles(
                dictArgs.sBadgeKey, dictArgs.listExcludePaths,
            ).concat(dictArgs.listEnvelope || []));
        var sStaleNote = listDriftedSince.length === 0 ? "" :
            '<div class="detail-note sync-stale-note">\u26a0 ' +
            fnEscapeHtml(_fsDescribeStaleAgreement(
                listDriftedSince.length, dictArgs.sKey)) + '</div>';
        return '<div class="requirement-row-detail">' +
            _fsRenderReaderAccessLine(
                dictArgs.dictAccessState, dictArgs.dictCopyState) +
            (sCheck
                ? '<div class="requirement-row-check">' +
                  fnEscapeHtml(sCheck) + '</div>'
                : '') +
            sStaleNote +
            '<div class="sync-level-two-files">' +
            '<div class="sync-scope-title">Published data ' +
            '(Level 2)</div>' +
            '<div class="requirement-row-status">' +
            fnEscapeHtml(_fsDescribeRemoteCopy(dictArgs)) +
            '</div>' +
            _fsRenderRemoteFileRows(
                dictArgs.sBadgeKey, dictArgs.listExcludePaths,
                dictArgs.setToggled) +
            '</div>' +
            _fsRenderEnvelopeLevelThreeHalf(
                dictArgs.sBadgeKey, dictArgs.listEnvelope,
                dictArgs.bMatched, dictHealth, sLevelThreeMark,
                dictArgs.dictArchiveInfo, dictArgs.sMatchedNote,
                dictArgs.sDivergedNote) +
            '<div class="requirement-row-howto">' +
            fnEscapeHtml(dictArgs.sHowto) + ' ' +
            '<a href="#" class="envelope-open-repos">' +
            'Open the Repos panel</a></div>' +
            sActions + (dictArgs.sInformationalHtml || '') + '</div>';
    }

    function _fsRenderDeterminismFooter(dictDetail) {
        /* Deleting is all-or-nothing on the whole block, so it is a
           SECTION action rather than one per question — there is no
           such thing as deleting one third of a declaration.

           It lives here because the rewrite that split the section
           into three rows deleted it along with the single-row form it
           had been attached to, leaving the researcher no way to
           withdraw a declaration the route still accepts
           (caught by tests/browser/testDestructiveActionsLookDestructive.py). */
        if (!dictDetail.dictDeterminism) return "";
        return '<div class="determinism-section-footer">' +
            _fsRenderActionButton("delete-determinism", "",
                "Delete all answers…", true) + '</div>';
    }

    function _flistDeterminismRows(dictDetail) {
        /* One row per QUESTION the gate asks -- one since 2026-10-17.
           The labels, the question and every choice's words come from
           the BACKEND, beside the gate that asks them. A second copy
           here would be a second account of what is being asked. */
        /* An empty list means the payload predates the per-question
           shape (or the poll shipped no envelope at all). Rendering
           NO rows is right: an older form submitted key names this
           build no longer reads, so offering it would be a Save button
           that quietly does nothing. */
        var listQuestions = dictDetail.listDeterminismQuestions || [];
        return listQuestions.map(function (dictQuestion) {
            return {
                sKey: "determinism-" + dictQuestion.sKey,
                iLevel: 3,
                sTitle: dictQuestion.sLabel,
                sState: dictQuestion.bAnswered ? "green" : "red",
                fsDetail: function () {
                    return _fsRenderDeterminismQuestionDetail(
                        dictQuestion, dictDetail);
                }};
        });
    }


    function _fsDescribeDeterminismAnswer(dictQuestion) {
        /* The choice in its own words, and the profile it recorded --
           the ID a reproduction replays. */
        var listMatching = (dictQuestion.listChoices || []).filter(
            function (dictChoice) {
                return dictChoice.sAnswer === dictQuestion.sAnswer;
            });
        var sLabel = listMatching.length
            ? listMatching[0].sLabel : dictQuestion.sAnswer;
        if (dictQuestion.sValue) {
            return sLabel + " (execution profile " +
                dictQuestion.sValue + ")";
        }
        return sLabel;
    }

    function _fsRenderDeterminismQuestionDetail(
        dictQuestion, dictDetail,
    ) {
        /* The question in plain words, then the answer or the
           controls to give one. No key names: a researcher is being
           asked about their work, not about a schema. */
        var sHtml = '<div class="requirement-row-detail">' +
            '<div class="requirement-row-status">' +
            fnEscapeHtml(dictQuestion.sQuestion) + '</div>' +
            _fsRenderDeterminismWhy(dictQuestion);
        if (dictQuestion.bAnswered) {
            sHtml += '<div class="determinism-answer">Your answer: ' +
                fnEscapeHtml(
                    _fsDescribeDeterminismAnswer(dictQuestion)) +
                '</div>';
        }
        sHtml += _fsRenderMathsLibraryEvidence(dictDetail);
        return sHtml +
            _fsRenderDeterminismQuestionForm(dictQuestion, dictDetail) +
            _fsRenderDeterminismScanHint(dictDetail) + '</div>';
    }

    function _fdictSyncRow(sTitle, sKey, dictSync, sBadgeKey, sHowto,
                           sExtraHtml, listExcludePaths, dictCheck,
                           setToggled) {
        // Every sync row carries a Verify-now button: the row reports
        // the last verify result, so the action that moves it to the
        // passing state must be reachable from the row itself, not
        // hidden behind a panel the how-to text points at.
        var sVerifyButton = '<div class="requirement-row-actions">' +
            '<button type="button" class="btn wf-verify-remote" ' +
            'data-service="' + fnEscapeHtml(sKey) + '">' +
            'Verify now</button></div>';
        return {
            sKey: sKey, sTitle: sTitle, iLevel: 2,
            // The light keeps reporting the last completed verify
            // while a check runs. Only the PULSE says "asking now" —
            // a running check has proven nothing yet, so it must not
            // move the colour in either direction.
            sState: _fsSyncRowState(dictSync),
            bChecking: _fbCheckIsRunning(dictCheck),
            fsDetail: function () {
                return _fsRenderSyncRequirementDetail(
                    dictSync, sBadgeKey, sHowto,
                    sVerifyButton + (sExtraHtml || ""),
                    listExcludePaths, dictCheck, setToggled);
            }};
    }

    function _fdictNotApplicableRow(sTitle, sKey, sExplanation) {
        return {
            sKey: sKey, sTitle: sTitle, iLevel: 2,
            sState: "not-applicable",
            fsDetail: function () {
                return _fsRenderPlainDetail(
                    "Not required for this project.", sExplanation);
            }};
    }

    function _fsRenderInformationalFileBlock(
        listNotRequired, sBadgeKey,
    ) {
        /* The compared-not-required files, on their own and SAID to
           be informational. They are compared -- their badges are
           real -- but no criterion requires them, so leaving them in
           the Level 2 list put a red badge under a green cell with
           nothing explaining the pair. Both facts are stated where
           the badge is. */
        if (!listNotRequired || !listNotRequired.length) return "";
        /* "never a requirement" overclaimed: it is true of THIS
           comparison and false of the attestation, whose Level 3
           criterion is judged inside the Zenodo archive -- and a
           researcher read the old title as "the attestation is not
           an L3 blocker" within a day (2026-09-16). The title now
           names the comparison, and the note says where the real
           requirement lives. */
        var sHtml = '<div class="informational-files-block">' +
            '<div class="informational-files-title">' +
            'Informational — this comparison gates nothing</div>';
        for (var i = 0; i < listNotRequired.length; i++) {
            sHtml += _fsRenderFileRowWithBadges(
                listNotRequired[i], [sBadgeKey]);
        }
        return sHtml + '<div class="informational-files-note">' +
            'These badges compare your local copies with this ' +
            'remote, and a difference here never lowers a PROOF ' +
            'level; they re-sync with the next push or deposit ' +
            'version. The rebuild attestation IS a Level 3 ' +
            'requirement — judged inside the Zenodo archive (does ' +
            'the archived attestation cover the archived manifest), ' +
            "on that row's Level 3 cell, not by this comparison. " +
            'The AI-provenance stamp gates nothing anywhere.' +
            '</div></div>';
    }

    /* The ordering graph names the endgame's publication criteria
       by their own keys; the merged rows answer to their sync
       identity. ONE map, so the arrow target, the blocked-map
       lookup, the DOM anchor and the expansion key cannot disagree
       about where a criterion lives. */
    var _DICT_ORDERING_ROW_HOMES = {
        envelopeMirror: "github",
        envelopeArchive: "zenodo",
    };

    function _fdictHomeOrderingTarget(dictNextStep) {
        if (!dictNextStep || !dictNextStep.sRowKey) {
            return dictNextStep || null;
        }
        return {
            sRowKey: _DICT_ORDERING_ROW_HOMES[dictNextStep.sRowKey] ||
                dictNextStep.sRowKey,
            sReason: dictNextStep.sReason || "",
            listBlockedRowKeys:
                (dictNextStep.listBlockedRowKeys || []).map(
                    function (sRowKey) {
                        return _DICT_ORDERING_ROW_HOMES[sRowKey] ||
                            sRowKey;
                    }),
        };
    }

    function _fdictHomeBlockedRows(dictBlockedRows) {
        var dictHomed = {};
        Object.keys(dictBlockedRows || {}).forEach(function (sRowKey) {
            dictHomed[_DICT_ORDERING_ROW_HOMES[sRowKey] || sRowKey] =
                dictBlockedRows[sRowKey];
        });
        return dictHomed;
    }

    function _flistPublishedCopiesRows(
        dictDetail, dictChecks, setToggled,
    ) {
        var dictSyncs = dictDetail.dictRemoteSyncs || {};
        var dictCopyStates = dictDetail.dictPublishedCopyStates || {};
        var dictAccessStates = dictDetail.dictPublicAccessStates || {};
        var listEnvelope = dictDetail.listLevel3EnvelopePaths || [];
        var listNotRequired =
            dictDetail.listComparedNotRequiredPaths || [];
        // Excluded from the Level 2 file lists for the same reason
        // the envelope is: a researcher scanning for why their DATA
        // is unpublished must not find a file no criterion requires
        // among the answers. The envelope renders in the row's own
        // Level 3 half; the not-required files in the informational
        // block.
        var listExclude = listEnvelope.concat(listNotRequired);
        return [
            _fdictMergedRemoteRow({
                sKey: "github", sTitle: "GitHub mirror",
                sBadgeKey: "sGithub",
                dictSync: dictSyncs.github,
                dictCopyState: dictCopyStates.github,
                dictAccessState: dictAccessStates.github,
                sHowto: "Push with Sync → Push to GitHub, then " +
                    "Verify now.",
                sInformationalHtml: _fsRenderInformationalFileBlock(
                    listNotRequired, "sGithub"),
                listEnvelope: listEnvelope,
                listExcludePaths: listExclude,
                dictCheck: _fdictCheckForService(dictChecks, "github"),
                dictArchiveInfo: null,
                bMatched: dictDetail.bEnvelopeInGithubMirror === true,
                setToggled: setToggled,
                sMatchedNote:
                    'The published reproduce script, manifest, ' +
                    'dependency lock, environment snapshot and ' +
                    'Dockerfile match the copies in this repository.',
                sDivergedNote:
                    'One of the envelope files differs from the copy ' +
                    'on GitHub, or has not been compared with it. A ' +
                    'third party reproducing from the published ' +
                    'repository would not be running what you ran. ' +
                    'Commit and push the current envelope, then ' +
                    'verify.',
            }),
            _fdictMergedRemoteRow({
                sKey: "zenodo", sTitle: "Zenodo archive",
                sBadgeKey: "sZenodo",
                dictSync: dictSyncs.zenodo,
                dictCopyState: dictCopyStates.zenodo,
                dictAccessState: dictAccessStates.zenodo,
                sHowto: "Publish with Sync → Archive to Zenodo, " +
                    "then Verify now.",
                sInformationalHtml: _fsRenderInformationalFileBlock(
                    listNotRequired, "sZenodo"),
                listEnvelope: listEnvelope,
                listExcludePaths: listExclude,
                dictCheck: _fdictCheckForService(dictChecks, "zenodo"),
                dictArchiveInfo: _fdictProjectArchiveInfo(dictDetail),
                bMatched: dictDetail.bEnvelopeInZenodoArchive === true,
                setToggled: setToggled,
                sMatchedNote:
                    'The envelope files are in the Zenodo archive ' +
                    'under a DOI. Zenodo versions are immutable, so ' +
                    'this cell goes red after any envelope change ' +
                    'and comes back at your next published version ' +
                    '\u2014 Level 3 describes a published release, ' +
                    'not the working tree.',
                sDivergedNote:
                    'One of the envelope files is not in the Zenodo ' +
                    'archive, differs from the archived copy, or has ' +
                    'not been compared with it. The DOI a reader ' +
                    'resolves in ten years must carry what they need ' +
                    'to re-run this project. Publish a new deposit ' +
                    'version containing the envelope (or declare the ' +
                    'Zenodo record that already holds it), then ' +
                    'verify.' +
                    // The ORDER, said here because this is the row
                    // that costs a DOI and the one a researcher
                    // reaches it from. Zenodo versions are immutable,
                    // so a deposit made at Level 2 cannot gain the
                    // attestation later -- and the attestation does
                    // not exist until the rerun has run. Getting this
                    // wrong costs a published version, which is the
                    // one mistake on this ladder that cannot be
                    // undone.
                    ' Order matters: deposit the environment image ' +
                    'and run Verify Level 3 FIRST, so the ' +
                    'attestation exists and is committed, then ' +
                    'publish the Zenodo version that carries the ' +
                    'envelope and the attestation together. Later ' +
                    're-verifies that change only the timestamp do ' +
                    'not need another version \u2014 the archived ' +
                    'attestation is checked against the archived ' +
                    'manifest, not against your local file.',
            }),
            _fdictOverleafRow(
                dictDetail, dictSyncs, dictChecks, setToggled),
            _fdictArxivRow(
                dictDetail, dictSyncs, dictChecks, setToggled),
        ];
    }

    function _fdictOverleafRow(
        dictDetail, dictSyncs, dictChecks, setToggled,
    ) {
        if (dictDetail.bOverleafBound !== true) {
            // The backend exempts figure freezing from Level 2 when
            // no manuscript is bound (levelGates), so a data-only
            // workflow must not surface a fake gap here.
            return _fdictNotApplicableRow("Overleaf manuscript",
                "overleaf",
                "No Overleaf project is bound. To publish " +
                "manuscript figures, open the Repos panel and " +
                "choose Push to Overleaf — it will prompt to " +
                "connect the project.");
        }
        return _fdictSyncRow("Overleaf manuscript", "overleaf",
            dictSyncs.overleaf, "sOverleaf",
            "Only figure files (.pdf, .png, …) travel to the " +
            "manuscript. Push figures from the Repos panel — a " +
            "successful push re-verifies this row automatically.",
            "", null,
            _fdictCheckForService(dictChecks, "overleaf"),
            setToggled);
    }

    var _S_ARXIV_CONFIG_BUTTON =
        '<div class="requirement-row-actions">' +
        '<button type="button" class="btn wf-open-arxiv-config">' +
        'Configure arXiv…</button></div>';

    function _fdictArxivRow(
        dictDetail, dictSyncs, dictChecks, setToggled,
    ) {
        // The arXiv criterion is opt-in: recording an ID claims
        // correspondence with the posted e-print, so the claim is
        // checked; without one the row is neutral ("not tracked"),
        // never red and never a green check (levelGates).
        if (dictDetail.bArxivConfigured === true) {
            return _fdictSyncRow("arXiv submission", "arxiv",
                dictSyncs.arxiv, "sArxiv",
                "The posted e-print's figures must match the " +
                "frozen Overleaf figures.", _S_ARXIV_CONFIG_BUTTON,
                null, _fdictCheckForService(dictChecks, "arxiv"),
                setToggled);
        }
        return _fdictArxivNotTrackedRow(
            dictDetail.bOverleafBound === true);
    }

    function _fdictArxivNotTrackedRow(bOverleafBound) {
        var sHowto = bOverleafBound
            ? "Optional: after posting the manuscript to arXiv, " +
              "record its ID here to verify the e-print's figures " +
              "match the frozen figures. Not required for Level 2."
            : "Optional, once an Overleaf manuscript is bound and " +
              "figures are pushed: record the posted e-print's ID " +
              "to verify its figures. Not required for Level 2.";
        return {
            sKey: "arxiv", sTitle: "arXiv submission", iLevel: 2,
            sState: "not-applicable",
            fsDetail: function () {
                return '<div class="requirement-row-detail">' +
                    '<div class="requirement-row-status">' +
                    'Not tracked — optional.</div>' +
                    '<div class="requirement-row-howto">' +
                    fnEscapeHtml(sHowto) + '</div>' +
                    (bOverleafBound ? _S_ARXIV_CONFIG_BUTTON : "") +
                    '</div>';
            }};
    }

    function _fsRenderDeclaredModelLine(dictModel) {
        // One declared model on one line; the View Declaration dialog
        // carries every field.
        return '<div class="detail-item declared-model-row">' +
            '<span class="detail-text">' + fnEscapeHtml(
                (dictModel.sVendor || "?") + " · " +
                (dictModel.sModelId || "?") + " · " +
                (dictModel.sUseStartDate || "?") + " to " +
                (dictModel.sUseEndDate || "?") + " · " +
                (dictModel.bOpenWeights === true
                    ? "open weights" : "closed weights")) +
            '</span></div>';
    }

    function _fsRenderAiModelsDetail(dictDetail) {
        // The declarations, the backend's own words for anything that
        // keeps the row red, and the two ways in: read it, or change it.
        var listModels = ((dictDetail.dictAiProvenance || {})
            .listDeclaredModels) || [];
        var listIssues = dictDetail.listAiModelDeclarationIssues || [];
        var sIssues = listIssues.length === 0 ? "" :
            '<div class="requirement-row-status">' +
            fnEscapeHtml(listIssues.join(" ")) + '</div>';
        var sButtons = listModels.length === 0
            ? '<button type="button" class="btn wf-action-caution ' +
              'wf-edit-ai-declaration">Declare Model</button>'
            : '<button type="button" class="btn ' +
              'wf-view-ai-declaration">View Declaration</button>' +
              '<button type="button" class="btn wf-action-caution ' +
              'wf-edit-ai-declaration">Edit Declaration</button>';
        return '<div class="requirement-row-detail">' +
            listModels.map(_fsRenderDeclaredModelLine).join("") +
            sIssues +
            '<div class="requirement-row-howto">Declare every AI model ' +
            'used on this project, one per entry. A closed-weights ' +
            'model passes by declaration; an open-weights model also ' +
            'names where its weights live and their revision hash.' +
            '</div><div class="requirement-row-actions">' + sButtons +
            '</div></div>';
    }

    function _fsRenderProjectInstructionsDetail(dictDetail) {
        // The project's standing agent instructions, a user-owned file
        // with the usual published-copy badges, and a note on the
        // machine-owned workspace prompt beside it.
        var sContextRow = dictDetail.bProjectContextFileExists === true
            ? _fsRenderFileRowWithBadges(
                ".vaibify/AGENTS.md", ["sGithub", "sZenodo"])
            : VaibifyProjectContext.fsRenderMissingContextRow(
                dictDetail);
        return '<div class="requirement-row-detail">' + sContextRow +
            '<div class="requirement-row-howto">Optional — never ' +
            'counts toward a level. The workspace prompt ' +
            '(/workspace/CLAUDE.md) is generated by vaibify at ' +
            'container start and is read-only; both prompt hashes ' +
            'are captured into the provenance stamp.</div></div>';
    }

    function _fsPromptRecordWarning(dictRecord) {
        // What the ⚠ beside the row title says. An optional row may
        // never paint its level cell red or orange, so this is where
        // "needs you" lives.
        if (dictRecord.bEnabled !== true) return "";
        if (dictRecord.bChainIntact === false) {
            return "The capture hash chain is broken: a capture record " +
                "was edited or removed.";
        }
        if (dictRecord.bFirstCaptureReviewed !== true &&
                (dictRecord.iSessionCount || 0) > 0) {
            return "First capture awaiting your review.";
        }
        return "";
    }

    function _fsRenderPromptRecordDetail(dictDetail) {
        var dictRecord = dictDetail.dictPromptRecord || {};
        if (dictRecord.bEnabled !== true) {
            return '<div class="requirement-row-detail">' +
                '<div class="requirement-row-status">Recording is off ' +
                '— optional, never counts toward a level.</div>' +
                '<div class="requirement-row-actions"><button ' +
                'type="button" class="btn wf-open-prompt-record">' +
                'Set up recording</button>' +
                ((dictRecord.iSessionCount || 0) > 0
                    ? _S_VIEW_RECORD_BUTTON : '') + '</div></div>';
        }
        var listStatus = [
            "Recording · " + (dictRecord.iSessionCount || 0) +
                " session(s) · " + (dictRecord.iRedactionTotal || 0) +
                " redaction(s)" +
                (dictRecord.bFirstCaptureReviewed === true
                    ? " · first capture approved." : "."),
        ];
        if ((dictRecord.iSessionsOutsideProject || 0) > 0) {
            listStatus.push(dictRecord.iSessionsOutsideProject +
                " session(s) started outside this project's folder " +
                "are not recorded; start the agent from inside the " +
                "project folder to record it.");
        }
        if (dictRecord.bGapPresent === true) {
            listStatus.push("Coverage has gaps: time between " +
                "recorded intervals was not monitored.");
        }
        if (dictDetail.sReplayAxisState === "untracked") {
            listStatus.push("Counts as a recorded development " +
                "history once the AI models and Personal AI " +
                "Configuration rows are complete.");
        }
        return '<div class="requirement-row-detail">' +
            listStatus.map(function (sLine) {
                return '<div class="requirement-row-status">' +
                    fnEscapeHtml(sLine) + '</div>';
            }).join("") +
            '<div class="requirement-row-actions">' + _S_VIEW_RECORD_BUTTON +
            (_fsPromptRecordWarning(dictRecord) ===
                "First capture awaiting your review."
                ? '<button type="button" class="btn wf-action-caution ' +
                  'wf-review-prompt-record">Review &amp; Approve</button>'
                : '') +
            '<button type="button" class="btn wf-open-prompt-record">' +
            'Recording settings</button></div></div>';
    }

    var _S_VIEW_RECORD_BUTTON = '<button type="button" class="btn ' +
        'wf-view-prompt-record">View Record</button>';

    function _fsSupervisionWarning(dictSupervision) {
        // Permanent flags and broken chains outlive the switch that
        // raised them: supervision turned off must not hide what it
        // found, so they are checked before whether it is on.
        if ((dictSupervision.iFlagCount || 0) > 0) {
            return dictSupervision.iFlagCount + " permanent supervision " +
                "flag(s).";
        }
        if (dictSupervision.bFlagChainIntact === false ||
                dictSupervision.bEventChainIntact === false ||
                dictSupervision.bPersistedFlagCountMatches === false) {
            return "The supervision evidence does not check out.";
        }
        if (dictSupervision.bEnabled === true &&
                dictSupervision.bClean !== true) {
            return "The supervision evidence does not check out.";
        }
        return "";
    }

    function _fsRenderSupervisionDetail(dictDetail) {
        // The watchdog on its own row. Turning it on needs the record
        // on and approved, and the row says so rather than offering a
        // button the server would refuse.
        var dictSupervision = dictDetail.dictSupervision || {};
        var dictRecord = dictDetail.dictPromptRecord || {};
        var bOn = dictSupervision.bEnabled === true;
        var bEligible = dictRecord.bEnabled === true &&
            dictRecord.bFirstCaptureReviewed === true;
        var sFlags = (dictSupervision.listFlags || []).map(
            function (dictFlag) {
                return '<div class="detail-item">' + fnEscapeHtml(
                    (dictFlag.sTimestampUtc || "") + " — " +
                    (dictFlag.sFlagKind || "") + ": " +
                    (dictFlag.sDetail || "")) + '</div>';
            }).join("");
        var sAction = bOn
            ? '<button type="button" class="btn wf-toggle-supervision" ' +
              'data-supervision="off">Turn off Supervised mode</button>'
            : bEligible
                ? '<button type="button" class="btn wf-toggle-supervision"' +
                  ' data-supervision="on">Turn on Supervised mode</button>'
                : '<div class="requirement-row-howto">Available once the ' +
                  'Prompt Record is on and its first capture approved.' +
                  '</div>';
        return '<div class="requirement-row-detail">' +
            '<div class="requirement-row-status">Supervised mode is ' +
            (bOn ? 'on' : 'off') + ' — optional, never counts toward a ' +
            'level.</div>' + _fsRenderSupervisionChip(dictDetail) +
            sFlags + '<div class="requirement-row-howto">The watchdog ' +
            'attributes every repository change to a recorded action ' +
            'channel and permanently flags changes with no recorded ' +
            'cause. Terminal sessions are recorded as a channel ' +
            '(open/close), not keystroke content.</div>' +
            '<div class="requirement-row-actions">' + sAction +
            '</div></div>';
    }

    function _fsRenderSupervisionChip(dictDetail) {
        // A permanent red chip: unattributed changes, a broken chain,
        // or a persisted count that disagrees with the evidence render
        // until dealt with outside the tool — never silently cleared,
        // and never conditional on any other panel's state.
        var dictSupervision = dictDetail.dictSupervision || {};
        var sChip = "";
        if (dictSupervision.bFlagChainIntact === false) {
            sChip += _fsSupervisionChipLine('Supervision flag chain ' +
                'BROKEN — a permanent flag was edited or removed.');
        }
        if (dictSupervision.bEventChainIntact === false) {
            sChip += _fsSupervisionChipLine('Recorded-event chain ' +
                'BROKEN — the attribution log was edited or ' +
                'truncated.');
        }
        if (dictSupervision.bPersistedFlagCountMatches === false) {
            sChip += _fsSupervisionChipLine('Supervision flag count ' +
                'disagrees with the recorded flags — records were ' +
                'removed.');
        }
        if (dictSupervision.bClockSkewSuspected === true) {
            sChip += _fsSupervisionChipLine('Container and host ' +
                'clocks disagree — attribution may be unreliable.');
        }
        if ((dictSupervision.iFlagCount || 0) > 0) {
            sChip += _fsSupervisionChipLine(
                dictSupervision.iFlagCount + ' permanent ' +
                'supervision flag(s) — see Prompt Record.');
        }
        return sChip;
    }

    function _fsSupervisionChipLine(sMessage) {
        return '<div class="requirement-row-status ' +
            'supervision-flag-chip">' + fnEscapeHtml(sMessage) +
            '</div>';
    }

    function _fdictOptionalAiRow(sKey, sTitle, bMet, sWarning, fsDetail) {
        /* An optional row never counts toward its level and never
           shows red: unmet is the neutral dash, met is green -- the
           rule the PROOF tab applies to these same rows -- and anything
           that needs the researcher is the ⚠ beside the title.
           _fdictGroupStateByLevel leaves bOptional rows out, so the
           block's L2 cell and the rows it counts fail on the same set. */
        return {
            sKey: sKey, sTitle: sTitle, bOptional: true,
            dictStateByLevel: {2: bMet ? "attained" : "not-applicable"},
            dictReasonByLevel: {2: "optional, never counts toward " +
                "Level 2" + (sWarning ? " — " + sWarning : "")},
            sWarning: sWarning,
            fsDetail: fsDetail,
        };
    }

    function _flistAiRows(dictDetail) {
        // Two Level 2 declarations, then three optional records. The
        // AI Declaration sign-off is deliberately NOT a row here: it is
        // a step, its state lives on the step's own row, and a
        // project-level copy double-counted it (2026-08-27 ruling).
        var dictRecord = dictDetail.dictPromptRecord || {};
        var dictSupervision = dictDetail.dictSupervision || {};
        return [
            {sKey: "aiModels", iLevel: 2, sTitle: "AI models",
             sState: _fsLightStateFromBoolean(
                 dictDetail.bAiModelsDeclared === true),
             dictReasonByLevel: {2: (
                 dictDetail.listAiModelDeclarationIssues || []).join(" ")},
             fsDetail: function () {
                 return _fsRenderAiModelsDetail(dictDetail);
             }},
            {sKey: "personalLayer", iLevel: 2,
             sTitle: "Personal AI Configuration",
             sState: _fsLightStateFromBoolean(
                 dictDetail.bPersonalLayerDeclared === true),
             fsDetail: function () {
                 return VaibifyPersonalLayer
                     .fsRenderPersonalLayerDetail(dictDetail);
             }},
            _fdictOptionalAiRow("projectInstructions",
                "Project instructions",
                dictDetail.bProjectContextFileExists === true, "",
                function () {
                    return _fsRenderProjectInstructionsDetail(dictDetail);
                }),
            _fdictOptionalAiRow("promptRecord", "Prompt Record",
                dictRecord.bEnabled === true &&
                    dictRecord.bFirstCaptureReviewed === true &&
                    dictRecord.bChainIntact !== false,
                _fsPromptRecordWarning(dictRecord),
                function () {
                    return _fsRenderPromptRecordDetail(dictDetail);
                }),
            _fdictOptionalAiRow("supervision", "Supervised mode",
                dictSupervision.bEnabled === true &&
                    dictSupervision.bClean === true,
                _fsSupervisionWarning(dictSupervision),
                function () {
                    return _fsRenderSupervisionDetail(dictDetail);
                }),
        ];
    }

    var _DICT_PROMOTION_ACTION_LABELS = {
        resume: "Finish publishing",
        adopt: "Record the published DOI",
        discard: "Discard this promotion\u2026",
    };

    var _DICT_PROMOTION_ACTION_NAMES = {
        resume: "resume-promotion",
        adopt: "adopt-promotion",
        discard: "discard-promotion",
    };

    function _flistPendingPromotionRows(dictDetail) {
        /* One row per interrupted promotion, surfaced on LOAD. A
           promotion mints a permanent DOI in the middle of a long
           upload, and a minted DOI nobody wrote down cannot be
           recovered by guessing — so this must not depend on the
           researcher having kept a failed request's toast.

           The row offers NOTHING until a reconcile has asked Zenodo.
           Vaibify does not know whether the draft holds two files or
           five, nor whether a publish that never returned
           nevertheless succeeded; the actions come from Zenodo's
           answer, never from the local record. */
        var listPending = dictDetail.listPendingPromotions || [];
        return listPending.map(function (dictPending) {
            return {
                sKey: "promotion-" + dictPending.sPromotionId,
                iLevel: 3,
                sTitle: dictPending.sLane === "completion"
                    ? "Interrupted completion version"
                    : "Interrupted promotion (" +
                      (dictPending.sLane === "project"
                          ? "project deposit" : "environment archive") +
                      ")",
                sState: "orange",
                sWarning: dictPending.sLane === "completion"
                    ? "A completion version did not finish"
                    : "A promotion did not finish",
                fsDetail: function () {
                    return _fsRenderPendingPromotionDetail(dictPending);
                }};
        });
    }

    function _fsRenderPendingPromotionDetail(dictPending) {
        var dictOutcome = _DICT_PROMOTION_OUTCOMES[
            dictPending.sPromotionId] || null;
        var sHtml = '<div class="requirement-row-detail">' +
            '<div class="requirement-row-status">' +
            fnEscapeHtml(
                (dictPending.sLane === "completion"
                    ? "A completion version of the latest archive " +
                      "started on "
                    : "A promotion to production Zenodo started on ") +
                (dictPending.sStartedIso || "an unrecorded date") +
                " and did not finish. " +
                (dictPending.iDepositId
                    ? "It had created deposit " +
                      dictPending.iDepositId + " on Zenodo, so only " +
                      "Zenodo can say what became of it."
                    : "No deposit was created, so nothing on Zenodo " +
                      "was touched.")) +
            '</div>';
        if (!dictOutcome) {
            return sHtml + _fsRenderActionButton(
                "reconcile-promotion", dictPending.sPromotionId,
                "Ask Zenodo what happened") + '</div>';
        }
        sHtml += '<div class="detail-note">' +
            fnEscapeHtml(dictOutcome.sMessage) + '</div>';
        var listActions = dictOutcome.listActions || [];
        if (!listActions.length) {
            /* Every outcome that offers nothing says so out loud.
               `unknown` in particular KEEPS the record: a question
               nobody answered is not a "no", and discarding on it
               would throw away the only handle on a DOI that may
               exist. */
            return sHtml + '<div class="permanence-warning">' +
                fnEscapeHtml(
                    "Vaibify offers no action on this outcome. The " +
                    "record is kept.") + '</div></div>';
        }
        for (var i = 0; i < listActions.length; i++) {
            sHtml += _fsRenderActionButton(
                _DICT_PROMOTION_ACTION_NAMES[listActions[i]],
                dictPending.sPromotionId,
                _DICT_PROMOTION_ACTION_LABELS[listActions[i]],
                listActions[i] === "discard");
        }
        return sHtml + '</div>';
    }

    /* Reconcile answers are held here rather than on the poll payload:
       they are the result of ASKING Zenodo, which costs a network
       call, so the poll must not imply one happened. Cleared on
       workflow reset like every other view state. */
    var _DICT_PROMOTION_OUTCOMES = {};

    function fnRecordPromotionOutcome(sPromotionId, dictOutcome) {
        _DICT_PROMOTION_OUTCOMES[sPromotionId] = dictOutcome;
    }

    function _flistAttestationRows(dictDetail, dictContext) {
        // A rerun takes as long as the workflow does, so while one is
        // live the row PULSES and goes orange. That is a claim about
        // ACTIVITY, and it is why this row may move its colour where a
        // remote badge may not: a remote's colour encodes a comparison
        // RESULT, so moving it mid-check would assert something the
        // check has not earned. Here orange asserts only "running",
        // which is observable, and the row text says so too, so the
        // colour is never the only signal. Do not "make these
        // consistent" in either direction.
        var bVerificationRunning =
            dictDetail.bRebuildAttestationRunning === true;
        /* A reader's verification writes a reproduction record and can
           never change the author's attestation this row describes, so
           it does not pulse the row (researcher-reported, 2026-10-13).
           Until the run has asked git which record it writes, it may
           still be this one, so the row pulses. */
        var bRunning = bVerificationRunning &&
            dictDetail.sRunningRecordKind !== "reproduction";
        /* A CURRENT attestation, and nothing else. The combined
           sandbox gate used to hang here: it classifies TWO deposits,
           so a sandbox PROJECT deposit reddened this row -- whose
           only button re-runs a verification that was never the
           problem -- while a sandbox IMAGE deposit left the
           Environment archive row green. Each archive now carries its
           own permanence on its own row, beside its own Make
           Permanent button. */
        return [
            {sKey: "rebuildAttestation", iLevel: 3,
             sTitle: "Rebuild attestation",
             sState: bRunning ? "running" : _fsLightStateFromBoolean(
                 dictDetail.bRebuildAttestationCurrent === true),
             bChecking: bRunning,
             fsDetail: function () {
                 /* "On file" earns a way to OPEN the file: the row
                    asserted a record existed and offered no way to
                    read it (researcher-requested, 2026-09-02). The
                    button renders whenever any attestation exists —
                    current, stale, or failed — because a failed or
                    stale record is exactly the one a researcher
                    wants to inspect. */
                 var bViewable = !bRunning && (
                     dictDetail.bRebuildAttestationCurrent === true ||
                     Boolean(dictDetail.dictRebuildAttestation));
                 return '<div class="requirement-row-detail">' +
                     '<div class="requirement-row-status">' +
                     fnEscapeHtml(_fsDescribeAttestation(
                         dictDetail, bRunning)) + '</div>' +
                     _fsRenderAttestationFailure(dictDetail, bRunning) +
                     _fsRenderNoVerdictNote(dictDetail) +
                     (bVerificationRunning ? "" : _fsRenderActionButton(
                         "verify-l3", "",
                         "Verify Level 3 reproducibility")) +
                     (bViewable
                         ? ' <button type="button" class="btn ' +
                           'wf-view-attestation">View attestation' +
                           '</button>'
                         : "") +
                     _fsRenderAttestationGithubNudge(dictDetail) +
                     '</div>';
             }},
        ];
    }

    function _fsRenderNoVerdictNote(dictDetail) {
        /* WHY the last attempt established nothing. The backend has
           recorded this all along and only the PROOF tab rendered it,
           so a researcher working here watched the marker pulse, stop,
           and say nothing -- twice, before they asked
           (researcher-reported, 2026-09-15).

           Deliberately NOT a failure: nothing was attested and the
           Level 3 state is unchanged, so the row's own colour must not
           move. This is the missing sentence, not a new verdict. */
        var dictNoVerdict = dictDetail.dictLastNoVerdict || null;
        if (!dictNoVerdict) return "";
        var listReasons = dictNoVerdict.listReasons || [];
        if (!listReasons.length) return "";
        return '<div class="attestation-no-verdict">' +
            '<strong>' + fnEscapeHtml(
                "The last attempt reached no verdict, so nothing was "
                + "attested and your Level 3 status is unchanged.") +
            '</strong><ul>' +
            listReasons.map(function (sReason) {
                return "<li>" + fnEscapeHtml(sReason) + "</li>";
            }).join("") + '</ul></div>';
    }

    /* GitHub's mark, inline so the nudge needs no network and no
       asset: an artifact page that could not load it would show a
       broken image beside a sentence about publishing. */
    var _S_OCTOCAT_SVG =
        '<svg class="attestation-nudge-mark" viewBox="0 0 16 16" ' +
        'width="16" height="16" aria-hidden="true" fill="currentColor">' +
        '<path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 ' +
        '7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53' +
        '-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01' +
        '-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52' +
        '.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82' +
        '-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32' +
        '-.27 2-.27s1.36.09 2 .27c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16' +
        ' 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 ' +
        '3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46' +
        '.55.38A8.013 8.013 0 0 0 16 8c0-4.42-3.58-8-8-8Z"/></svg>';

    function _fsRenderAttestationGithubNudge(dictDetail) {
        /* An ENCOURAGEMENT, never a requirement, and the wording has
           to carry that or the row grows a criterion the gates do not
           have. The archive copy is what Level 3 asks for, because a
           repository can be renamed, made private or deleted and so
           cannot support a permanence claim; the GitHub copy is
           simply the one a reader who clones the repo will look for.

           Rendered only beside a CURRENT attestation: nudging someone
           to publish a stale or failed record would be asking them to
           publish a claim about bytes they no longer have.

           The three states of dictAttestationPublication are kept
           apart. `false` is "we compared and it is not there";
           `null` is "no verify has looked" -- pressing someone about
           a file the hub has never searched for is the same overreach
           as claiming it is published. */
        if (dictDetail.bRebuildAttestationCurrent !== true) return "";
        var dictWhere = dictDetail.dictAttestationPublication || {};
        var sPath = dictDetail.sAttestationRepoPath || "";
        // The octocat was decorative: it named the problem beside the
        // only place a researcher reads about the attestation, and
        // the fix lived in another block entirely. Rendered as a real
        // badge on a `.detail-item` carrying `data-resolved`, the
        // global badge handler picks it up and offers "Sync now" for
        // this exact file, which is the same control every other file
        // row already had. Without a path from the server there is
        // nothing to act on, so it falls back to the plain icon
        // rather than inventing one.
        var sMark = sPath
            ? _fsRenderAttestationBadge(sPath)
            : _S_OCTOCAT_SVG;
        if (dictWhere.github === true) {
            // Said out loud rather than by absence. The row used to
            // render nothing here, so "published" and "this row has
            // no opinion" looked identical -- and a researcher who
            // had just pushed got no confirmation that it landed.
            return '<div class="attestation-nudge ' +
                'attestation-nudge-published">' + sMark +
                '<span>Synced to GitHub \u2014 anyone who clones ' +
                'this repository can see that the rebuild passed.' +
                '</span></div>';
        }
        var sBody = (dictWhere.github === false)
            ? "Your rebuild attestation is not on GitHub. Pushing it " +
              "lets anyone who clones this repository see that the " +
              "rebuild passed."
            : "No verification has checked whether your rebuild " +
              "attestation is on GitHub. Pushing it lets anyone who " +
              "clones this repository see that the rebuild passed.";
        return '<div class="attestation-nudge">' + sMark +
            '<span>' + fnEscapeHtml(sBody) + ' ' +
            'This does not affect your PROOF level \u2014 Level 3 ' +
            'asks for the copy in the archive, not on GitHub.' +
            '</span></div>';
    }

    function _fsRenderAttestationBadge(sPath) {
        // The same markup a file row uses, so the ONE badge handler
        // serves both: it reads `data-resolved` off the enclosing
        // .detail-item and bails without it. `data-workdir` is empty
        // because the path is repo-relative and the push runs
        // `cd <repo>` first -- the pair the badge lookup already uses.
        var dictBadges = VaibifyGitBadges.fdictGetBadgesForFile(
            sPath, "");
        return '<span class="detail-item attestation-badge-host" ' +
            'data-resolved="' + fnEscapeHtml(sPath) + '" ' +
            'data-workdir="">' +
            VaibifyGitBadges.fsRenderBadgeRow(dictBadges, ["sGithub"]) +
            '</span>';
    }

    function _fsDescribeAttestation(dictDetail, bRunning) {
        if (bRunning) {
            return "Re-running this workflow now, in a throwaway copy " +
                "of the project. This takes as long as the workflow " +
                "itself; the Level 3 lights will pulse until the " +
                "pipeline run is complete.";
        }
        var dictLast = dictDetail.dictRebuildAttestation || null;
        if (dictDetail.bRebuildAttestationCurrent === true) {
            return "A current rebuild attestation is on file" +
                _fsDescribeAssessedVerdict(dictLast, ": ") +
                (dictLast && dictLast.sVerdictRendered ? "" : ".");
        }
        /* A previous check is history, never a current claim: the
           byte-only verifier could pass with failing tests, so its
           record does not satisfy the current requirement however its
           manifest digest reads (design F11, D7). The phrasing is the
           PROOF tab's, so the two never say it differently. */
        if (dictLast && dictLast.bHistorical === true) {
            return "The attestation on file is from a previous check: " +
                VaibifyProofTab.fsDescribeHistoricalRecord(dictLast) +
                ". The current Level 3 requirement does not accept it; " +
                "run the verification again.";
        }
        // "Ran and failed" is not "never run", and saying the second
        // over the first told a researcher whose rerun had just
        // reported a failing step to go and run it. The attestation's
        // own status is what separates them.
        if (dictLast && dictLast.sStatus === "failed") {
            if (dictLast.sVerdictRendered) {
                return "The last rebuild did NOT pass" +
                    _fsDescribeAssessedVerdict(dictLast, ": ");
            }
            return "The last rebuild ran and did NOT reproduce. " +
                _fsSummarizeHashCounts(dictLast);
        }
        if (dictLast && dictLast.sStatus) {
            /* The server names a changed execution profile; the
               envelope-changed sentence would be false for it. */
            return "The last rebuild passed" +
                _fsDescribeAssessedVerdict(dictLast, " (") +
                (dictLast.sVerdictRendered ? ")" : "") +
                (dictLast.sProfileMismatch
                    ? ", but " + dictLast.sProfileMismatch + "."
                    : ", but the envelope has changed since — run it " +
                      "again to attest the current manifest.");
        }
        /* "Once every other check passes" was the old sentence, and it
           over-claimed: it read as including the Published-envelope
           rows, so a green attestation over a red Zenodo row looked
           like a contradiction (researcher-asked, 2026-09-02). The
           real rule is narrower and has a reason on each side: the
           ENVELOPE checks come first because fixing one edits local
           bytes and stales the attestation; the PUBLISHED rows come
           after because pushing edits nothing local — and because an
           immutable Zenodo version should receive an envelope already
           proven to reproduce, not immortalize an unproven one. */
        return "No rebuild attempted yet. Run this once the envelope " +
            "checks above pass (fixing those changes local files and " +
            "would invalidate the attestation). Publish AFTER it " +
            "passes — publishing changes nothing locally, so the " +
            "attestation survives, and the archive receives an " +
            "envelope already proven to reproduce.";
    }

    function _fsDescribeAssessedVerdict(dictLast, sLead) {
        /* The assessed rerun's verdict and its tally, exactly as the
           comparison policy worded them; empty for a record without
           one. The tally always rides with the verdict. */
        if (!dictLast || !dictLast.sVerdictRendered) return "";
        return sLead + dictLast.sVerdictRendered +
            (dictLast.sTallyRendered ? ". " + dictLast.sTallyRendered : "");
    }

    function _fsSummarizePinnedInputs(dictLast) {
        // Scripts, input data and environment files are checked
        // unchanged, never regenerated, so they are counted apart.
        if (typeof dictLast.iPinnedInputsTotal !== "number") {
            return "Pinned inputs were not counted separately (this " +
                "attestation predates the regeneration check).";
        }
        return (dictLast.iPinnedInputsUnchanged || 0) + " of " +
            dictLast.iPinnedInputsTotal + " pinned inputs unchanged.";
    }

    function _fsSummarizeHashCounts(dictLast) {
        // The counts cover only what EXECUTION produced. Carried files
        // were made by a human step and re-derived by nobody, so they
        // are named separately rather than folded into the ratio.
        var sCounts = (dictLast.iOutputHashesMatched || 0) + " of " +
            (dictLast.iOutputHashesTotal || 0) +
            " outputs regenerated identically. " +
            _fsSummarizePinnedInputs(dictLast);
        var listCarried = dictLast.listCarriedPaths || [];
        if (!listCarried.length) return sCounts;
        return sCounts + " " + listCarried.length + " file" +
            (listCarried.length === 1 ? " was" : "s were") +
            " carried in unchanged from a step a human runs, and is " +
            "not part of that count.";
    }

    function _fsRenderAttestationFailure(dictDetail, bRunning) {
        // The shadow container is destroyed as soon as the comparison
        // is made, so this record is the ONLY surviving evidence of
        // why a rerun failed. Before it existed the researcher got
        // "exited non-zero" about a container that no longer existed
        // and had nothing to act on (reported 2026-09-01).
        if (bRunning) return "";
        var dictLast = dictDetail.dictRebuildAttestation || null;
        if (!dictLast || dictLast.sStatus !== "failed") return "";
        var listReasons = dictLast.listDivergedHashes || [];
        var sReasons = listReasons.slice(0, 12).map(function (sLine) {
            return '<li>' + fnEscapeHtml(sLine) + '</li>';
        }).join("");
        return '<div class="attestation-failure">' +
            _fsRenderImageGapNote(dictLast.dictRerunFailure) +
            (sReasons ? '<ul>' + sReasons + '</ul>' : '') +
            _fsRenderFailingStepOutput(
                dictLast.dictRerunFailure, listReasons.length) +
            '</div>';
    }

    function _fsRenderImageGapNote(dictFailure) {
        // The finding the shadow container exists to produce, stated
        // FIRST because it is the actionable one: a tool present in
        // the researcher's running container and absent from the
        // image their envelope pins means nobody else can reproduce
        // the work. Rendered above the raw errors, which stay so the
        // researcher can still see exactly what was checked.
        var sNote = (dictFailure || {}).sImageGapNote || "";
        var listMissing =
            (dictFailure || {}).listCommandsMissingFromImage || [];
        if (!sNote || !listMissing.length) return "";
        return '<div class="attestation-image-gap">' +
            '<strong>Missing from the image your envelope pins: ' +
            fnEscapeHtml(listMissing.join(", ")) + '</strong>' +
            '<div>' + fnEscapeHtml(sNote) + '</div></div>';
    }

    function _fsRenderFailingStepOutput(dictFailure, iDivergedCount) {
        // Three shapes, three different things to say. null means the
        // record predates capture; an empty object means capture ran
        // and nothing reported a cause; a populated one has the
        // evidence. Showing an empty box for all three would make the
        // first two look like a step that printed nothing.
        if (dictFailure === null || dictFailure === undefined) {
            return '<div class="attestation-failure-note">' +
                'This attestation predates failure capture, so the ' +
                'cause was not recorded. Run the verification again ' +
                'to collect it.</div>';
        }
        if (!dictFailure.sKind) {
            /* An EMPTY capture record means "no step reported a
               failure", which is the normal and complete state for a
               HASH DIVERGENCE: every step ran and exited cleanly, and
               what disagrees is the file list above. Reading it as
               "cause unknown" told a researcher to report a defect
               while the diagnosis sat two lines higher on the same
               screen (researcher-reported, 2026-09-16). It is only a
               mystery when there is nothing listed either. */
            if (iDivergedCount) {
                return '<div class="attestation-failure-note">' +
                    'Every step ran and exited cleanly \u2014 no step ' +
                    'failed. What differs is the file list above: the ' +
                    'rebuild produced bytes that do not match the ' +
                    'hashes MANIFEST.sha256 pins for those paths.' +
                    '</div>';
            }
            return '<div class="attestation-failure-note">' +
                'Vaibify could not determine which part of the run ' +
                'failed. Please report this \u2014 the run reported a ' +
                'failure that named no step, no diverged file and no ' +
                'validation error.</div>';
        }
        var listTail = dictFailure.listOutputTail || [];
        if (!listTail.length) return "";
        return '<div class="attestation-failure-note">Last output ' +
            'from step ' + fnEscapeHtml(
                dictFailure.sStepLabel || "?") + ':</div>' +
            '<pre class="attestation-failure-output">' +
            fnEscapeHtml(listTail.join("\n")) + '</pre>';
    }

    var _DICT_ARTIFACT_HOWTO = {
        manifest: "The list of every pinned file and its SHA-256 " +
            "hash. Regenerated automatically at each Level 1 pass, " +
            "or on demand with the button below. When this row is " +
            "red the manifest does not list every file the " +
            "workflow declares \u2014 click Regenerate now to " +
            "rewrite it. Regenerating changes the file, so the " +
            "published copies stop matching until you push and " +
            "archive them again.",
        dependencyLock: "Every Python dependency (when the project " +
            "uses Python) pinned by exact version and hash. " +
            "Regenerated automatically at each Level 1 pass, or on " +
            "demand with the button below.",
        environmentSnapshot: "The container image digest and system " +
            "tools, captured so the compute environment is exact. " +
            "Recaptured automatically at each Level 1 pass, or on " +
            "demand with the button below.",
        dockerfile: "Your container image is built from vaibify's " +
            "own Dockerfiles, which are not in this repository — so " +
            "this row starts red with nothing you could have done " +
            "about it. Copy composes them (the base plus each " +
            "feature overlay, in the order they were applied) into " +
            "one multi-stage Dockerfile here, and refuses to " +
            "overwrite a Dockerfile you wrote. It records HOW the " +
            "image was made; reproduction itself runs from the " +
            "pinned image digest, not from a rebuild.",
        reproduceScript: "One script, at the repository " +
            "root, that reruns the whole project. It must match " +
            "the current manifest AND be what vaibify's generator " +
            "writes today \u2014 a script from an older vaibify can " +
            "be perfectly valid and still unable to fetch the " +
            "archived image, so a stranger's reproduction dies on " +
            "its first line. Generate rewrites it and makes this " +
            "row's check pass. (This is one Level 3 " +
            "requirement \u2014 the full Level 3 badge also needs the " +
            "other rows here plus a passing rebuild attestation.)",
    };

    // Repo-relative location of each artifact, shown in the detail
    // with its GitHub/Zenodo badges: these files are canonical — they
    // should be committed and archived like any other pinned file.
    var _DICT_ARTIFACT_PATHS = {
        manifest: "MANIFEST.sha256",
        dependencyLock: "requirements.lock",
        environmentSnapshot: ".vaibify/environment.json",
        dockerfile: "Dockerfile",
        reproduceScript: "reproduce.sh",
    };

    // Artifacts the on-demand envelope regeneration rewrites.
    var _SET_REGENERABLE_ARTIFACTS = {
        manifest: true, dependencyLock: true,
        environmentSnapshot: true,
    };

    // Says, once per artifact row, what those inline badges are and
    // are NOT. The row's own light answers existence + the artifact's
    // Level 3 check; whether the published copies AGREE is a separate
    // requirement, answered by the Level 3 cells of the Published
    // copies rows (their own section until the 2026-09-16 merge). A
    // green row beside an orange octocat is both marks telling the
    // truth about different questions, but nothing on screen said so,
    // so the row read as claiming the badges were fine.
    var _S_BADGE_SCOPE_NOTE =
        'The badges show each published copy: blue = checked and ' +
        'matching, orange = not checked yet, red = differs. This ' +
        "row's own status does not depend on them — it asks whether " +
        'the file exists and meets its Level 3 check. Whether the ' +
        'published copies agree is asked by the Level 3 cells of ' +
        'the Published copies rows, and Level 3 needs both.';

    function _fsRenderFileRowWithBadges(sPath, aBadgeKeys) {
        // A clickable file row: the path opens in the figure/file
        // viewer, the badges show the remote sync state.
        //
        // `data-resolved` is what makes the badge ACTIONABLE. The
        // global `.remote-badge` handler reads it off the enclosing
        // .detail-item and bails when it is absent, so without it
        // these badges opened no picklist at all — a researcher
        // looking at an orange octocat here had no way to push the
        // file, while the identical badge in a Step Viewer offered
        // one. The value is repo-relative with an empty workdir,
        // which is the same pair the badge lookup above uses and the
        // form `git add` wants, since the push runs `cd <repo>` first.
        //
        // The badge strip is absolutely positioned at left:0 and the
        // row reserves space for it with padding-left. The shared
        // default reserves room for the Step Viewer's FOUR badges, so
        // a Project-block row rendering one left ~60px of dead space
        // between the octocat and the filename. The count travels with
        // the markup rather than being guessed in CSS, so a row that
        // gains a badge cannot silently overlap its own text.
        var dictBadges = VaibifyGitBadges.fdictGetBadgesForFile(
            sPath, "");
        var iBadgeCount = (aBadgeKeys || []).length || 4;
        return '<div class="detail-item tracked-file ' +
            'detail-item--badges-' + iBadgeCount + '" ' +
            'data-resolved="' + fnEscapeHtml(sPath) + '" ' +
            'data-workdir="">' +
            VaibifyGitBadges.fsRenderBadgeRow(dictBadges, aBadgeKeys) +
            '<span class="detail-text wf-file-link" data-path="' +
            fnEscapeHtml(sPath) + '" title="Click to view">' +
            fnEscapeHtml(sPath) + '</span></div>';
    }

    function _fsRenderArtifactFileRow(sKey) {
        var sPath = _DICT_ARTIFACT_PATHS[sKey];
        if (!sPath) return "";
        return _fsRenderFileRowWithBadges(
            sPath, ["sGithub", "sZenodo"]);
    }

    var _S_OBTAINED_REGENERATE_REASON =
        "This envelope is the author’s and names the image you " +
        "obtained; regenerating would re-pin it to this machine and " +
        "stale the manifest. To rebuild your own environment, use " +
        "Rebuild → Switch to building from the Dockerfile.";

    function _fsRenderRegenerateButton(dictImageCurrency) {
        /* One predicate decides this on the backend
           (fbEnvironmentWasObtained, which the regenerate route refuses
           on); the poll ships it as bEnvironmentObtained and the button
           renders the same verdict rather than re-deriving one. */
        if (dictImageCurrency.bEnvironmentObtained !== true) {
            return _fsRenderActionButton(
                "regenerate-envelope", "", "Regenerate now");
        }
        return '<div class="requirement-row-actions">' +
            '<button type="button" class="btn wf-action-btn" disabled ' +
            'data-wf-action="regenerate-envelope" data-wf-arg="" ' +
            'title="' + fnEscapeHtml(_S_OBTAINED_REGENERATE_REASON) + '">' +
            'Regenerate now</button>' +
            '<div class="requirement-regenerate-disabled-reason">' +
            fnEscapeHtml(_S_OBTAINED_REGENERATE_REASON) + '</div></div>';
    }

    function _fsRenderDerivedImageNote(dictImageCurrency) {
        /* A NOTE, not a warning: the container runs an image derived
           from the pinned one by stacking agent overlays, which is
           what the researcher asked for, and every verification grades
           the pinned base. */
        if (dictImageCurrency.sRelation !== "derived") return "";
        return '<div class="requirement-image-derived-note">' +
            'The container you have open runs an image derived from ' +
            'the pinned one (agent overlays stacked on it). ' +
            'Verifications grade the pinned base, not this container.' +
            '</div>';
    }

    function _fsRenderLockMismatchNote(sKey, dictDetail) {
        /* Which packages the container does not satisfy. The row is
           green through all of this and STAYS green (ruled
           2026-09-15): its criterion is that the lock is present and
           hashed, which is true, and a lock the container does not
           satisfy is a fact about the CONTAINER. The warning lives
           here, exactly as the image-currency warning does on the
           Environment snapshot row.

           The measurement is taken against THE CONTAINER YOU ARE
           WORKING IN, never the pinned image -- asking the pin means
           launching it, which is the cost this check exists to
           avoid -- so the sentence says so. The verification grades
           the pin, and only the pre-flight, which can see whether the
           two are the same image, may refuse on that basis.

           The cheap remedy comes FIRST and the expensive one carries
           its cost, in the same words the shadow's refusal uses: one
           cause must not produce two sets of instructions.

           Unknown paints nothing: the poll may not exec, so on most
           ticks nobody has asked, and a note built from an unasked
           question would appear on every project between restarts. */
        if (sKey !== "dependencyLock") return "";
        var dictLock = dictDetail.dictLockSatisfaction || {};
        if (dictLock.sState !== "mismatch") return "";
        var listPaths = (dictLock.listMismatches || []).slice(0, 10);
        return '<div class="lock-mismatch-warning">' +
            'The container you are working in does not satisfy this ' +
            'lock. If your envelope pins that image, a rerun refuses ' +
            'before it starts. Usually the lock is simply older than ' +
            'the image \u2014 Regenerate now rewrites it from what ' +
            'the image actually has; rebuilding the image instead ' +
            'also settles it, at the cost of downgrading the image ' +
            'to match the older lock:' +
            '<ul>' + listPaths.map(function (sLine) {
                return "<li>" + fnEscapeHtml(sLine) + "</li>";
            }).join("") + '</ul></div>';
    }

    function _fsRenderImageCurrencyWarning(sKey, dictImageCurrency) {
        /* Rendered only on the Environment snapshot row, and only on a
           determined MISMATCH (bPinnedImageIsLive === false). null is
           "nothing determined" and must paint nothing — a warning
           built from an absent capture would cry wolf on every
           restart. This is a NOTE, not a row-state change: the pinned
           envelope is still internally coherent and Level 3 is a
           claim about the PUBLISHED artifact, but every verification
           grades the pinned image, so a researcher who rebuilt and
           forgot to regenerate must hear it here rather than from a
           failed two-hour rerun (researcher-reported, 2026-09-01). */
        if (sKey !== "environmentSnapshot") return "";
        if (dictImageCurrency.bPinnedImageIsLive !== false) {
            return _fsRenderDerivedImageNote(dictImageCurrency);
        }
        var sPinned = (dictImageCurrency.sPinnedImageDigest || "")
            .slice(0, 27);
        var sLive = (dictImageCurrency.sLiveImageDigest || "")
            .slice(0, 27);
        return '<div class="requirement-image-currency-warning">' +
            'This envelope pins <code>' + fnEscapeHtml(sPinned) +
            '…</code>, but the container you have open is ' +
            'running <code>' + fnEscapeHtml(sLive) + '…</code>. ' +
            'Verifications grade the pinned image, not the one you ' +
            'are working in. If you rebuilt on purpose, click ' +
            'Regenerate now (then re-verify); if not, your published ' +
            'claim does not cover the container you are using.' +
            '</div>';
    }

    var S_IMAGE_CURRENCY_WARNING_TOOLTIP =
        "The container you have open runs a different image than " +
        "the one this envelope pins, and verifications grade the " +
        "pinned image. Open this row to regenerate or to keep the pin.";

    function _fsImageCurrencyRowWarning(sKey, dictImageCurrency) {
        /* The ⚠ BESIDE the row, echoed on the Artifacts heading, and
           never a change of the row's colour or its Level 3 cell
           (researcher's ruling, 2026-09-28): the pinned envelope is
           still true of the published record, so the level stands,
           but a warning only visible inside an expanded row went
           unseen. Only a determined MISMATCH raises it -- null is
           "nothing determined", and "derived" is agents stacked on
           the pin, which is the pin working as designed. */
        if (sKey !== "environmentSnapshot") return "";
        if ((dictImageCurrency || {}).bPinnedImageIsLive !== false) {
            return "";
        }
        return S_IMAGE_CURRENCY_WARNING_TOOLTIP;
    }

    function _fdictArtifactRow(
        sKey, dictArtifact, dictImageCurrency, dictDetailForLock
    ) {
        return {
            sKey: sKey,
            iLevel: 3,
            sTitle: _DICT_ENVELOPE_ARTIFACT_LABELS[sKey],
            sState: _fsArtifactStateFromDetail(dictArtifact),
            sWarning: _fsImageCurrencyRowWarning(sKey, dictImageCurrency),
            fsDetail: function () {
                return _fsRenderArtifactDetail(
                    sKey, dictArtifact,
                    _DICT_ARTIFACT_HOWTO[sKey] || "",
                    dictImageCurrency || {}) +
                    _fsRenderLockMismatchNote(sKey, dictDetailForLock);
            }};
    }

    /* --- Group + row + block renderers --- */

    // Envelope-mark states map onto the step level-cell vocabulary so
    // requirement banners read exactly like step banners.
    var _DICT_MARK_TO_LEVEL_STATE = {
        green: "attained", red: "none",
        orange: "partial", unknown: "unknown",
        // Its own state rather than a reuse of "partial": both paint
        // orange, but partial says "some of this requirement is met"
        // and running says "vaibify is working on it". The cell's
        // TOOLTIP is built from these phrases, so borrowing partial
        // would have put "partially met" on a row where nothing is
        // met yet -- the pulse would read honestly and the hover
        // would not.
        running: "running",
        // Two states this list did not previously have a word for.
        // They map to THEMSELVES because their whole point is that
        // fsBuildLevelCell draws them differently: a warning triangle
        // for a deposit that failed a comparison, a cross for an
        // archiving opportunity that has closed. Folding either into
        // "none" puts one mark in front of two opposite remedies.
        diverged: "diverged",
        closed: "closed",
        "not-applicable": "not-applicable",
    };

    var _DICT_LEVEL_STATE_PHRASES = {
        attained: "met", none: "not met",
        partial: "partially met", running: "being verified now",
        unknown: "not checked yet",
        diverged: "does not match what is recorded",
        closed: "no longer possible",
        "not-started": "nothing to check yet",
        unassessed: "present but not yet checked",
        "not-applicable": "no requirement at this level",
    };

    function _fdictCheckingLevelsOf(listRows) {
        /* Which LEVELS a live check is actually assessing.

           The pulse used to be a property of the group or the row,
           so a Level 3 rerun pulsed the Level 1 and Level 2 cells
           beside it -- dashes, for levels the rerun says nothing
           about, animated as though they were being reconsidered
           (researcher-reported, 2026-09-16). A cell pulses only when
           the check under way claims that cell's level. */
        var dictByLevel = {};
        (listRows || []).forEach(function (dictRow) {
            if (dictRow.bChecking !== true) return;
            for (var iLevel = 1; iLevel <= 3; iLevel++) {
                var bClaims = dictRow.dictStateByLevel
                    ? dictRow.dictStateByLevel[iLevel] !== undefined
                    : (dictRow.iLevel || 3) === iLevel;
                if (bClaims) dictByLevel[iLevel] = true;
            }
        });
        return dictByLevel;
    }

    function _fsRenderLevelStrip(
        dictStateByLevel, sTitle, dictReasonByLevel, dictCheckingByLevel,
        sWarning, sWarningClass,
    ) {
        // Three cells (L1 | L2 | L3) behind the warning column, so
        // every strip shares the banner's four-slot geometry: the
        // levels this requirement gates carry its state; the others
        // show the n/a dash — a user hunting for Level 2 blockers
        // scans one column. A requirement's ⚠ sits in the warning
        // column, where a step's does, in the legend's orange: it
        // says "look here", and never changes a level cell.
        var sHtml = '<span class="step-level-strip">' +
            (sWarning
                ? '<span class="step-regression-cell ' +
                  'regression-warning-orange ' + sWarningClass +
                  '" title="' + fnEscapeHtml(sWarning) +
                  '">\u26a0</span>'
                : '<span class="step-regression-cell"></span>');
        for (var iLevel = 1; iLevel <= 3; iLevel++) {
            var sLevelState = dictStateByLevel[iLevel] ||
                "not-applicable";
            // The state phrase says WHETHER; a reason says WHAT IS
            // MISSING. "Level 3: not met" is true and leaves the
            // researcher to go hunting, which is the opposite of the
            // premise that a refusal names its cause.
            var sReason = (dictReasonByLevel || {})[iLevel] || "";
            var bChecking = Boolean(
                (dictCheckingByLevel || {})[iLevel],
            );
            sHtml += fsBuildLevelCell(
                sLevelState,
                sTitle + " — Level " + iLevel + ": " +
                (bChecking
                    ? "being checked now"
                    : _DICT_LEVEL_STATE_PHRASES[sLevelState]) +
                (sReason ? " — " + sReason : ""),
                "",
                bChecking ? ' data-checking="1"' : "");
        }
        return sHtml + '</span>';
    }

    /* Every level of the Project block is click-to-expand, and none of
       them said so. A requirement whose light was red therefore read as
       "you are blocked and there is nothing to do" rather than "open me
       and I will tell you what to do" — which is exactly backwards,
       because the detail body is where the fix lives. Step rows have
       carried this triangle all along; the Project block simply never
       got it. The click handlers dispatch on the closest matching
       header, so a click that lands on the triangle still toggles. */
    function _fsExpandTriangle(bOpen) {
        return '<span class="expand-triangle">' +
            (bOpen ? "▾" : "▸") + '</span> ';
    }

    function _fdictSingleLevelState(dictRow) {
        // The one-level map a single-level row renders.
        var dictStateByLevel = {};
        dictStateByLevel[dictRow.iLevel || 3] =
            _DICT_MARK_TO_LEVEL_STATE[dictRow.sState] || "unknown";
        return dictStateByLevel;
    }

    function _fsRenderOrderingArrow(dictNextStep, sGroupKey) {
        /* Rendered ONLY when one blocked requirement has to be fixed
           before the others. Its presence is the message -- no arrow
           means the remaining work can be done in any order -- so it
           must never become furniture that is always on screen. The
           verdict is computed by the gates and shipped in the poll;
           re-deriving an order here would be a second authority on a
           question that has one. A row this cannot locate gets no
           arrow: pointing at nothing is worse than pointing at all. */
        if (!dictNextStep || !dictNextStep.sRowKey || !sGroupKey) {
            return "";
        }
        return '<button type="button" class="ordering-arrow" ' +
            'data-ordering-group="' + fnEscapeHtml(sGroupKey) + '" ' +
            'data-ordering-row="' +
            fnEscapeHtml(dictNextStep.sRowKey) + '" title="' +
            fnEscapeHtml(dictNextStep.sReason || "") + '">' +
            '<span class="ordering-arrow-glyph">\u2192</span>' +
            'Do this next</button>';
    }

    function _fbGroupHoldsTheNextRow(listRows, dictNextStep) {
        // Asked of the rows actually being rendered, so the arrow can
        // only ever appear on the section that really contains its
        // target -- there is no lookup table to drift from them.
        if (!dictNextStep || !dictNextStep.sRowKey) return false;
        return (listRows || []).some(function (dictRow) {
            return dictRow.sKey === dictNextStep.sRowKey;
        });
    }

    function _fsReasonThisRowMustWait(dictRow) {
        /* "" unless the ordering names this row as blocked by
           another. The ordering graph is the ONE authority on what
           must come first -- re-deriving a second opinion here is the
           duplication levelOrdering was extracted to end -- and it
           speaks only inside the Level 3 endgame, so nothing greys
           out while a lower rung is the real work. Read from the
           blocked MAP rather than the arrow payload: the arrow goes
           silent when no single root exists, and blocking must not
           vanish with it (researcher-reported, 2026-09-16). */
        var sReason = _dictBlockedRowReasons[dictRow.sKey] || "";
        if (!sReason) return "";
        return "Do this later \u2014 " + sReason;
    }

    function _fsRenderNextStepReason(dictRow, dictNextStep) {
        // Beside the row itself, because the arrow's tooltip is not
        // reachable on a touch screen and the reason is the whole
        // content of the claim.
        if (!dictNextStep || dictNextStep.sRowKey !== dictRow.sKey) {
            return "";
        }
        return '<div class="requirement-row-next-reason">' +
            fnEscapeHtml(dictNextStep.sReason || "") + '</div>';
    }

    function _fsRenderRequirementRow(dictRow, setExpandedRows,
                                     dictNextStep) {
        // Mirrors a step row's banner: triangle and title on the left,
        // the L1-L3 level strip on the right; the banner is the
        // expand control.
        var bOpen = setExpandedRows && setExpandedRows.has(dictRow.sKey);
        // A row may claim SEVERAL levels when it reports genuinely
        // different questions at each (the environment archive: was
        // it answered, does the archive exist). Rows that claim one
        // keep the single-level form; every level a row does not
        // claim still renders the n/a dash.
        var dictStateByLevel = dictRow.dictStateByLevel ||
            _fdictSingleLevelState(dictRow);
        var bIsNext = Boolean(dictNextStep) &&
            dictNextStep.sRowKey === dictRow.sKey;
        /* Blocking is a property of the ROW, carried as a class so
           the click guard in scriptEventBindings and the CSS can
           refuse EVERY control in the detail -- the per-button path
           through _fsRenderActionButton missed the inline remote
           controls (wf-push-envelope, wf-verify-remote), and
           auditing renderers one by one is how they were missed. */
        var sWaitReason = _fsReasonThisRowMustWait(dictRow);
        var sHtml = '<div class="requirement-row' +
            (bOpen ? ' expanded' : '') +
            (bIsNext ? ' requirement-row-next' : '') +
            (sWaitReason ? ' requirement-row-blocked' : '') +
            (dictRow.bChecking === true
                ? ' requirement-row-checking' : '') + '">' +
            '<div class="requirement-row-header" data-req="' +
            fnEscapeHtml(dictRow.sKey) + '">' +
            '<span class="requirement-row-title">' +
            _fsExpandTriangle(bOpen) +
            fnEscapeHtml(dictRow.sTitle) + '</span>' +
            // BESIDE the state, never replacing it: the glyph sits in
            // the warning column, and the level cells keep the row's
            // own colour. A sandbox deposit really does hold matching
            // bytes, so moving that colour would be a claim nobody
            // earned; the glyph says the bytes are somewhere that
            // promises nothing.
            _fsRenderLevelStrip(
                dictStateByLevel, dictRow.sTitle,
                dictRow.dictReasonByLevel,
                _fdictCheckingLevelsOf([dictRow]),
                dictRow.sWarning || "", "requirement-row-warning") +
            '</div>' +
            _fsRenderNextStepReason(dictRow, dictNextStep);
        if (bOpen) {
            _sBlockedActionReason = sWaitReason;
            // VISIBLE, not only a disabled button's tooltip: a greyed
            // control with no reachable explanation is a dead end on
            // a touch screen, and the row is expanded precisely
            // because the researcher wants to know what to do.
            if (sWaitReason) {
                sHtml += '<div class="requirement-row-wait-reason">' +
                    '\u2298 ' + fnEscapeHtml(sWaitReason) +
                    '</div>';
            }
            sHtml += dictRow.fsDetail();
            _sBlockedActionReason = "";
        }
        return sHtml + '</div>';
    }

    var _DICT_GROUP_TITLES = {
        repository: "Repository",
        software: "Software",
        artifacts: "Artifacts",
        determinism: "Determinism",
        // No level in either title (researcher's ruling, 2026-08-26):
        // each row's level strip already shows which column lights, so
        // spelling it in the heading too is noise.
        publishedCopies: "Published copies",
        ai: "AI",
        attestation: "Attestation",
        promotions: "Interrupted promotions",
    };

    function _flistRepositoryRows(dictContext) {
        // The Level 1 workflow-scope requirement made visible: the
        // workflow must live inside a git repository (its project
        // repo). Nearly always a check — but a legacy workflow
        // outside any repo honestly shows red here, which is exactly
        // the situation the row exists to explain.
        var sRepoPath = dictContext.sProjectRepoPath || "";
        var bPresent = Boolean(sRepoPath);
        return [{
            sKey: "gitRepo", iLevel: 1,
            sTitle: "Git enabled",
            sState: bPresent ? "green" : "red",
            fsDetail: function () {
                var sStatus = bPresent
                    ? "The project lives inside a git repository " +
                      "(detected at " + sRepoPath + ") — the " +
                      "Level 1 project-scope requirement."
                    : "No git repository detected around this " +
                      "project. Every vaibify project must live " +
                      "inside its repository.";
                return '<div class="requirement-row-detail">' +
                    '<div class="requirement-row-status">' +
                    fnEscapeHtml(sStatus) + '</div>' +
                    '<div class="requirement-row-howto">Repository ' +
                    'status and actions live in the ' +
                    '<a href="#" class="envelope-open-repos">Repos ' +
                    'panel</a>.</div></div>';
            }}];
    }

    function _flistInputDeclarationRows(dictContext) {
        // The Level 1 input-data contract made visible: every step
        // must list its raw inputs or explicitly declare it needs
        // none. The detail names the undeclared steps and offers the
        // one-click retrofit for a Project predating the contract.
        var listSteps = ((dictContext.dictWorkflow || {})
            .listSteps) || [];
        var listUndeclared = [];
        listSteps.forEach(function (step, iStep) {
            if (step.sStepKind === "ai-declaration") return;
            var bDeclared =
                (step.saInputDataFiles || []).length > 0 ||
                step.bNoInputData === true;
            if (!bDeclared) {
                listUndeclared.push(
                    dictContext.fsComputeStepLabel(iStep));
            }
        });
        var bAllDeclared = listUndeclared.length === 0;
        return [{
            sKey: "inputDeclaration", iLevel: 1,
            sTitle: "Input data declared",
            sState: bAllDeclared ? "green" : "red",
            fsDetail: function () {
                var sStatus = bAllDeclared
                    ? "Every step lists its raw input data or " +
                      "explicitly declares it needs none."
                    : "Undeclared steps: " +
                      listUndeclared.join(", ") + ". A step " +
                      "reaches Level 1 only with an explicit " +
                      "input-data declaration — an input file " +
                      "modified after outputs were generated means " +
                      "the Project is no longer self-consistent.";
                var sAction = bAllDeclared ? "" :
                    '<button type="button" class="btn btn-small ' +
                    'wf-declare-no-input">Declare &quot;no input ' +
                    'data&quot; for all undeclared steps</button>';
                return '<div class="requirement-row-detail">' +
                    '<div class="requirement-row-status">' +
                    fnEscapeHtml(sStatus) + '</div>' + sAction +
                    '</div>';
            }}];
    }

    function _fsSummarizableLevelState(sLevelState) {
        /* Reduce a level state to a word `fsSummarizeLevelStates`
           knows. That summarizer is shared with the Steps banner and
           understands only attained / partial / none / not-started /
           unassessed / not-applicable, so anything else it is handed
           counts as NOTHING ASSESSED -- a grey pulsing "?" over a
           requirement that is plainly running or plainly failed.

           A running row summarizes as PARTIAL: work in progress is
           progress, and it paints the same orange the row shows
           (researcher-reported, 2026-09-01, when a rerun plainly
           under way summarized as unassessed). `diverged` and
           `closed` summarize as NONE: both are assessments and both
           are failures. They keep their own shapes on the ROW, where
           a warning triangle and a cross say opposite things about
           the remedy -- this reduction is only for the aggregate. */
        if (sLevelState === "running") return "partial";
        if (sLevelState === "diverged" || sLevelState === "closed") {
            return "none";
        }
        return sLevelState || "unknown";
    }

    function _fbRowCountsTowardItsLevel(dictRow) {
        return dictRow.bOptional !== true;
    }

    function _fdictGroupStateByLevel(listRows) {
        // Aggregate the group's rows per level with the shared
        // banner rule (VaibifyUtilities.fsSummarizeLevelStates):
        // all green → attained, every assessed row red → none, any
        // progress in the mix → partial, nothing assessed → unknown.
        // An optional row is shown, never counted: counting a green
        // optional row would let it lift a level cell its gate never
        // lifted.
        listRows = listRows.filter(_fbRowCountsTowardItsLevel);
        var dictByLevel = {};
        for (var iLevel = 1; iLevel <= 3; iLevel++) {
            // A multi-level row is counted at EVERY level it
            // claims. Filtering on `iLevel` alone would have let the
            // environment archive's new Level 2 state reach the row
            // and never the group header above it -- the header would
            // aggregate Artifacts at L2 from zero rows, keep showing
            // the n/a dash, and contradict the red cell directly
            // beneath it. A level cell and the rows under it must
            // fail on the same set.
            var listAtLevel = listRows.filter(function (dictRow) {
                return dictRow.dictStateByLevel
                    ? dictRow.dictStateByLevel[iLevel] !== undefined
                    : (dictRow.iLevel || 3) === iLevel;
            });
            if (listAtLevel.length === 0) continue;
            var listStates = listAtLevel.map(function (dictRow) {
                // A multi-level row already speaks the level-state
                // vocabulary; a single-level row carries a ROW MARK
                // and needs the mark map. Both then go through the
                // SAME normalizer, because both vocabularies contain
                // words the shared summarizer does not know.
                var sLevelState = dictRow.dictStateByLevel
                    ? dictRow.dictStateByLevel[iLevel]
                    : (_DICT_MARK_TO_LEVEL_STATE[dictRow.sState] ||
                        "unknown");
                return _fsSummarizableLevelState(sLevelState);
            });
            dictByLevel[iLevel] =
                VaibifyUtilities.fsSummarizeLevelStates(listStates);
        }
        return dictByLevel;
    }

    function _fsGroupWarningText(listRows) {
        /* Groups start collapsed, and a row's ⚠ inside one was the
           easiest thing on the page to miss -- "first capture awaiting
           your review" sat unseen under a closed AI heading. The glyph
           is echoed in the heading's warning column, naming each row
           that raised it. */
        return listRows.filter(function (dictRow) {
            return Boolean(dictRow.sWarning);
        }).map(function (dictRow) {
            return dictRow.sTitle + ": " + dictRow.sWarning;
        }).join("\n");
    }

    function _fsRenderRequirementGroup(
        sGroupKey, listRows, setExpandedGroups, setExpandedRows,
        sFooterHtml, dictNextStep
    ) {
        var bOpen = setExpandedGroups &&
            setExpandedGroups.has(sGroupKey);
        // A collapsed group hides its rows, so the pulse has to reach
        // the banner or a researcher who never opens Published copies
        // sees a settled-looking light over a question still open.
        var bChecking = listRows.some(function (dictRow) {
            return dictRow.bChecking === true;
        });
        var sHtml = '<div class="requirement-group' +
            (bOpen ? '' : ' collapsed') +
            (bChecking ? ' requirement-group-checking' : '') + '">' +
            '<div class="requirement-group-header" data-group="' +
            sGroupKey + '">' +
            '<span class="requirement-group-title">' +
            _fsExpandTriangle(bOpen) +
            _DICT_GROUP_TITLES[sGroupKey] + '</span>' +
            _fsRenderOrderingArrow(
                dictNextStep,
                _fbGroupHoldsTheNextRow(listRows, dictNextStep)
                    ? sGroupKey : "") +
            _fsRenderLevelStrip(
                _fdictGroupStateByLevel(listRows),
                _DICT_GROUP_TITLES[sGroupKey], null,
                _fdictCheckingLevelsOf(listRows),
                _fsGroupWarningText(listRows),
                "requirement-group-warning") + '</div>';
        if (bOpen) {
            sHtml += '<div class="requirement-group-body">';
            for (var i = 0; i < listRows.length; i++) {
                sHtml += _fsRenderRequirementRow(
                    listRows[i], setExpandedRows, dictNextStep);
            }
            sHtml += (sFooterHtml || '') + '</div>';
        }
        return sHtml + '</div>';
    }

    function _fsRenderBinaryAddForm(bFormOpen) {
        // Section footer: collapsed to a single "Add package…" button
        // until the researcher asks for it. The form stays open after
        // each add so several packages can be declared in a row; an
        // entry with an already-declared path replaces that entry
        // (which is also how a stale path gets fixed).
        if (!bFormOpen) {
            return '<div class="binary-add-form">' +
                '<button type="button" ' +
                'class="btn wf-toggle-binary-form">' +
                'Add package…</button></div>';
        }
        return '<div class="binary-add-form">' +
            '<div class="requirement-row-howto">Add a package that ' +
            'discovery missed, or fix a stale path (same path ' +
            'replaces the existing entry):</div>' +
            '<input type="text" class="binary-form-path" ' +
            'placeholder="/full/path/to/binary">' +
            '<input type="text" class="binary-form-purpose" ' +
            'placeholder="what it does (one line)">' +
            '<input type="text" class="binary-form-version" ' +
            'placeholder="expected version">' +
            '<div class="requirement-row-actions">' +
            '<button type="button" class="btn wf-action-btn" ' +
            'data-wf-action="declare-binary" data-wf-arg="">' +
            'Add package</button> ' +
            '<button type="button" ' +
            'class="btn wf-toggle-binary-form">Done</button>' +
            '</div></div>';
    }

    function _fsRenderProjectBlockAwaitingAnswer(bOpen) {
        /* The whole block waits, not the one row. The Dependency-lock
           verdict feeds the level strip and the "Do this next" arrow
           as well as its own row, so painting the rest and filling
           that in later is the two-stage paint the ruling forbids --
           the researcher acts on the interim, and has, twice
           (2026-09-15). The banner itself stays so the layout does
           not jump, WITHOUT its level strip: a strip rendered here
           would be a verdict, and no verdict has been reached. */
        var sHtml = '<div class="project-block-header">' +
            '<span class="project-block-title" ' +
            'title="Requirements that apply to the project as a ' +
            'whole rather than to any single step. Click the ' +
            'banner to collapse or expand.">' +
            'Project' +
            '</span></div>';
        if (!bOpen) return sHtml;
        return sHtml + '<div class="project-block-body">' +
            '<div class="project-block-waiting">' +
            'Asking the container what it has installed, so this ' +
            'block can be right the first time. This may take a ' +
            'moment.</div></div>';
    }

    function _fsReproducedHoverText(dictLabel) {
        /* The server decided; this only phrases it. The date is the
           day of the record, and an emulated success still reads
           "Reproduced" with the emulation named here. */
        var sDay = String(dictLabel.sRecordedIso || "").slice(0, 10);
        /* The verdict's own wording when the record carries one, so a
           pass with byte differences never hovers as byte identity. */
        return "Reproduced on " + sDay +
            (dictLabel.sPlatform ? " (" + dictLabel.sPlatform + ")" : "") +
            (dictLabel.bEmulated ? " under emulation" : "") +
            (dictLabel.sVerdictRendered ?
                ": " + dictLabel.sVerdictRendered : "") + ".";
    }

    function _fsRenderInconclusiveAttemptGlyph(dictLabel) {
        /* A later attempt that reached no verdict does not take an
           earlier success away (the server's rule), but it is not
           nothing either: the dashboard's own warning glyph sits
           beside the kept badge and carries the attempt's date and
           the server's reason. A later attempt WITH a verdict clears
           it, because the server then reports no such attempt. */
        if (dictLabel.sLatestAttemptVerdict !== "no-verdict") return "";
        var sText = "The latest attempt, on " +
            String(dictLabel.sLatestAttemptIso || "").slice(0, 10) +
            ", reached no verdict: " + (dictLabel.sReason || "") + ".";
        return '<span class="step-regression-cell ' +
            'regression-warning-orange project-reproduction-warning" ' +
            'title="' + fnEscapeHtml(sText) + '">\u26a0</span>';
    }

    function fsRenderReproductionBadge(dictContext) {
        /* One badge, in the TOP BAR right of the project name's
           right-most PROOF check, for the two things a verification
           can say about the project: it is being re-run NOW (the
           poll's running flag -- the server's recorded phase, never a
           client timer, so it survives a reload), or the project has
           BEEN reproduced (the server's label decision: the author's
           current Level 3 attestation, or a reader's own
           reproduction). A failed attempt shows neither; its toast
           says why. Nothing while the Project block still awaits its
           first answer, exactly as when the badge lived there. */
        if (dictContext.bProjectBlockAwaitsFirstAnswer === true) return "";
        var dictDetail = dictContext.dictWorkflowEnvelopeDetail || {};
        if (dictDetail.bRebuildAttestationRunning === true) {
            return '<span class="project-reproduction-badge ' +
                'project-reproduction-badge-running" role="status" ' +
                'title="A Level 3 verification is re-running this ' +
                'project in a throwaway copy.">Reproducing</span>';
        }
        if (!_fbReproducedLabelShows(dictContext)) return "";
        var dictLabel = dictContext.dictReproductionLabel;
        return '<span class="project-reproduction-badge ' +
            'project-reproduction-badge-reproduced" title="' +
            fnEscapeHtml(_fsReproducedHoverText(dictLabel)) +
            '">Reproduced</span>' +
            _fsRenderInconclusiveAttemptGlyph(dictLabel);
    }

    function _fbReproducedLabelShows(dictContext) {
        /* The server decided; absent, diverged, stale and unreadable
           all draw nothing. A reproduction is evidence, never a state
           to be inferred from silence. */
        var dictLabel = dictContext.dictReproductionLabel;
        return Boolean(dictLabel) && dictLabel.bShow === true;
    }

    function _fsRenderStaleEnvelopeNotice(dictContext) {
        if (dictContext.bEnvelopeDetailStale !== true) return "";
        return '<div class="project-block-stale" role="status">' +
            'The latest status check did not include the project ' +
            'details, so the rows below are from an earlier check ' +
            'and may be out of date.</div>';
    }

    function fsRenderProjectBlock(dictContext) {
        if (dictContext.bProjectBlockAwaitsFirstAnswer === true) {
            return _fsRenderProjectBlockAwaitingAnswer(
                dictContext.bProjectBlockCollapsed !== true,
            );
        }
        var dictDetail = dictContext.dictWorkflowEnvelopeDetail || {};
        var dictChecks = dictContext.dictRemoteChecks || {};
        var setToggled = dictContext.setToggledFileGroups;
        var bOpen = dictContext.bProjectBlockCollapsed !== true;
        var listSections = [
            ["repository",
             _flistRepositoryRows(dictContext).concat(
                 _flistInputDeclarationRows(dictContext)), ""],
            ["software", _flistSoftwareRows(dictDetail),
             _fsRenderBinaryAddForm(
                 dictContext.bBinaryAddFormOpen === true)],
            ["artifacts", _flistArtifactRows(dictDetail).concat(
                _flistEnvironmentArchiveRows(dictDetail)), ""],
            ["determinism", _flistDeterminismRows(dictDetail),
             _fsRenderDeterminismFooter(dictDetail)],
            // ONE published-copies section, one row per remote, one
            // CELL per level (2026-09-16 merge, superseding the
            // two-section layout of 2026-08-26): the Level 2 cell
            // answers "is the generating DATA published", the Level
            // 3 cell "is what a third party needs to RE-RUN it
            // published". Same comparison, same network pass. The
            // scope split survives INSIDE the row: the Level 2 file
            // list and the Level 3 envelope half are disjoint, so a
            // researcher scanning for why their data is unpublished
            // still never finds a reproduce.sh problem among the
            // answers.
            ["publishedCopies",
             _flistPublishedCopiesRows(
                 dictDetail, dictChecks, setToggled), ""],
            ["ai", _flistAiRows(dictDetail), ""],
            ["attestation",
             _flistAttestationRows(dictDetail, dictContext), ""],
            // Last, and present only when there IS one: a section
            // that renders empty on every healthy project would be a
            // permanent heading about a situation nobody is in.
            ["promotions", _flistPendingPromotionRows(dictDetail), ""],
        ];
        /* The arrow lives on the SECTION banner, not this one
           (researcher's ruling, 2026-09-14): "Artifacts" is where the
           work is, and as the answer moves down the ladder the marker
           travels with it to Published copies and then Attestation.
           On the project banner it would have been a fixed label
           about a moving target. */
        var dictNextStep = _fdictHomeOrderingTarget(
            dictDetail.dictNextOrderedStep || null);
        /* The blocked map is the arrow's superset and outlives it:
           the arrow goes silent when two independent chains remain,
           but a row downstream of an unsatisfied prerequisite stays
           premature. Render-time context for the same reason
           _sBlockedActionReason is: threading it through every
           section builder would put an ordering concern in closures
           that have none. */
        _dictBlockedRowReasons = _fdictHomeBlockedRows(
            dictDetail.dictBlockedRows || {});
        var sHtml = '<div class="project-block-header">' +
            '<span class="project-block-title" ' +
            'title="Requirements that apply to the project as a ' +
            'whole rather than to any single step. Click the ' +
            'banner to collapse or expand.">' +
            'Project' +
            '</span>' +
            VaibifyStepRenderer.fsBuildLevelStrip(dictContext, -1) +
            '</div>';
        if (!bOpen) return sHtml;
        var sBody = '<div class="project-block-body">' +
            _fsRenderStaleEnvelopeNotice(dictContext);
        for (var i = 0; i < listSections.length; i++) {
            /* The promotions section renders only when there IS an
               interrupted promotion. Every other section is a
               standing part of the ladder and shows its heading even
               when it has nothing to report; this one would be a
               permanent heading about a situation nobody is in. */
            if (listSections[i][0] === "promotions" &&
                    !listSections[i][1].length) {
                continue;
            }
            sBody += _fsRenderRequirementGroup(
                listSections[i][0], listSections[i][1],
                dictContext.setExpandedRequirementGroups,
                dictContext.setExpandedRequirementRows,
                listSections[i][2], dictNextStep);
        }
        return sHtml + sBody + '</div>';
    }

    return {
        fsRenderProjectBlock: fsRenderProjectBlock,
        // The top bar's reproduction badge; scriptApplication places
        // it beside the project name's PROOF checks.
        fsRenderReproductionBadge: fsRenderReproductionBadge,
        // The reconcile handler hands Zenodo's answer back here; the
        // poll must not carry it, because the poll asking Zenodo on
        // every tick is exactly what the row's explicit "Ask Zenodo"
        // button exists to avoid.
        fnRecordPromotionOutcome: fnRecordPromotionOutcome,
        fnFollowArchiveChoice: fnFollowArchiveChoice,
        // The dashboard's one vocabulary for the two Zenodo sites, so a
        // notice elsewhere never writes "production" or an instance key.
        fsZenodoSitePhrase: _fsZenodoSitePhrase,
        fsDescribeZenodoService: _fsDescribeZenodoService,
    };
})();
