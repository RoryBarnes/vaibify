/* Vaibify — Sync operations (Overleaf, GitHub, Zenodo) */

var VaibifySyncManager = (function () {
    "use strict";

    var _I_DIFF_DEBOUNCE_MS = 300;

    var _sPushService = "";
    var _sPushTargetDirectory = "";
    var _listPushFiles = [];
    var _dictPushStatusByPath = {};
    var _setUserTickedPaths = new Set();
    var _setUserUntickedPaths = new Set();
    var _listCaseCollisions = [];
    var _sSuggestedTargetDirectory = "";
    var _listConflicts = [];
    var _iDiffRequestToken = 0;
    var _timerDiffDebounce = null;
    var _setActiveFileSyncs = new Set();

    var _DICT_SYNC_ERROR_MESSAGES = {
        auth: "The remote refused the stored credential. Replace it " +
            "from the service's badge menu on a file row " +
            "(\u201cEdit \u2026 settings\u2026\u201d).",
        rateLimit: "Rate limited. Try again in a few minutes.",
        notFound: "Resource not found. Check the remote " +
            "configuration.",
        network: "Network error. Check your container's " +
            "internet connection.",
        verifyFailed: "Verification failed. The remote could not " +
            "be reached or returned an unexpected response.",
        localFileMissing: "A selected file does not exist in the " +
            "project, so nothing was sent to the remote. Re-run the " +
            "step that produces it (or deselect it), then try again.",
        manifestMissing: "No manifest found. Generate one before " +
            "verifying.",
        conflict: "Remote has changes you don't have locally. " +
            "Pull or fetch first, then retry.",
        noChanges: "Nothing to push — files match what is already " +
            "on the remote.",
        unknown: "Sync failed for an unrecognized reason. Check " +
            "the toast detail or container logs.",
    };

    var _DICT_SERVICE_ERROR_MESSAGES = {
        GitHub: {
            auth: "GitHub refused the credential. vaibify pushes with " +
                "your gh login: run 'gh auth login' in a terminal on " +
                "this computer.",
            notFound: "GitHub push failed. The file path may be " +
                "outside the project repo, or the remote branch is " +
                "unreachable. Check the toast detail for the exact " +
                "git error.",
            conflict: "Push rejected: GitHub has commits you " +
                "don't have. Run 'git pull --rebase' first.",
        },
        Zenodo: {
            auth: "Zenodo refused this project's stored token. Replace " +
                "it with \u201cEdit Zenodo settings\u2026\u201d from a " +
                "Zenodo badge's menu; sandbox and zenodo.org tokens are " +
                "separate.",
            notFound: "Resource not found. Check your project ID " +
                "or DOI.",
            conflict: "Deposit is already published or in an " +
                "unexpected state. Check the Zenodo deposit page.",
        },
        Overleaf: {
            auth: "Overleaf refused the stored token. Replace it with " +
                "\u201cEdit Overleaf settings\u2026\u201d from an " +
                "Overleaf badge's menu; one token serves every project " +
                "on this computer.",
            notFound: "Overleaf project not found. Check the " +
                "project's Overleaf URL.",
        },
    };

    var _DICT_SERVICE_LABEL_BY_LOWERCASE = {
        github: "GitHub",
        zenodo: "Zenodo",
        overleaf: "Overleaf",
    };

    function _fsCanonicalServiceLabel(sService) {
        if (!sService) return "";
        var sLower = String(sService).toLowerCase();
        return _DICT_SERVICE_LABEL_BY_LOWERCASE[sLower] || sService;
    }

    function _fsLookupSyncErrorMessage(sService, sErrorType) {
        var sCanonical = _fsCanonicalServiceLabel(sService);
        var dictForService =
            _DICT_SERVICE_ERROR_MESSAGES[sCanonical] || {};
        if (dictForService[sErrorType]) {
            return dictForService[sErrorType];
        }
        return _DICT_SYNC_ERROR_MESSAGES[sErrorType] || "";
    }

    var _LIST_VERIFY_SERVICES = ["github", "overleaf", "zenodo", "arxiv"];
    var _DICT_VERIFY_SERVICE_LABELS = {
        github: "GitHub",
        overleaf: "Overleaf",
        zenodo: "Zenodo",
        arxiv: "arXiv",
    };
    var _I_VERIFY_STALE_AGE_MS = 24 * 60 * 60 * 1000;
    var _dictVerifyStatusCache = {};
    var _setActiveVerifyServices = new Set();
    var _dictTimerByService = {};
    var _sCacheWorkflowId = "";

    async function fnOpenPushModal(sService, bBindingReviewed) {
        var sContainerId = VaibifyApp.fsGetContainerId();
        if (!sContainerId) return;
        if (await _fbContainerIsIsolated(sContainerId)) {
            _fnShowIsolationBlockedToast(sService);
            return;
        }
        var elToast = _fnShowOpeningToast(sService);
        try {
            var dictResult = await VaibifyApi.fdictGet(
                "/api/sync/" + sContainerId + "/check/" + sService
            );
            if (!dictResult.bConnected) {
                fnShowConnectionSetup(sService);
                return;
            }
            if (sService === "zenodo") {
                var bMetaOk = await _fbEnsureZenodoMetadataBeforePush(
                    sContainerId);
                if (!bMetaOk) return;
            }
            if (typeof VaibifyManifestCheck !== "undefined") {
                var bProceed = await VaibifyManifestCheck.fbRunBeforePush(
                    sContainerId, sService
                );
                if (!bProceed) return;
            }
            _sPushService = sService;
            await fnPopulatePushModal(sService);
        } catch (error) {
            if (!bBindingReviewed &&
                    VaibifyRemoteBindings.fbRefusalNeedsABinding(error)) {
                await _fnReviewBindingThenRetry(error, function () {
                    return fnOpenPushModal(sService, true);
                });
                return;
            }
            VaibifyApp.fnShowToast(
                "The " + _fsCanonicalServiceLabel(sService) +
                " push could not be opened: " +
                (error && error.message ? error.message : error),
                "error");
        } finally {
            if (elToast && elToast.parentNode) elToast.remove();
        }
    }

    async function _fbContainerIsIsolated(sContainerId) {
        try {
            var dictResult = await VaibifyApi.fdictGet(
                "/api/containers/"
                + encodeURIComponent(sContainerId)
                + "/isolation"
            );
            return dictResult && dictResult.bNetworkIsolation === true;
        } catch (error) {
            return false;
        }
    }

    function _fnShowIsolationBlockedToast(sService) {
        var dictLabels = {
            overleaf: "Overleaf", github: "GitHub", zenodo: "Zenodo",
        };
        var sLabel = dictLabels[sService] || sService;
        VaibifyApp.fnShowToast(
            sLabel + " push disabled: container is in isolation "
            + "mode (no network). Disable in vaibify.yml: "
            + "networkIsolation: false, then rebuild.",
            "warning",
        );
    }

    function _fnShowOpeningToast(sService) {
        var elContainer = document.getElementById("toastContainer");
        if (!elContainer) return null;
        var dictLabels = {
            overleaf: "Overleaf",
            github: "GitHub",
            zenodo: "Zenodo",
        };
        var sLabel = dictLabels[sService] || sService;
        var el = document.createElement("div");
        el.className = "toast sticky-diff-toast";
        el.innerHTML =
            '<span class="spinner"></span>' +
            '<span class="sticky-diff-toast-label">' +
            'Preparing ' + sLabel + ' push\u2026' +
            '</span>';
        elContainer.appendChild(el);
        return el;
    }

    var _I_SLOW_DIFF_TOAST_MS = 5000;

    async function fnPopulatePushModal(sService) {
        _fnResetPushState();
        var sContainerId = VaibifyApp.fsGetContainerId();
        var listFiles = await VaibifyApi.fdictGet(
            "/api/sync/" + sContainerId + "/files" +
            "?sService=" + encodeURIComponent(sService)
        );
        _listPushFiles = listFiles || [];
        var dictNames = {
            overleaf: "Overleaf", zenodo: "Zenodo",
            github: "GitHub",
        };
        _fnToggleEditZenodoMetadataButton(sService);
        _fnRenderOverleafTargetRow(sService, sContainerId);
        _fnRenderPushAnnotationHost(sService);
        _fnRenderPushFileList();
        var sDepositDoi = sService === "zenodo"
            ? await _fsWorkflowZenodoDepositDoi(sContainerId) : "";
        _bZenodoHasDeposit = Boolean(sDepositDoi);
        /* The publish that adds a version says which record it adds it
           to: the button that only CHANGED where the next publish goes
           used to carry these words instead. */
        document.getElementById("modalPushTitle").textContent =
            sDepositDoi ? "Publish a new version of " + sDepositDoi
                : "Push to " + dictNames[sService];
        _fnApplyButtonLabels();
        _fnUpdatePushButtonStates();
        if (sService === "overleaf") {
            await _fnRunInitialDiffThenShowModal(sContainerId);
            return;
        }
        document.getElementById("modalPush").style.display = "flex";
    }

    async function _fnRunInitialDiffThenShowModal(sContainerId) {
        var elToast = null;
        var iSlowTimer = setTimeout(function () {
            elToast = _fnShowStickyDiffToast();
        }, _I_SLOW_DIFF_TOAST_MS);
        try {
            await _fnPerformDiffRefresh(sContainerId);
        } finally {
            clearTimeout(iSlowTimer);
            if (elToast && elToast.parentNode) elToast.remove();
        }
        document.getElementById("modalPush").style.display = "flex";
    }

    function _fnShowStickyDiffToast() {
        var elContainer = document.getElementById("toastContainer");
        if (!elContainer) return null;
        var el = document.createElement("div");
        el.className = "toast sticky-diff-toast";
        el.innerHTML =
            '<span class="spinner"></span>' +
            '<span class="sticky-diff-toast-label">' +
            'Checking Overleaf remote\u2026' +
            '</span>';
        elContainer.appendChild(el);
        return el;
    }

    function _fnResetPushState() {
        _listPushFiles = [];
        _dictPushStatusByPath = {};
        _setUserTickedPaths.clear();
        _setUserUntickedPaths.clear();
        _listCaseCollisions = [];
        _sSuggestedTargetDirectory = "";
        _listConflicts = [];
        _iDiffRequestToken = 0;
        if (_timerDiffDebounce) {
            clearTimeout(_timerDiffDebounce);
            _timerDiffDebounce = null;
        }
    }

    var _bZenodoHasDeposit = false;

    function _fnApplyButtonLabels() {
        var elSelected = document.getElementById("btnPushSelected");
        var elAll = document.getElementById("btnPushAll");
        if (_sPushService === "overleaf") {
            if (elAll) elAll.style.display = "";
            if (elSelected) elSelected.textContent = "Push Selected";
            return;
        }
        if (elAll) elAll.style.display = "none";
        if (elSelected) {
            elSelected.textContent = (
                _sPushService === "zenodo" && _bZenodoHasDeposit
            ) ? "Publish new version" : "Push Selected";
        }
    }

    async function _fsWorkflowZenodoDepositDoi(sContainerId) {
        try {
            var dictDeposit = await VaibifyApi.fdictGet(
                "/api/zenodo/" + encodeURIComponent(sContainerId) +
                "/deposit"
            );
            return (dictDeposit && dictDeposit.sDoi) || "";
        } catch (error) {
            return "";
        }
    }

    function _fsCurrentOverleafTarget() {
        var dictWorkflow = VaibifyApp.fdictGetWorkflow();
        if (!dictWorkflow) return "figures";
        return dictWorkflow.sOverleafFigureDirectory || "figures";
    }

    function _fnRenderOverleafTargetRow(sService, sContainerId) {
        var elHost = document.getElementById("modalPushTargetRow");
        if (!elHost) return;
        if (sService !== "overleaf") {
            elHost.innerHTML = "";
            elHost.style.display = "none";
            return;
        }
        elHost.style.display = "";
        _sPushTargetDirectory = _fsCurrentOverleafTarget();
        elHost.innerHTML =
            '<label class="sync-target-label" ' +
            'for="inputPushTarget">Target directory</label>' +
            '<div class="sync-target-row">' +
            '<input type="text" class="sync-target-input" ' +
            'id="inputPushTarget" ' +
            'placeholder="figures">' +
            '<button type="button" class="btn btn-small" ' +
            'id="btnPushTargetBrowse">Browse</button>' +
            '</div>' +
            '<div class="freshness-indicator" ' +
            'id="pushFreshnessIndicator"></div>';
        _fnUpdateTargetDisplay();
        _fnBindTargetInput(sContainerId);
        _fnBindTargetBrowse(sContainerId);
        _fnRefreshFreshnessIndicatorInModal(sContainerId);
    }

    function _fnRenderPushAnnotationHost(sService) {
        var elList = document.getElementById("modalPushFileList");
        if (!elList) return;
        var elExisting = document.getElementById("pushAnnotationHost");
        if (elExisting) elExisting.remove();
        if (sService !== "overleaf") return;
        var elHost = document.createElement("div");
        elHost.id = "pushAnnotationHost";
        elHost.className = "push-annotation-host";
        elList.parentNode.insertBefore(elHost, elList);
    }

    function _fnUpdateTargetDisplay() {
        var elInput = document.getElementById("inputPushTarget");
        if (elInput) {
            elInput.value = _sPushTargetDirectory || "";
        }
    }

    function _fnBindTargetInput(sContainerId) {
        var elInput = document.getElementById("inputPushTarget");
        if (!elInput) return;
        elInput.addEventListener("input", function () {
            _sPushTargetDirectory = elInput.value.trim();
            _fnScheduleDiffRefresh(sContainerId);
        });
    }

    function _fnBindTargetBrowse(sContainerId) {
        var elBtn = document.getElementById("btnPushTargetBrowse");
        if (!elBtn) return;
        elBtn.addEventListener("click", function () {
            VaibifyOverleafMirror.fnOpenTreePicker(
                sContainerId,
                _sPushTargetDirectory,
                function (sPath) {
                    _sPushTargetDirectory = sPath;
                    _fnUpdateTargetDisplay();
                    _fnScheduleDiffRefresh(sContainerId);
                }
            );
        });
    }

    function _fnRefreshFreshnessIndicatorInModal(sContainerId) {
        var elHost = document.getElementById("pushFreshnessIndicator");
        if (!elHost) return;
        (async function () {
            try {
                await VaibifyOverleafMirror.fnFetchMirrorTree(
                    sContainerId);
            } catch (error) {
                /* graceful: indicator will show "never" */
            }
            VaibifyOverleafMirror.fnRenderFreshnessIndicator(
                elHost, sContainerId);
        })();
    }

    async function _fnInitialOverleafDiff(sContainerId) {
        _fnShowAnnotationPending();
        await _fnPerformDiffRefresh(sContainerId);
    }

    function _fnScheduleDiffRefresh(sContainerId) {
        if (_sPushService !== "overleaf") return;
        _fnShowAnnotationPending();
        if (_timerDiffDebounce) clearTimeout(_timerDiffDebounce);
        _timerDiffDebounce = setTimeout(function () {
            _timerDiffDebounce = null;
            _fnPerformDiffRefresh(sContainerId);
        }, _I_DIFF_DEBOUNCE_MS);
    }

    async function _fnPerformDiffRefresh(sContainerId) {
        var iToken = ++_iDiffRequestToken;
        var listPaths = _listPushFiles.map(function (dictFile) {
            return dictFile.sPath;
        });
        if (listPaths.length === 0) {
            _fnApplyDiffResult({
                listNew: [], listOverwrite: [], listUnchanged: [],
                listConflicts: [], listCaseCollisions: [],
                sSuggestedTargetDirectory: "",
            }, iToken);
            return;
        }
        try {
            var dictResult =
                await VaibifyOverleafMirror.fdictFetchDiffFromServer(
                    sContainerId, listPaths, _sPushTargetDirectory);
            _fnApplyDiffResult(dictResult, iToken);
        } catch (error) {
            if (iToken !== _iDiffRequestToken) return;
            VaibifyApp.fnShowToast(
                _fsDescribeDiffError(error), "error");
            _fnShowAnnotationError();
        }
    }

    function _fsDescribeDiffError(error) {
        var sMessage = error && error.message ? error.message : "";
        if (sMessage.indexOf("Overleaf project ID not set") !== -1) {
            return "Connect Overleaf first (Sync \u2192 Connect) " +
                "to set the project ID before pushing.";
        }
        return sMessage || "Unable to fetch diff from Overleaf";
    }

    function _fnApplyDiffResult(dictResult, iToken) {
        if (iToken !== _iDiffRequestToken) return;
        _dictPushStatusByPath = _fdictIndexStatuses(dictResult);
        _listConflicts = dictResult.listConflicts || [];
        _listCaseCollisions = dictResult.listCaseCollisions || [];
        _sSuggestedTargetDirectory =
            dictResult.sSuggestedTargetDirectory || "";
        _fnReconcileTickStateForStatusTransitions();
        _fnRenderPushAnnotations();
        _fnRenderPushFileList();
        _fnUpdatePushButtonStates();
    }

    function _fdictIndexStatuses(dictResult) {
        var dictMap = {};
        (dictResult.listNew || []).forEach(function (d) {
            dictMap[d.sLocalPath] = "new";
        });
        (dictResult.listOverwrite || []).forEach(function (d) {
            dictMap[d.sLocalPath] = "overwrite";
        });
        (dictResult.listUnchanged || []).forEach(function (d) {
            dictMap[d.sLocalPath] = "unchanged";
        });
        return dictMap;
    }

    function _fnReconcileTickStateForStatusTransitions() {
        _listPushFiles.forEach(function (dictFile) {
            var sStatus = _dictPushStatusByPath[dictFile.sPath];
            if (sStatus === "unchanged") {
                _setUserTickedPaths.delete(dictFile.sPath);
                _setUserUntickedPaths.delete(dictFile.sPath);
            }
        });
    }

    function _fnShowAnnotationPending() {
        var elHost = document.getElementById("pushAnnotationHost");
        if (!elHost) return;
        elHost.innerHTML =
            '<div class="push-annotation-pending">' +
            'Checking remote\u2026</div>';
    }

    function _fnShowAnnotationError() {
        var elHost = document.getElementById("pushAnnotationHost");
        if (!elHost) return;
        elHost.innerHTML =
            '<div class="push-annotation-pending">' +
            'Remote check failed.</div>';
    }

    function _fnRenderPushAnnotations() {
        var elHost = document.getElementById("pushAnnotationHost");
        if (!elHost) return;
        elHost.innerHTML =
            _fsBuildCaseCollisionBannerHtml() +
            _fsBuildConflictBannerHtml();
        _fnWireCollisionBanner();
        _fnWireConflictCheckbox();
    }

    function _fsBuildCaseCollisionBannerHtml() {
        if (!_listCaseCollisions || _listCaseCollisions.length === 0) {
            return "";
        }
        var sCount = fsFormatFileCount(_listCaseCollisions.length);
        var sButton = "";
        var sIfIgnored = "";
        if (_sSuggestedTargetDirectory) {
            var sSuggested = VaibifyUtilities.fnEscapeHtml(
                _sSuggestedTargetDirectory);
            sButton =
                '<button type="button" class="btn btn-small" ' +
                'id="btnUseCanonicalCase">Use ' +
                sSuggested + '/</button>';
            sIfIgnored =
                '<p class="case-collision-intro">' +
                'Click <strong>Use ' + sSuggested + '/</strong> to ' +
                'snap the target directory to the existing Overleaf ' +
                'path. If you ignore this, the push will use the ' +
                'case you have typed above — Overleaf will touch the ' +
                'existing entry but show it under both spellings, ' +
                'which usually looks like duplicate files.</p>';
        }
        return (
            '<div class="case-collision-banner" role="status">' +
            '<div class="case-collision-heading">' +
            'Case mismatch with Overleaf (' + sCount + ')' +
            '</div>' +
            '<p class="case-collision-intro">' +
            'Overleaf treats directory names case-insensitively. ' +
            'Pushing to a different case than the existing entry ' +
            'can create phantom duplicate files.</p>' +
            sIfIgnored +
            sButton +
            '</div>'
        );
    }

    function _fsBuildConflictBannerHtml() {
        if (!_listConflicts || _listConflicts.length === 0) return "";
        var sRows = _listConflicts.map(
            _fsBuildConflictRowHtml).join("");
        return (
            '<div class="conflict-block" role="alert">' +
            '<div class="conflict-block-heading">' +
            'Conflicts detected (' + _listConflicts.length + ')' +
            '</div>' +
            '<p class="conflict-block-intro">' +
            'These files have been modified on Overleaf since ' +
            'your last push. Pushing will overwrite those changes.' +
            '</p>' +
            sRows +
            '<label class="conflict-override-label">' +
            '<input type="checkbox" id="inputConflictOverride"> ' +
            'Overwrite conflicts anyway' +
            '</label>' +
            '</div>'
        );
    }

    function _fsBuildConflictRowHtml(dictConflict) {
        var sBaseline = (dictConflict.sBaselineDigest || "")
            .substring(0, 8) || "(none)";
        var sCurrent = (dictConflict.sCurrentDigest || "")
            .substring(0, 8) || "(missing)";
        var sLocal = dictConflict.sLocalPath || "";
        var sRemote = dictConflict.sRemotePath || "";
        return (
            '<div class="conflict-row">' +
            '<div class="conflict-row-name">' +
            VaibifyUtilities.fnEscapeHtml(sLocal) +
            ' <span class="diff-remote-path">&rarr; ' +
            VaibifyUtilities.fnEscapeHtml(sRemote) + '</span></div>' +
            '<div class="conflict-row-digests">' +
            '<span>Last pushed: <code>' +
            VaibifyUtilities.fnEscapeHtml(sBaseline) + '</code></span>' +
            '<span>Current remote: <code>' +
            VaibifyUtilities.fnEscapeHtml(sCurrent) + '</code></span>' +
            '</div></div>'
        );
    }

    function _fnWireCollisionBanner() {
        var elBtn = document.getElementById("btnUseCanonicalCase");
        if (!elBtn) return;
        elBtn.addEventListener("click", function () {
            _sPushTargetDirectory = _sSuggestedTargetDirectory;
            _fnUpdateTargetDisplay();
            var sContainerId = VaibifyApp.fsGetContainerId();
            _fnScheduleDiffRefresh(sContainerId);
        });
    }

    function _fnWireConflictCheckbox() {
        var elCheckbox = document.getElementById(
            "inputConflictOverride");
        if (!elCheckbox) return;
        elCheckbox.addEventListener("change",
            _fnUpdatePushButtonStates);
    }

    function _fnRenderPushFileList() {
        var elList = document.getElementById("modalPushFileList");
        if (!elList) return;
        var bOverleaf = _sPushService === "overleaf";
        elList.innerHTML = _listPushFiles.map(function (dictFile) {
            return _fsBuildPushFileRowHtml(dictFile, bOverleaf);
        }).join("");
        _fnBindPushFileRowEvents();
    }

    function _fsBuildPushFileRowHtml(dictFile, bOverleaf) {
        var bSupporting = bOverleaf &&
            dictFile.sCategory === "supporting";
        if (bSupporting) {
            return _fsBuildSupportingRowHtml(dictFile);
        }
        var sStatus = _dictPushStatusByPath[dictFile.sPath] || "";
        var bUnchanged = sStatus === "unchanged";
        var bChecked = _fbRowShouldBeChecked(
            dictFile.sPath, sStatus);
        var sClass = "push-file-row" +
            (bUnchanged ? " push-file-unchanged" : "");
        var sBadge = sStatus
            ? _fsBuildStatusBadgeHtml(sStatus)
            : "";
        return (
            '<div class="' + sClass + '">' +
            '<input type="checkbox" class="push-file-checkbox" ' +
            'data-path="' +
            VaibifyUtilities.fnEscapeHtml(dictFile.sPath) + '"' +
            (bChecked ? " checked" : "") +
            (bUnchanged ? " disabled" : "") + '>' +
            '<span class="push-file-name">' +
            VaibifyUtilities.fnEscapeHtml(dictFile.sPath) +
            '</span>' + sBadge +
            '</div>'
        );
    }

    function _fsBuildSupportingRowHtml(dictFile) {
        return (
            '<div class="push-file-row push-file-supporting">' +
            '<input type="checkbox" class="push-file-checkbox" ' +
            'data-path="' +
            VaibifyUtilities.fnEscapeHtml(dictFile.sPath) +
            '" disabled>' +
            '<span class="push-file-name">' +
            VaibifyUtilities.fnEscapeHtml(dictFile.sPath) +
            ' (supporting)</span></div>'
        );
    }

    function _fsBuildStatusBadgeHtml(sStatus) {
        var dictLabels = {
            "new": "new",
            "overwrite": "overwrite",
            "unchanged": "unchanged",
        };
        var sLabel = dictLabels[sStatus] || sStatus;
        return (
            '<span class="push-file-status-badge badge-' +
            VaibifyUtilities.fnEscapeHtml(sStatus) + '">' +
            VaibifyUtilities.fnEscapeHtml(sLabel) + '</span>'
        );
    }

    function _fbRowShouldBeChecked(sPath, sStatus) {
        if (sStatus === "unchanged") return false;
        if (sStatus === "new" || sStatus === "overwrite") {
            if (_setUserUntickedPaths.has(sPath)) return false;
            return true;
        }
        if (_setUserTickedPaths.has(sPath)) return true;
        if (_setUserUntickedPaths.has(sPath)) return false;
        return true;
    }

    function _fnBindPushFileRowEvents() {
        document.querySelectorAll(".push-file-checkbox").forEach(
            function (elCheckbox) {
                elCheckbox.addEventListener(
                    "change", _fnHandleRowToggle);
            });
    }

    function _fnHandleRowToggle(event) {
        var sPath = event.currentTarget.dataset.path;
        if (!sPath) return;
        if (event.currentTarget.checked) {
            _setUserTickedPaths.add(sPath);
            _setUserUntickedPaths.delete(sPath);
        } else {
            _setUserUntickedPaths.add(sPath);
            _setUserTickedPaths.delete(sPath);
        }
        _fnUpdatePushButtonStates();
    }

    function _flistSelectedPaths() {
        var listPaths = [];
        document.querySelectorAll(
            ".push-file-checkbox:checked"
        ).forEach(function (el) {
            listPaths.push(el.dataset.path);
        });
        return listPaths;
    }

    function _flistAllPushablePaths() {
        var listPaths = [];
        _listPushFiles.forEach(function (dictFile) {
            var sStatus = _dictPushStatusByPath[dictFile.sPath];
            if (sStatus === "new" || sStatus === "overwrite") {
                listPaths.push(dictFile.sPath);
            }
        });
        return listPaths;
    }

    function _fbSubmissionIsBlockedByConflicts(listPaths) {
        if (!_listConflicts || _listConflicts.length === 0) {
            return false;
        }
        var setPaths = new Set(listPaths);
        var bAnyConflicted = _listConflicts.some(function (dict) {
            return setPaths.has(dict.sLocalPath);
        });
        if (!bAnyConflicted) return false;
        var elCheckbox = document.getElementById(
            "inputConflictOverride");
        return !(elCheckbox && elCheckbox.checked);
    }

    function _fnUpdatePushButtonStates() {
        var elSelected = document.getElementById("btnPushSelected");
        var elAll = document.getElementById("btnPushAll");
        if (_sPushService !== "overleaf") {
            if (elSelected) {
                elSelected.disabled =
                    _flistSelectedPaths().length === 0;
            }
            return;
        }
        var listSelected = _flistSelectedPaths();
        var listAll = _flistAllPushablePaths();
        if (elSelected) {
            elSelected.disabled =
                listSelected.length === 0 ||
                _fbSubmissionIsBlockedByConflicts(listSelected);
        }
        if (elAll) {
            elAll.disabled =
                listAll.length === 0 ||
                _fbSubmissionIsBlockedByConflicts(listAll);
        }
    }

    async function fnHandlePushSelected() {
        var listPaths = _flistSelectedPaths();
        await _fnBeginPush(listPaths);
    }

    async function fnHandlePushAll() {
        if (_sPushService !== "overleaf") {
            await fnHandlePushSelected();
            return;
        }
        var listPaths = _flistAllPushablePaths();
        await _fnBeginPush(listPaths);
    }

    async function _fnBeginPush(listPaths) {
        if (listPaths.length === 0) {
            VaibifyApp.fnShowToast("No files selected", "error");
            return;
        }
        if (_sPushService === "overleaf") {
            if (!_fbValidateTargetDirectory()) return;
            _fnConfirmAndDispatchOverleafPush(listPaths);
            return;
        }
        await _fnDispatchPush(listPaths);
    }

    function _fbValidateTargetDirectory() {
        var sTarget = (_sPushTargetDirectory || "").trim();
        if (sTarget === "") return true;
        if (sTarget.charAt(0) === "/" || sTarget.charAt(0) === "\\") {
            VaibifyApp.fnShowToast(
                "Target directory must not start with a slash.",
                "error");
            return false;
        }
        var listSegments = sTarget.split("/");
        for (var iIndex = 0; iIndex < listSegments.length; iIndex += 1) {
            if (listSegments[iIndex] === "..") {
                VaibifyApp.fnShowToast(
                    "Target directory must not contain '..'.",
                    "error");
                return false;
            }
        }
        return true;
    }

    function _fnConfirmAndDispatchOverleafPush(listPaths) {
        var dictWorkflow = VaibifyApp.fdictGetWorkflow() || {};
        var sProjectId = dictWorkflow.sOverleafProjectId || "";
        var sMessage = "Push " + fsFormatFileCount(listPaths.length) +
            " to Overleaf project `" + sProjectId + "`?";
        var dictDetails = {
            sDetails: listPaths.join("\n"),
        };
        VaibifyModals.fnShowConfirmModal(
            "Confirm Overleaf push",
            sMessage,
            function () { _fnDispatchPush(listPaths); },
            dictDetails
        );
    }

    async function _fnReviewBindingThenRetry(error, fpromiseRetry) {
        /* The binding module opens the review; a confirmation made in
           the same view retries the push once, and a second refusal is
           reported as it is. */
        await VaibifyRemoteBindings.fnResolveRefusalThenRetry(
            error,
            function (sMessage) { VaibifyApp.fnShowToast(sMessage, "warning"); },
            fpromiseRetry);
    }

    async function _fnDispatchPush(listPaths, bBindingReviewed) {
        document.getElementById("modalPush").style.display = "none";
        var sServiceLabel = _fsServiceLabel(_sPushService);
        var elProgress = _fnShowPushProgressToast(
            listPaths.length, sServiceLabel,
        );
        var sEndpoint = _fsServiceEndpoint(_sPushService);
        var sAction = _fsServiceAction(_sPushService);
        var sContainerId = VaibifyApp.fsGetContainerId();
        var dictBody = {listFilePaths: listPaths};
        if (_sPushService === "overleaf" && _sPushTargetDirectory) {
            dictBody.sTargetDirectory = _sPushTargetDirectory;
        }
        try {
            var dictResult = await VaibifyApi.fdictPost(
                sEndpoint + sContainerId + "/" + sAction, dictBody
            );
            _fnRemoveToast(elProgress);
            if (!dictResult.bSuccess) {
                if (dictResult.sErrorType === "indeterminate") {
                    _fnHandleIndeterminatePushResult(
                        sContainerId, dictResult);
                    return;
                }
                fnShowSyncError(dictResult, _sPushService);
                return;
            }
            _fnSurfacePushSuccess(dictResult);
            await _fnRefreshBadgesAfterSync(sContainerId);
            VaibifyApp.fnRenderStepList();
        } catch (error) {
            _fnRemoveToast(elProgress);
            if (!bBindingReviewed &&
                    VaibifyRemoteBindings.fbRefusalNeedsABinding(error)) {
                var sService = _sPushService;
                await _fnReviewBindingThenRetry(error, function () {
                    _sPushService = sService;
                    return _fnDispatchPush(listPaths, true);
                });
                return;
            }
            VaibifyApp.fnShowToast(
                _fsSanitizeError(error.message), "error");
        }
    }

    function _fnSurfacePushSuccess(dictResult) {
        if (_sPushService === "zenodo" && dictResult.sDoi) {
            _fnShowZenodoSuccessToast(dictResult);
            if (typeof VaibifyZenodoDepositCard !== "undefined") {
                VaibifyZenodoDepositCard.fnUpdateFromPushResult(
                    dictResult);
            }
        } else {
            VaibifyApp.fnShowToast("Push complete!", "success");
        }
        if (dictResult.sPostPushVerifyWarning) {
            VaibifyApp.fnShowToast(
                dictResult.sPostPushVerifyWarning, "warning");
        }
        if (dictResult.sBookkeepingWarning) {
            VaibifyApp.fnShowToast(
                dictResult.sBookkeepingWarning, "info");
        }
        if (dictResult.sProofReceiptWarning) {
            VaibifyApp.fnShowToast(
                dictResult.sProofReceiptWarning, "warning");
        }
        _fnSurfaceCompletion(dictResult.dictCompletion);
    }

    function _fnSurfaceCompletion(dictCompletion) {
        /* The completion version the archive tried right after its
           checkpoint, in the server's words: archived, or why not --
           in which case the Zenodo row offers it once Level 2 holds. */
        if (!dictCompletion) return;
        if (dictCompletion.bCompleted === true) {
            VaibifyApp.fnShowToast("Completion version archived" +
                (dictCompletion.sDoi ? " (" + dictCompletion.sDoi + ")"
                    : "") + "." +
                (dictCompletion.sPostCompletionVerifyWarning
                    ? " Its verification did not complete: " +
                      dictCompletion.sPostCompletionVerifyWarning : ""),
                dictCompletion.sPostCompletionVerifyWarning
                    ? "warning" : "success");
            return;
        }
        VaibifyApp.fnShowToast("No completion version yet: " +
            (dictCompletion.sReason || dictCompletion.sMessage ||
             "no reason was given"), "info");
    }

    async function _fnRefreshBadgesAfterSync(sContainerId) {
        if (typeof VaibifyGitBadges === "undefined") return;
        try {
            await VaibifyGitBadges.fnRefresh(sContainerId);
        } catch (error) { /* badge refresh is best-effort */ }
    }

    function _fnHandleIndeterminatePushResult(
        sContainerId, dictResult,
    ) {
        VaibifyApp.fnShowToast(
            (dictResult.sMessage ||
                "The push outcome could not be confirmed.") +
            " Checking GitHub now…", "info");
        _fnRefreshRemotesFromGithub(sContainerId);
    }

    async function _fnRefreshRemotesFromGithub(sContainerId) {
        var sId = sContainerId || VaibifyApp.fsGetContainerId();
        if (!sId) return;
        try {
            await VaibifyApi.fdictPost(
                "/api/git/" + encodeURIComponent(sId) +
                "/refresh-remotes", {bForce: true});
            await _fnRefreshBadgesAfterSync(sId);
            VaibifyApp.fnRenderStepList();
            VaibifyApp.fnShowToast(
                "Refreshed from GitHub.", "success");
        } catch (error) {
            VaibifyApp.fnShowToast(
                _fsSanitizeError(error.message), "error");
        }
    }

    function _fsServiceLabel(sService) {
        if (sService === "overleaf") return "Overleaf";
        if (sService === "zenodo") return "Zenodo";
        return "GitHub";
    }

    function _fnShowPushProgressToast(iCount, sServiceLabel) {
        var elContainer = document.getElementById("toastContainer");
        if (!elContainer) return null;
        var elToast = document.createElement("div");
        elToast.className = "toast toast-progress";
        elToast.innerHTML =
            '<span class="toast-spinner" aria-hidden="true"></span>' +
            '<span class="toast-progress-text">Pushing ' +
            VaibifyUtilities.fnEscapeHtml(fsFormatFileCount(iCount)) +
            ' to ' + VaibifyUtilities.fnEscapeHtml(sServiceLabel) +
            '... this can take a while for large archives.</span>';
        elContainer.appendChild(elToast);
        return elToast;
    }

    function _fnRemoveToast(elToast) {
        if (elToast && elToast.parentNode) {
            elToast.parentNode.removeChild(elToast);
        }
    }

    function _fnShowZenodoSuccessToast(dictResult) {
        var elContainer = document.getElementById("toastContainer");
        if (!elContainer) return;
        var sDoi = VaibifyUtilities.fnEscapeHtml(dictResult.sDoi || "");
        var sUrl = dictResult.sHtmlUrl || "";
        var sSafeUrl = _fbSafeZenodoUrl(sUrl) ?
            VaibifyUtilities.fnEscapeHtml(sUrl) : "";
        var elToast = document.createElement("div");
        elToast.className = "toast success toast-zenodo";
        elToast.innerHTML =
            '<div class="toast-zenodo-title">Published to Zenodo</div>' +
            '<div class="toast-zenodo-doi">DOI: ' +
            '<code>' + sDoi + '</code> ' +
            '<button type="button" class="toast-zenodo-copy" ' +
            'data-doi="' + sDoi + '">Copy</button></div>' +
            (sSafeUrl
                ? '<div class="toast-zenodo-link">' +
                  '<a href="' + sSafeUrl +
                  '" target="_blank" rel="noopener">' +
                  'Open on Zenodo</a></div>'
                : '') +
            '<button class="toast-close">&times;</button>';
        elToast.querySelector(".toast-close").addEventListener(
            "click", function () { elToast.remove(); });
        var elCopy = elToast.querySelector(".toast-zenodo-copy");
        if (elCopy) {
            elCopy.addEventListener("click", function () {
                VaibifyFileOps.fpromiseCopyText(dictResult.sDoi || "")
                    .then(function (bCopied) {
                        elCopy.textContent = bCopied
                            ? "Copied" : "Copy failed";
                    });
            });
        }
        elContainer.appendChild(elToast);
    }

    function _fbSafeZenodoUrl(sUrl) {
        if (!sUrl) return false;
        return sUrl.indexOf("https://zenodo.org/") === 0 ||
            sUrl.indexOf("https://sandbox.zenodo.org/") === 0;
    }

    function fsFormatFileCount(iCount) {
        if (iCount === 1) return "1 file";
        return iCount + " files";
    }

    function fnShowSyncError(dictResult, sService) {
        var sErrorType = dictResult.sErrorType || "unknown";
        if (sErrorType === "authorIdentity") {
            fnOpenGitIdentityModal();
            return;
        }
        var sMessage = _fsLookupSyncErrorMessage(
            sService, sErrorType) ||
            dictResult.sMessage || "Unknown error";
        var sTitle = _fsBuildErrorTitle(
            sService, sErrorType, dictResult.sMessage || "");
        if (sErrorType === "unknown") {
            _fnShowErrorModalWithRaw(
                sTitle, sMessage, dictResult.sMessage || "");
            return;
        }
        _fnShowErrorModal(sTitle + "\n\n" + sMessage);
    }


    function _fsBuildErrorTitle(sService, sErrorType, sRawMessage) {
        if (sErrorType !== "unknown") {
            return (sService || "Sync") + " failed: " + sErrorType;
        }
        var sHeadline = _fsFirstNonEmptyLine(sRawMessage);
        if (!sHeadline) {
            return (sService || "Sync") + " failed: unknown";
        }
        return (sService || "Sync") + " failed: " +
            sHeadline.substring(0, 120);
    }


    function _fsFirstNonEmptyLine(sText) {
        if (!sText) return "";
        var aLines = String(sText).split("\n");
        for (var i = 0; i < aLines.length; i++) {
            var sLine = aLines[i].trim();
            if (sLine) return sLine;
        }
        return "";
    }

    function _fsServiceEndpoint(sService) {
        if (sService === "overleaf") return "/api/overleaf/";
        if (sService === "zenodo") return "/api/zenodo/";
        return "/api/github/";
    }

    function _fsServiceAction(sService) {
        if (sService === "zenodo") return "archive";
        return "push";
    }

    function fnBindPushModalEvents() {
        document.getElementById("btnPushCancel").addEventListener(
            "click", function () {
                document.getElementById("modalPush")
                    .style.display = "none";
            }
        );
        document.getElementById("btnPushSelected").addEventListener(
            "click", fnHandlePushSelected);
        var elAll = document.getElementById("btnPushAll");
        if (elAll) {
            elAll.addEventListener("click", fnHandlePushAll);
        }
        var elEditMeta = document.getElementById(
            "btnPushEditZenodoMetadata");
        if (elEditMeta) {
            elEditMeta.addEventListener("click", async function () {
                document.getElementById("modalPush")
                    .style.display = "none";
                await fnOpenZenodoMetadataModal();
            });
        }
        fnBindConnectionSetupEvents();
    }

    var _S_GITHUB_CREDENTIAL_EXPLANATION =
        "vaibify pushes to GitHub with your gh login and stores no " +
        "GitHub token of its own. To change which account pushes, run " +
        "'gh auth login' in a terminal on this computer. To push to " +
        "another repository, change the project repository's origin " +
        "remote.";

    async function fnShowConnectionSetup(sService) {
        var elModal = document.getElementById("modalConnectionSetup");
        if (sService === "github") {
            fnShowHelpPopup(_S_GITHUB_CREDENTIAL_EXPLANATION);
            return;
        }
        elModal.dataset.service = sService;
        _fnShowSetupFailure("");
        document.getElementById("inputSetupProjectId").readOnly = false;
        _fnShowOverleafSharedNote(sService === "overleaf");
        var elProjectId = document.getElementById(
            "groupSetupProjectId");
        var elToken = document.getElementById("groupSetupToken");
        var elZenodoInstance = document.getElementById(
            "groupSetupZenodoInstance");
        elProjectId.style.display = "none";
        elToken.style.display = "none";
        if (elZenodoInstance) elZenodoInstance.style.display = "none";
        if (sService === "overleaf") {
            await _fnSetupOverleafFields(elProjectId, elToken, elModal);
        } else {
            _fnSetupZenodoFields(elToken, elModal);
        }
        elModal.style.display = "flex";
        _fnAttachConnectionSetupEscape();
        _fnFocusFirstConnectionSetupInput(elModal);
    }


    /* A credential-only open: the promotion needs a PRODUCTION token
       and must NOT record production as where this project publishes.
       That instance lives in project.json, which Level 2 compares, and
       it is shared with every declared record — writing it would stale
       the deposit just minted and send retained sandbox records to the
       wrong host. So this opener preselects the instance, sets the
       credential-only flag the backend honours, and resolves a promise
       the caller awaits rather than dropping the researcher into the
       push modal. */
    var _fnResolveCredentialOnly = null;

    var _sLastCredentialFailure = "";

    function fpromiseConnectZenodoCredentialOnly(sInstance) {
        return _fpromiseOpenCredentialOnly("zenodo", function () {
            _fnPreselectZenodoInstance(sInstance);
        }).then(function (dictOutcome) {
            return dictOutcome.bConnected;
        });
    }

    function fpromiseStoreCredentialForReview(sService, dictTarget) {
        /* The remote-binding review's token box. Resolves
           {bConnected, sMessage} when the box closes: stored, or
           cancelled carrying the sentence of the last failed store, so
           the review can show why nothing was stored. */
        return _fpromiseOpenCredentialOnly(sService, function () {
            if (sService === "overleaf") {
                _fnFixOverleafProjectForReview(dictTarget.sProjectId);
            } else {
                _fnPreselectZenodoInstance(dictTarget.sInstance);
            }
        });
    }

    function _fpromiseOpenCredentialOnly(sService, fnPrepare) {
        var elModal = document.getElementById("modalConnectionSetup");
        _fnSettleCredentialOnly(false);
        return new Promise(function (fnResolve) {
            _fnResolveCredentialOnly = fnResolve;
            _sLastCredentialFailure = "";
            elModal.dataset.credentialOnly = "1";
            fnShowConnectionSetup(sService).then(function () {
                elModal.dataset.credentialOnly = "1";
                fnPrepare();
            });
        });
    }

    function _fnFixOverleafProjectForReview(sProjectId) {
        /* The review is ABOUT this project, so its ID is shown and
           fixed, and a new token is asked for rather than the stored
           one being offered again. */
        var elProjectId = document.getElementById("inputSetupProjectId");
        elProjectId.value = sProjectId || "";
        elProjectId.readOnly = true;
        _fnRemoveOverleafReuseRow();
        document.getElementById("groupSetupToken").style.display = "";
    }

    function _fnPreselectZenodoInstance(sInstance) {
        var listRadios = document.querySelectorAll(
            'input[name="zenodoInstance"]');
        for (var iRadio = 0; iRadio < listRadios.length; iRadio += 1) {
            if (listRadios[iRadio].value === sInstance) {
                listRadios[iRadio].checked = true;
            }
        }
        _fnUpdateZenodoTokenLink(sInstance);
    }

    function _fnSettleCredentialOnly(bConnected) {
        /* Cancelling resolves rather than leaving the caller awaiting
           forever: a promotion that was declined a token has to report
           that, not hang. */
        var elModal = document.getElementById("modalConnectionSetup");
        delete elModal.dataset.credentialOnly;
        if (!_fnResolveCredentialOnly) return;
        var fnResolve = _fnResolveCredentialOnly;
        _fnResolveCredentialOnly = null;
        fnResolve({
            bConnected: Boolean(bConnected),
            sMessage: bConnected ? "" : _sLastCredentialFailure,
        });
    }

    function _fnShowSetupFailure(sMessage) {
        /* A failed store's sentence stays in the box, beside the field
           the researcher will correct; a toast disappears before it is
           read (researcher-reported, 2026-11-24). */
        var elFailure = document.getElementById("setupFailureMessage");
        if (sMessage) _sLastCredentialFailure = sMessage;
        if (!elFailure) return;
        elFailure.textContent = sMessage || "";
        elFailure.hidden = !sMessage;
    }

    function _fnShowOverleafSharedNote(bShow) {
        var elNote = document.getElementById("noteSetupOverleafShared");
        if (elNote) elNote.hidden = !bShow;
    }


    var _fnConnectionSetupEscapeHandler = null;


    function _fnAttachConnectionSetupEscape() {
        _fnConnectionSetupEscapeHandler = function (event) {
            if (event.key === "Escape") {
                event.stopPropagation();
                _fnHideConnectionSetup();
            }
        };
        document.addEventListener(
            "keydown", _fnConnectionSetupEscapeHandler);
    }


    function _fnDetachConnectionSetupEscape() {
        if (!_fnConnectionSetupEscapeHandler) return;
        document.removeEventListener(
            "keydown", _fnConnectionSetupEscapeHandler);
        _fnConnectionSetupEscapeHandler = null;
    }


    function _fnHideConnectionSetup() {
        document.getElementById("modalConnectionSetup")
            .style.display = "none";
        _fnDetachConnectionSetupEscape();
        _fnSettleCredentialOnly(false);
    }


    function _fnFocusFirstConnectionSetupInput(elModal) {
        var listInputs = elModal.querySelectorAll(
            "input[type='text'], input[type='password'], " +
            "input[type='radio']:checked");
        for (var i = 0; i < listInputs.length; i++) {
            if (listInputs[i].offsetParent !== null) {
                listInputs[i].focus();
                return;
            }
        }
    }

    async function _fnSetupOverleafFields(elProjectId, elToken, elModal) {
        elProjectId.style.display = "";
        elToken.style.display = "";
        _fnApplyOverleafLabels();
        document.getElementById("modalConnectionTitle")
            .textContent = "Connect to Overleaf";
        _fnRemoveOverleafReuseRow();
        if (elModal.dataset.credentialOnly === "1") return;
        var bHasStored = await _fbHostHasOverleafCredential();
        if (bHasStored && elModal.dataset.credentialOnly !== "1") {
            _fnShowOverleafReuseOption(elModal);
        }
    }

    function _fnApplyOverleafLabels() {
        var elLabel = document.getElementById("labelSetupToken");
        var elHelp = document.getElementById("helpSetupToken");
        elLabel.textContent = "Overleaf Git Token ";
        if (elHelp) {
            elHelp.setAttribute("title",
                "Overleaf has no direct upload API, so vaibify " +
                "pushes via its git bridge. This needs a git " +
                "authentication token (not your login password). " +
                "On overleaf.com, open Account Settings and find " +
                "the Git integration section to generate one. " +
                "Paste the token here.");
            elLabel.appendChild(elHelp);
        }
    }

    async function _fbHostHasOverleafCredential() {
        var sContainerId = VaibifyApp.fsGetContainerId();
        if (!sContainerId) return false;
        try {
            var dictResult = await VaibifyApi.fdictGet(
                "/api/sync/" + sContainerId +
                "/has-credential/overleaf"
            );
            return !!(dictResult && dictResult.bHasCredential);
        } catch (error) {
            return false;
        }
    }

    function _fnRemoveOverleafReuseRow() {
        var elExisting = document.getElementById(
            "rowOverleafReuse");
        if (elExisting) elExisting.remove();
    }

    function _fnShowOverleafReuseOption(elModal) {
        var elToken = document.getElementById("groupSetupToken");
        elToken.style.display = "none";
        var elRow = document.createElement("div");
        elRow.id = "rowOverleafReuse";
        elRow.className = "setup-reuse-row";
        elRow.innerHTML =
            '<p>A saved Overleaf token is already on this host. ' +
            'You can reuse it or replace it.</p>' +
            '<div class="setup-reuse-buttons">' +
            '<button type="button" id="btnOverleafReuse">' +
            'Reuse saved token</button>' +
            '<button type="button" id="btnOverleafReplace">' +
            'Enter new token</button></div>';
        elToken.parentNode.insertBefore(elRow, elToken);
        document.getElementById("btnOverleafReuse")
            .addEventListener("click", _fnHandleOverleafReuse);
        document.getElementById("btnOverleafReplace")
            .addEventListener("click", function () {
                elRow.remove();
                elToken.style.display = "";
            });
    }

    async function _fnHandleOverleafReuse() {
        var elModal = document.getElementById("modalConnectionSetup");
        var sProjectId = document.getElementById(
            "inputSetupProjectId").value.trim();
        var sContainerId = VaibifyApp.fsGetContainerId();
        var dictBody = {
            sService: "overleaf", sProjectId: sProjectId,
        };
        try {
            var dictResult = await VaibifyApi.fdictPost(
                "/api/sync/" + sContainerId + "/setup", dictBody
            );
            if (dictResult.bConnected) {
                elModal.style.display = "none";
                _fnDetachConnectionSetupEscape();
                VaibifyApp.fnShowToast("Connected!", "success");
                fnOpenPushModal("overleaf");
            } else {
                _fnShowSetupFailure(
                    dictResult.sMessage || "Connection failed");
            }
        } catch (error) {
            _fnShowSetupFailure(_fsSanitizeError(error.message));
        }
    }

    function _fnSetupZenodoFields(elToken, elModal) {
        elToken.style.display = "";
        var elLabel = document.getElementById("labelSetupToken");
        var elHelp = document.getElementById("helpSetupToken");
        elLabel.textContent = "Zenodo API Token ";
        if (elHelp) elLabel.appendChild(elHelp);
        document.getElementById("modalConnectionTitle")
            .textContent = "Connect to Zenodo";
        var elInstance = document.getElementById(
            "groupSetupZenodoInstance");
        if (elInstance) {
            elInstance.style.display = "";
            _fnBindZenodoInstanceChange();
            _fnUpdateZenodoTokenLink(_fsReadZenodoInstance());
        }
    }

    function _fsReadZenodoInstance() {
        var elChecked = document.querySelector(
            'input[name="zenodoInstance"]:checked');
        if (elChecked && elChecked.value) return elChecked.value;
        return "sandbox";
    }

    function _fnBindZenodoInstanceChange() {
        var listRadios = document.querySelectorAll(
            'input[name="zenodoInstance"]');
        for (var iRadio = 0; iRadio < listRadios.length; iRadio += 1) {
            listRadios[iRadio].onchange = function () {
                _fnUpdateZenodoTokenLink(_fsReadZenodoInstance());
            };
        }
    }

    function _fnUpdateZenodoTokenLink(sInstance) {
        var elLink = document.getElementById("linkZenodoTokens");
        if (!elLink) return;
        var sHost = (sInstance === "production")
            ? "zenodo.org" : "sandbox.zenodo.org";
        var sUrl = "https://" + sHost +
            "/account/settings/applications/";
        elLink.href = sUrl;
        elLink.textContent = sHost +
            "/account/settings/applications/";
        // The token help tooltip must name the SAME instance the link
        // points at. Its static text once said "go to zenodo.org"
        // unconditionally, which walked a researcher with Sandbox
        // selected into creating a production token — rejected with a
        // message about scopes.
        var elHelp = document.getElementById("helpSetupToken");
        if (elHelp) {
            elHelp.setAttribute("title",
                "On " + sHost + " (the link opens the right page): " +
                "Account → Settings → Applications → Personal " +
                "access tokens → New Token. Enable deposit:actions " +
                "and deposit:write scopes. Sandbox and production " +
                "are separate sites with separate accounts and " +
                "tokens.");
        }
    }

    function fnBindConnectionSetupEvents() {
        document.getElementById("btnSetupCancel").addEventListener(
            "click", _fnHideConnectionSetup
        );
        document.getElementById("btnSetupSave").addEventListener(
            "click", _fnHandleSetupSave
        );
        document.addEventListener("click", function (event) {
            var elHelp = event.target.closest(".help-icon");
            if (!elHelp) return;
            var sText = elHelp.getAttribute("title");
            if (!sText) return;
            event.preventDefault();
            event.stopPropagation();
            fnShowHelpPopup(sText);
        });
    }

    function fnShowHelpPopup(sText) {
        var elExisting = document.getElementById("popupHelp");
        if (elExisting) elExisting.remove();
        var elPopup = document.createElement("div");
        elPopup.id = "popupHelp";
        elPopup.className = "help-popup";
        elPopup.innerHTML =
            '<div class="help-popup-content">' +
            '<span class="help-popup-close">&times;</span>' +
            '<p>' + VaibifyUtilities.fnEscapeHtml(sText) + '</p></div>';
        document.body.appendChild(elPopup);
        elPopup.querySelector(".help-popup-close").addEventListener(
            "click", function () { elPopup.remove(); }
        );
    }

    var _bSetupSaveInFlight = false;

    async function _fnHandleSetupSave() {
        /* One store at a time: a second click while the first is being
           checked would race two candidates for one slot. */
        if (_bSetupSaveInFlight) return;
        _bSetupSaveInFlight = true;
        var elSave = document.getElementById("btnSetupSave");
        elSave.disabled = true;
        try {
            await _fnSubmitSetup();
        } finally {
            _bSetupSaveInFlight = false;
            elSave.disabled = false;
        }
    }

    function _fdictBuildSetupBody(elModal) {
        var sService = elModal.dataset.service;
        var dictBody = { sService: sService };
        var sProjectId = document.getElementById(
            "inputSetupProjectId").value.trim();
        var sToken = document.getElementById(
            "inputSetupToken").value.trim();
        if (sProjectId) dictBody.sProjectId = sProjectId;
        if (sToken) dictBody.sToken = sToken;
        if (sService === "zenodo") {
            dictBody.sZenodoInstance = _fsReadZenodoInstance();
        }
        if (elModal.dataset.credentialOnly === "1") {
            dictBody.bCredentialOnly = true;
        }
        return dictBody;
    }

    async function _fnSubmitSetup() {
        var elModal = document.getElementById("modalConnectionSetup");
        var dictBody = _fdictBuildSetupBody(elModal);
        var bCredentialOnly = dictBody.bCredentialOnly === true;
        var dictResult;
        try {
            dictResult = await VaibifyApi.fdictPost(
                "/api/sync/" + VaibifyApp.fsGetContainerId() + "/setup",
                dictBody
            );
        } catch (error) {
            _fnShowSetupFailure(_fsSanitizeError(error.message));
            return;
        }
        if (!dictResult.bConnected) {
            _fnShowSetupFailure(dictResult.sMessage || "Connection failed");
            return;
        }
        _fnShowSetupFailure("");
        if (bCredentialOnly) {
            elModal.style.display = "none";
            _fnDetachConnectionSetupEscape();
            _fnSettleCredentialOnly(true);
            return;
        }
        _fnHideConnectionSetup();
        VaibifyApp.fnShowToast("Connected!", "success");
        fnOpenPushModal(dictBody.sService);
    }

    function _fsSanitizeError(sMessage) {
        return VaibifyUtilities.fsSanitizeErrorForUser(sMessage);
    }

    function _fnShowErrorModal(sMessage) {
        var elModal = document.getElementById("modalError");
        var elContent = document.getElementById("modalErrorContent");
        // A sync failure is not a pipeline failure; the shared modal
        // is retitled per opener (VaibifyModals sets it back for the
        // pipeline flows), so a researcher's Zenodo problem stops
        // being announced as a "Pipeline Error".
        _fnSetErrorModalTitle();
        elContent.textContent = _fsSanitizeError(sMessage);
        elModal.style.display = "flex";
    }

    function _fnSetErrorModalTitle() {
        var elTitle = document.getElementById("modalErrorTitle");
        if (elTitle) elTitle.textContent = "Sync Error";
    }

    var _RE_GH_CLASSIC_TOKEN = /gh[oprsu]_[A-Za-z0-9]{20,}/g;
    var _RE_GH_FINEGRAINED_TOKEN = /github_pat_[A-Za-z0-9_]{20,}/g;
    var _RE_GLPAT_TOKEN = /glpat-[A-Za-z0-9_-]{20,}/g;
    var _RE_URL_USERINFO = /(https?:\/\/)[^\/\s@]+@/gi;
    /* No "/" in the token class: with it, any absolute path 40+
       characters long matched as one giant token — a host project's
       own file path rendered as [redacted-token] in the raw-error
       pane, hiding exactly the detail that pane exists to show
       (live, 2026-08-17). A slash now delimits candidates, so only
       slash-free 40+ runs (real token shapes) are redacted. */
    var _RE_BEARER_TOKEN =
        /(^|[^A-Za-z0-9+=_-])([A-Za-z0-9+=_-]{40,})(?=[^A-Za-z0-9+=_-]|$)/g;
    var _I_RAW_ERROR_MAX_LENGTH = 1000;

    function _fsSanitizeRawError(sRaw) {
        if (!sRaw) return "";
        var sCleaned = String(sRaw)
            .replace(_RE_GH_CLASSIC_TOKEN, "[redacted-token]")
            .replace(_RE_GH_FINEGRAINED_TOKEN, "[redacted-token]")
            .replace(_RE_GLPAT_TOKEN, "[redacted-token]")
            .replace(_RE_URL_USERINFO, "$1[redacted-userinfo]@")
            .replace(_RE_BEARER_TOKEN, "$1[redacted-token]");
        if (sCleaned.length > _I_RAW_ERROR_MAX_LENGTH) {
            sCleaned = sCleaned.substring(
                0, _I_RAW_ERROR_MAX_LENGTH) + "…";
        }
        return sCleaned;
    }

    function _fnShowErrorModalWithRaw(sTitle, sMessage, sRaw) {
        var elModal = document.getElementById("modalError");
        var elContent = document.getElementById("modalErrorContent");
        _fnSetErrorModalTitle();
        var sBody = _fsSanitizeError(sTitle + "\n\n" + sMessage);
        var sHtml = VaibifyUtilities.fnEscapeHtml(sBody);
        var sRawClean = _fsSanitizeRawError(sRaw);
        if (sRawClean) {
            sHtml += "\n\n<details><summary>" +
                "Show raw error details</summary>" +
                VaibifyUtilities.fnEscapeHtml(sRawClean) +
                "</details>";
        }
        elContent.innerHTML = sHtml;
        elModal.style.display = "flex";
    }

    var _DICT_REMOTE_KEY_TO_SERVICE = {
        sGithub: "Github",
        sOverleaf: "Overleaf",
        sZenodo: "Zenodo",
        sArxiv: "Arxiv",
    };

    var _DICT_REMOTE_KEY_TO_LABEL = {
        sGithub: "GitHub",
        sOverleaf: "Overleaf",
        sZenodo: "Zenodo",
        sArxiv: "arXiv",
    };

    async function fnSyncFileToRemote(
        sRemoteKey, sResolved, sWorkdir,
    ) {
        var sContainerId = VaibifyApp.fsGetContainerId();
        if (!sContainerId || !sResolved) return;
        if (sRemoteKey === "sOverleaf") {
            fnOpenPushModal("overleaf");
            return;
        }
        if (sRemoteKey === "sZenodo") {
            // A Zenodo "sync" publishes a new deposit VERSION, and a
            // version REPLACES the file set: vaibify clears the
            // inherited files and uploads exactly the selection. A
            // direct per-file push therefore published a version
            // containing only the clicked file and silently shrank
            // the public record (live, 2026-08-27). The modal serves
            // the full publication union preselected, so leaving a
            // file out of the archive is an act the researcher
            // performs, never a side effect of one click.
            fnOpenPushModal("zenodo");
            return;
        }
        var sCurrentState = _fsCurrentBadgeState(
            sRemoteKey, sResolved, sWorkdir);
        if (sCurrentState === "synced") {
            _fnShowAlreadySyncedToast(sRemoteKey);
            return;
        }
        await _fnRunSyncOnce(
            sContainerId, sRemoteKey, sResolved, sCurrentState);
    }

    function _fsValidateLinkUrl(sUrl) {
        if (!sUrl) return "";
        try {
            var url = new URL(sUrl);
            if (url.protocol !== "https:" &&
                url.protocol !== "http:") {
                return "";
            }
            if (!url.host) return "";
            return url.toString();
        } catch (error) {
            return "";
        }
    }

    var _RE_DIGITS = /^\d+$/;
    var _RE_ALNUM = /^[A-Za-z0-9-]+$/;

    function _fsBuildZenodoDepositUrl(dictWorkflow) {
        var sExisting = _fsValidateLinkUrl(
            dictWorkflow.sZenodoLatestUrl || "");
        if (sExisting) return sExisting;
        var sId = dictWorkflow.sZenodoDepositionId || "";
        if (!_RE_DIGITS.test(String(sId))) return "";
        /* Where the RECORDED deposit lives, not where the next
           publish would go: the link addresses a deposit id that was
           minted on one instance, and after a promotion the two
           disagree. The comparison is against the SERVICE key
           ("zenodo"), never the UI instance name ("production") --
           sZenodoService never holds the latter, so the old test
           never fired and every link pointed at sandbox. */
        var dictRemotes = dictWorkflow.dictRemotes || {};
        var dictZenodo = dictRemotes.zenodo || {};
        var sRecorded = dictZenodo.sService ||
            dictWorkflow.sZenodoService || "sandbox";
        var sService = sRecorded === "zenodo"
            ? "zenodo.org"
            : "sandbox.zenodo.org";
        return _fsValidateLinkUrl(
            "https://" + sService + "/deposit/" + sId);
    }

    function _fsBuildOverleafProjectUrl(dictWorkflow) {
        var sId = dictWorkflow.sOverleafProjectId || "";
        if (!_RE_ALNUM.test(String(sId))) return "";
        return _fsValidateLinkUrl(
            "https://www.overleaf.com/project/" + sId);
    }

    function _fsBuildGithubRepoUrl() {
        if (typeof VaibifyGitBadges === "undefined") return "";
        var dictSummary = VaibifyGitBadges.fdictRepoSummary();
        if (!dictSummary) return "";
        return _fsValidateLinkUrl(dictSummary.sRemoteUrl || "");
    }

    function _fsBadgeStateOfElement(elBadge) {
        /* "badge-unknown" -> "unknown". Returns "" for an element
           with no state class, which lands the verify item at the
           end — the conservative placement. */
        if (!elBadge || !elBadge.classList) return "";
        var listClasses = Array.prototype.slice.call(elBadge.classList);
        for (var i = 0; i < listClasses.length; i++) {
            if (listClasses[i].indexOf("badge-") === 0) {
                return listClasses[i].substring("badge-".length);
            }
        }
        return "";
    }

    var _DICT_REMOTE_KEY_TO_PUSH_SERVICE = {
        sGithub: "github",
        sZenodo: "zenodo",
        sOverleaf: "overleaf",
        sArxiv: "arxiv",
    };

    function _flistBuildPicklistItems(
        sRemoteKey, sResolved, sWorkdir, dictWorkflow, sBadgeState,
    ) {
        if (sRemoteKey === "sGithub") {
            return _flistWithVerifyItem(
                _flistGithubPicklistItems(), sBadgeState);
        }
        if (sRemoteKey === "sZenodo") {
            return _flistWithVerifyItem(
                _flistZenodoPicklistItems(dictWorkflow), sBadgeState);
        }
        if (sRemoteKey === "sOverleaf") {
            return _flistWithVerifyItem(
                _flistOverleafPicklistItems(dictWorkflow), sBadgeState);
        }
        if (sRemoteKey === "sArxiv") {
            // arXiv already leads with its own "Verify now" — it is
            // pull-only, so verifying IS its primary action.
            return _flistArxivPicklistItems(dictWorkflow);
        }
        return [];
    }

    var _T_UNPROVEN_BADGE_STATES = ["unknown", "drifted"];

    function _flistWithVerifyItem(listItems, sBadgeState) {
        /* Every badge whose meaning is "was this compared against the
           published copy" needs the comparison reachable from itself.
           arXiv's picklist has led with "Verify now" all along; the
           other three offered Sync / Archive / Push and a couple of
           links, none of which re-runs the comparison the badge
           reports — so an unproven badge opened a menu that could not
           resolve it.

           Position tracks the state rather than being fixed. On an
           unknown or drifted badge the verify is the whole question
           and leads; on a badge already showing a verified match it
           is the least useful item on the menu and sits at the end.
           It is never omitted: re-verifying is how a researcher
           confirms a badge is current rather than merely cached. */
        var dictVerify = {
            sLabel: "Verify now", sAction: "verifyNow",
        };
        if (_T_UNPROVEN_BADGE_STATES.indexOf(sBadgeState) === -1) {
            return listItems.concat([dictVerify]);
        }
        dictVerify.bPrimary = true;
        return [dictVerify].concat(listItems.map(
            function (dictItem) {
                /* Only one item may lead. The former primary keeps
                   its place and its action, and loses only the
                   emphasis. */
                if (!dictItem.bPrimary) return dictItem;
                var dictCopy = {};
                Object.keys(dictItem).forEach(function (sKey) {
                    dictCopy[sKey] = dictItem[sKey];
                });
                dictCopy.bPrimary = false;
                return dictCopy;
            },
        ));
    }


    function _fsBuildArxivAbsUrl(dictWorkflow) {
        var dictRemotes = (dictWorkflow || {}).dictRemotes || {};
        var sArxivId = (dictRemotes.arxiv || {}).sArxivId || "";
        if (!sArxivId) return "";
        return _fsValidateLinkUrl(
            "https://arxiv.org/abs/" + sArxivId);
    }


    function _flistArxivPicklistItems(dictWorkflow) {
        var dictRemotes = (dictWorkflow || {}).dictRemotes || {};
        var sArxivId = (dictRemotes.arxiv || {}).sArxivId || "";
        if (!sArxivId) {
            return [{
                sLabel: "Configure arXiv…",
                sAction: "editSettings",
                bPrimary: true,
            }];
        }
        var listItems = [{
            sLabel: "Verify now",
            sAction: "primary",
            bPrimary: true,
        }];
        var sUrl = _fsBuildArxivAbsUrl(dictWorkflow);
        if (sUrl) {
            listItems.push({
                sLabel: "View on arXiv",
                sAction: "openLink",
                sUrl: sUrl,
            });
        }
        listItems.push({
            sLabel: "Edit arXiv ID…",
            sAction: "editSettings",
        });
        listItems.push({
            sLabel: "Stop tracking arXiv",
            sAction: "removeArxiv",
        });
        return listItems;
    }

    function _flistGithubPicklistItems() {
        var listItems = [{
            sLabel: "Sync now",
            sAction: "primary",
            bPrimary: true,
        }];
        var sUrl = _fsBuildGithubRepoUrl();
        if (sUrl) {
            listItems.push({
                sLabel: "View on GitHub",
                sAction: "openLink",
                sUrl: sUrl,
            });
        }
        listItems.push({
            sLabel: "Refresh from GitHub",
            sAction: "refreshRemotes",
        });
        listItems.push({
            sLabel: "Edit GitHub remote settings…",
            sAction: "editSettings",
        });
        return listItems;
    }

    function _flistZenodoPicklistItems(dictWorkflow) {
        var listItems = [{
            sLabel: "Archive now",
            sAction: "primary",
            bPrimary: true,
        }];
        var sUrl = _fsBuildZenodoDepositUrl(dictWorkflow || {});
        if (sUrl) {
            listItems.push({
                sLabel: "View deposit on Zenodo",
                sAction: "openLink",
                sUrl: sUrl,
            });
        }
        listItems.push({
            sLabel: "Edit Zenodo settings…",
            sAction: "editSettings",
        });
        return listItems;
    }

    function _flistOverleafPicklistItems(dictWorkflow) {
        var listItems = [{
            sLabel: "Push to Overleaf",
            sAction: "primary",
            bPrimary: true,
        }];
        var sUrl = _fsBuildOverleafProjectUrl(dictWorkflow || {});
        if (sUrl) {
            listItems.push({
                sLabel: "View Overleaf project",
                sAction: "openLink",
                sUrl: sUrl,
            });
        }
        listItems.push({
            sLabel: "Edit Overleaf settings…",
            sAction: "editSettings",
        });
        return listItems;
    }

    function _fnPositionPicklist(elMenu, elAnchor) {
        var rect = elAnchor.getBoundingClientRect();
        elMenu.style.left = Math.round(rect.left) + "px";
        elMenu.style.top = Math.round(rect.bottom + 4) + "px";
        elMenu.hidden = false;
        var menuRect = elMenu.getBoundingClientRect();
        var iWinHeight = window.innerHeight || 800;
        var iWinWidth = window.innerWidth || 1200;
        if (menuRect.bottom > iWinHeight) {
            elMenu.style.top = Math.round(
                rect.top - menuRect.height - 4) + "px";
        }
        if (menuRect.right > iWinWidth) {
            elMenu.style.left = Math.round(
                iWinWidth - menuRect.width - 8) + "px";
        }
    }

    function _fnDismissPicklist(elMenu) {
        if (!elMenu) return;
        elMenu.hidden = true;
        var elList = elMenu.querySelector(".picklist-items");
        if (elList) elList.innerHTML = "";
    }

    function fnDismissAllPicklists() {
        _fnDismissPicklist(
            document.getElementById("remotePicklistMenu"));
        _fnDismissPicklist(
            document.getElementById("rowOverflowMenu"));
        _fnDetachAutoDismissListeners();
        _dictActionMenuAnchor = null;
    }

    /* What an open action menu hangs from, or null when none is open:
       sSelector finds the control again after a render replaces it,
       and fbStillValid says whether the thing the menu acts on is
       still the one it was opened for. */
    var _dictActionMenuAnchor = null;

    function fnDismissPicklistsBeforeRender() {
        /* A re-render replaces the rows every menu hangs from, so the
           row and remote menus close: their anchors are gone. An
           action menu that named its anchor is left open and moved to
           the anchor's replacement once the render is done
           (fnReanchorActionMenuAfterRender). It used to close with the
           rest, so a poll landing while the researcher read a menu
           took the menu away from under the pointer. */
        if (_dictActionMenuAnchor) return;
        fnDismissAllPicklists();
    }

    function fnReanchorActionMenuAfterRender() {
        /* The menu closes when what it acts on was replaced: a choice
           would then land on something the researcher did not open it
           for. Otherwise it stays. Its control may not be back yet (a
           row filled when a fetch answers), so a missing control
           leaves the menu where it is rather than closing it; and the
           render's own scrolling is not the researcher moving away, so
           the scroll listener is armed afresh, a frame late. */
        var dictAnchor = _dictActionMenuAnchor;
        if (!dictAnchor) return;
        var elMenu = document.getElementById("rowOverflowMenu");
        if (!elMenu || elMenu.hidden || !dictAnchor.fbStillValid()) {
            fnDismissAllPicklists();
            return;
        }
        _fnDetachAutoDismissListeners();
        _fnAttachAutoDismissListeners();
        var elAnchor = document.querySelector(dictAnchor.sSelector);
        if (elAnchor) _fnPositionPicklist(elMenu, elAnchor);
    }

    function _flistEnabledMenuItems(elMenu) {
        return Array.prototype.slice.call(
            elMenu.querySelectorAll(".picklist-item:not([disabled])"));
    }

    function _fnHandleActionMenuKey(event) {
        /* Arrow keys move between the choices, and Escape closes the
           menu and returns to the control that opened it. */
        var elMenu = document.getElementById("rowOverflowMenu");
        if (!elMenu || elMenu.hidden) return;
        var listItems = _flistEnabledMenuItems(elMenu);
        var iFocused = listItems.indexOf(document.activeElement);
        if (event.key === "Escape") {
            var elAnchor = _dictActionMenuAnchor
                ? document.querySelector(_dictActionMenuAnchor.sSelector)
                : null;
            fnDismissAllPicklists();
            if (elAnchor) elAnchor.focus();
        } else if (event.key === "ArrowDown" && listItems.length) {
            listItems[(iFocused + 1) % listItems.length].focus();
        } else if (event.key === "ArrowUp" && listItems.length) {
            listItems[(iFocused + listItems.length - 1) %
                listItems.length].focus();
        } else {
            return;
        }
        event.preventDefault();
    }

    var _fnAutoDismissHandler = null;

    function _fnAttachAutoDismissListeners() {
        if (_fnAutoDismissHandler) return;
        _fnAutoDismissHandler = function () { fnDismissAllPicklists(); };
        /* Armed one frame LATE on purpose. The scroll listener is
           capture-phase, so it hears scrolls from every container --
           and the click that opens the menu can land with a scroll
           event still in flight from bringing the control into view.
           Attached synchronously, that leftover scroll dismissed the
           menu in the same tick it opened: the researcher saw the
           badge flash a menu closed, measured on the Project block's
           badges, which sit at the bottom of a long page. Detach can
           run before the frame fires; the null check honours it. */
        var fnArmed = _fnAutoDismissHandler;
        window.requestAnimationFrame(function () {
            if (_fnAutoDismissHandler !== fnArmed) return;
            window.addEventListener(
                "scroll", _fnAutoDismissHandler, true);
            window.addEventListener("resize", _fnAutoDismissHandler);
        });
    }

    function _fnDetachAutoDismissListeners() {
        if (!_fnAutoDismissHandler) return;
        window.removeEventListener(
            "scroll", _fnAutoDismissHandler, true);
        window.removeEventListener("resize", _fnAutoDismissHandler);
        _fnAutoDismissHandler = null;
    }

    function _fnBuildPicklistAnchor(dictItem) {
        var elBtn;
        if (dictItem.sAction === "openLink" && dictItem.sUrl) {
            elBtn = document.createElement("a");
            elBtn.href = dictItem.sUrl;
            elBtn.target = "_blank";
            elBtn.rel = "noopener noreferrer";
        } else {
            elBtn = document.createElement("button");
            elBtn.type = "button";
        }
        return elBtn;
    }

    function _fnRenderPicklistItem(dictItem, fnOnSelect) {
        var elLi = document.createElement("li");
        var elBtn = _fnBuildPicklistAnchor(dictItem);
        elBtn.className = "picklist-item" +
            (dictItem.bPrimary ? " primary" : "");
        elBtn.setAttribute("role", "menuitem");
        elBtn.textContent = dictItem.sLabel;
        if (dictItem.bCurrent) {
            /* The state the control already holds: marked, and not a
               choice. Choosing it would send a save that changes
               nothing. */
            elBtn.classList.add("current", "disabled");
            elBtn.setAttribute("aria-current", "true");
            elBtn.setAttribute("aria-disabled", "true");
            elBtn.disabled = true;
            elBtn.textContent = "\u2713 " + dictItem.sLabel;
        }
        elBtn.addEventListener("click", function (event) {
            event.stopPropagation();
            if (dictItem.bCurrent) return;
            fnOnSelect(dictItem);
        });
        elLi.appendChild(elBtn);
        return elLi;
    }

    function _fnOpenRemotePicklist(
        elBadge, sRemoteKey, sResolved, sWorkdir,
    ) {
        var elMenu = document.getElementById("remotePicklistMenu");
        if (!elMenu) return;
        fnDismissAllPicklists();
        var dictWorkflow = VaibifyApp.fdictGetWorkflow() || {};
        /* Read the state off the badge that was clicked rather than
           re-deriving it: the class is what the researcher is looking
           at, so the menu can never disagree with the icon it opened
           from. */
        var sBadgeState = _fsBadgeStateOfElement(elBadge);
        var listItems = _flistBuildPicklistItems(
            sRemoteKey, sResolved, sWorkdir, dictWorkflow, sBadgeState);
        var elList = elMenu.querySelector(".picklist-items");
        elList.innerHTML = "";
        listItems.forEach(function (dictItem) {
            elList.appendChild(_fnRenderPicklistItem(
                dictItem,
                function (dictSelected) {
                    _fnHandleRemotePicklistSelect(
                        dictSelected, sRemoteKey,
                        sResolved, sWorkdir);
                },
            ));
        });
        _fnPositionPicklist(elMenu, elBadge);
        _fnAttachAutoDismissListeners();
    }

    function _fnHandleRemotePicklistSelect(
        dictItem, sRemoteKey, sResolved, sWorkdir,
    ) {
        fnDismissAllPicklists();
        if (sRemoteKey === "sArxiv") {
            _fnHandleArxivPicklistSelect(dictItem);
            return;
        }
        if (dictItem.sAction === "verifyNow") {
            /* The same route the Project block's Verify-now button
               posts to, deliberately — one comparison, one cache, one
               answer, whichever control the researcher reached for.
               No element is passed, so nothing is disabled; the menu
               has already dismissed itself. */
            fnVerifyRemoteFromDashboard(
                _DICT_REMOTE_KEY_TO_PUSH_SERVICE[sRemoteKey] || "",
                null,
            );
            return;
        }
        if (dictItem.sAction === "primary") {
            fnSyncFileToRemote(sRemoteKey, sResolved, sWorkdir);
            return;
        }
        if (dictItem.sAction === "refreshRemotes") {
            _fnRefreshRemotesFromGithub("");
            return;
        }
        if (dictItem.sAction === "editSettings") {
            fnShowConnectionSetup(
                _DICT_REMOTE_KEY_TO_PUSH_SERVICE[sRemoteKey]);
        }
    }


    function _fnHandleArxivPicklistSelect(dictItem) {
        if (dictItem.sAction === "primary") {
            _fnTriggerArxivVerifyFromPicklist();
            return;
        }
        if (dictItem.sAction === "editSettings") {
            VaibifyArxivConfig.fnOpen();
            return;
        }
        if (dictItem.sAction === "removeArxiv") {
            VaibifyArxivConfig.fnRemove();
        }
    }


    async function _fnTriggerArxivVerifyFromPicklist() {
        var sContainerId = VaibifyApp.fsGetContainerId();
        if (!sContainerId) return;
        try {
            await _fdictPostVerify(sContainerId, "arxiv");
            await VaibifyGitBadges.fnRefresh(sContainerId);
            VaibifyApp.fnShowToast(
                "arXiv verify complete", "success");
        } catch (error) {
            _fnReportVerifyError(error);
        }
    }

    function fnOpenRemotePicklistForBadge(
        elBadge, sRemoteKey, sResolved, sWorkdir,
    ) {
        _fnOpenRemotePicklist(
            elBadge, sRemoteKey, sResolved, sWorkdir);
    }

    function _fdictBuildRowContext(elDetailItem) {
        var elText = elDetailItem.querySelector(".detail-text");
        return {
            elItem: elDetailItem,
            iStep: parseInt(elDetailItem.dataset.step, 10),
            sArray: elDetailItem.dataset.array || "",
            iIdx: parseInt(elDetailItem.dataset.idx, 10),
            sResolved: elDetailItem.dataset.resolved || "",
            sWorkdir: elDetailItem.dataset.workdir || "",
            bCommand: elDetailItem.classList.contains("command"),
            bTrackedFile:
                elDetailItem.classList.contains("tracked-file"),
            bInvalid: !!(elText &&
                elText.classList.contains("file-invalid")),
        };
    }

    function _fbRowIsEditable(dictRow) {
        // Tracked-file rows are derived views (Scripts, Test
        // Standards) and not editable in place — except Input Data,
        // a user-declared list that shares the row chrome.
        var bDerivedTracked = dictRow.bTrackedFile &&
            dictRow.sArray !== "saInputDataFiles";
        return !bDerivedTracked && !isNaN(dictRow.iStep) &&
            !isNaN(dictRow.iIdx) && dictRow.sArray !== "";
    }

    function _flistRowOverflowItems(dictRow) {
        if (dictRow.bCommand) {
            return _flistCommandOverflowItems(dictRow);
        }
        var listItems = [];
        if (!dictRow.bInvalid) {
            listItems.push({sLabel: "View", sAction: "viewFile"});
            listItems.push({
                sLabel: "Download to this computer",
                sAction: "downloadToThisComputer",
            });
            /* Offered only where the execution host and the execution
               environment are different filesystems. In host mode they
               are one, and this action was a self-copy presented as a
               transfer. */
            if (VaibifyFilePull.fbCopyToHostIsMeaningful()) {
                listItems.push({
                    sLabel: "Copy to execution-host path",
                    sAction: "pullToHost",
                });
            }
        }
        if (_fbRowIsEditable(dictRow)) {
            listItems.push({sLabel: "Edit", sAction: "editItem"});
        }
        listItems.push({sLabel: "Copy path", sAction: "copyPath"});
        if (_fbRowIsEditable(dictRow)) {
            listItems.push({sLabel: "Delete", sAction: "deleteItem"});
        }
        return listItems;
    }

    function _flistCommandOverflowItems(dictRow) {
        var dictFiles = VaibifyUtilities.fdictExtractCommandFiles(
            dictRow.sResolved);
        var listInputs = _flistFilterDeclaredOutputs(
            dictFiles.listInputFiles, dictRow);
        var listItems = [];
        if (dictFiles.sScript) {
            listItems.push({
                sLabel: listInputs.length > 0 ?
                    "View Script" : "View",
                sAction: "viewScript",
                sPath: dictFiles.sScript,
            });
        }
        if (listInputs.length > 0) {
            listItems.push({
                sLabel: listInputs.length > 1 ?
                    "View Input…" : "View Input",
                sAction: "viewInput",
                listInputs: listInputs,
            });
        }
        listItems.push({sLabel: "Edit", sAction: "editItem"});
        listItems.push({sLabel: "Copy command", sAction: "copyPath"});
        listItems.push({sLabel: "Delete", sAction: "deleteItem"});
        return listItems;
    }

    function _fsJoinCommandPath(sWorkdir, sPath) {
        if (!sWorkdir || sPath.startsWith("/")) return sPath;
        return (sWorkdir.endsWith("/") ?
            sWorkdir : sWorkdir + "/") + sPath;
    }

    function _flistFilterDeclaredOutputs(listCandidates, dictRow) {
        // A command argument matching one of the step's declared
        // data/plot files is an output, not an input; those files
        // already have their own rows with a View action.
        var elDetail = dictRow.elItem.closest(".step-detail");
        var setDeclaredOutputs = new Set();
        if (elDetail) {
            elDetail.querySelectorAll(".detail-item.output").forEach(
                function (elOutput) {
                    setDeclaredOutputs.add(
                        elOutput.dataset.resolved || "");
                });
        }
        return listCandidates.filter(function (sPath) {
            return !setDeclaredOutputs.has(
                _fsJoinCommandPath(dictRow.sWorkdir, sPath));
        });
    }

    function fnOpenRowOverflowMenu(elAnchor, elDetailItem) {
        var elMenu = document.getElementById("rowOverflowMenu");
        if (!elMenu) return;
        fnDismissAllPicklists();
        var dictRow = _fdictBuildRowContext(elDetailItem);
        var elList = elMenu.querySelector(".picklist-items");
        elList.innerHTML = "";
        _flistRowOverflowItems(dictRow).forEach(function (dictItem) {
            elList.appendChild(_fnRenderPicklistItem(
                dictItem,
                function (dictSelected) {
                    _fnHandleRowOverflowSelect(dictSelected, dictRow);
                },
            ));
        });
        _fnPositionPicklist(elMenu, elAnchor);
        _fnAttachAutoDismissListeners();
    }

    var S_MENU_TARGET_CHANGED = "The project changed while this menu " +
        "was open, so nothing was sent. Open the menu again.";

    function fnOpenActionMenu(
        elAnchor, listItems, fnOnSelect, dictAnchor
    ) {
        /* A small menu of actions under a control that is not a file
           row: the same menu element, items and dismissal the row
           menu uses, so there is one menu on screen and one way it
           closes. Each item is {sLabel, sAction}; the choice is handed
           to fnOnSelect after the menu has closed. dictAnchor
           ({sSelector, fbStillValid}) keeps the menu open through a
           re-render: see fnReanchorActionMenuAfterRender. The first
           choice takes the focus, so the menu works from the
           keyboard. A choice is checked against fbStillValid as it is
           made: renders are held while a pointer is down, so a reload
           landing during the press replaced the step and left the
           menu open over it, and the choice went to whatever step
           then sat at that position. */
        var elMenu = document.getElementById("rowOverflowMenu");
        if (!elMenu) return;
        fnDismissAllPicklists();
        _dictActionMenuAnchor = dictAnchor || null;
        if (!elMenu.dataset.actionKeysBound) {
            elMenu.addEventListener("keydown", _fnHandleActionMenuKey);
            elMenu.dataset.actionKeysBound = "1";
        }
        var elList = elMenu.querySelector(".picklist-items");
        elList.innerHTML = "";
        listItems.forEach(function (dictItem) {
            elList.appendChild(_fnRenderPicklistItem(
                dictItem,
                function (dictSelected) {
                    var bStillValid = !dictAnchor ||
                        dictAnchor.fbStillValid();
                    fnDismissAllPicklists();
                    if (!bStillValid) {
                        VaibifyApp.fnShowToast(
                            S_MENU_TARGET_CHANGED, "warning");
                        return;
                    }
                    fnOnSelect(dictSelected);
                },
            ));
        });
        _fnPositionPicklist(elMenu, elAnchor);
        _fnAttachAutoDismissListeners();
        var listEnabled = _flistEnabledMenuItems(elMenu);
        if (listEnabled.length) listEnabled[0].focus();
    }

    function _fnHandleRowOverflowSelect(dictItem, dictRow) {
        fnDismissAllPicklists();
        if (dictItem.sAction === "viewFile") {
            _fnViewRowFile(dictRow);
        } else if (dictItem.sAction === "viewScript") {
            _fnViewCommandFile(dictItem.sPath, dictRow.sWorkdir);
        } else if (dictItem.sAction === "viewInput") {
            _fnViewCommandInputs(
                dictItem.listInputs, dictRow.sWorkdir);
        } else if (dictItem.sAction === "downloadToThisComputer") {
            VaibifyFilePull.fnDownloadToThisComputer(dictRow.sResolved);
        } else if (dictItem.sAction === "pullToHost") {
            VaibifyFilePull.fnPromptPullToHost(dictRow.sResolved);
        } else if (dictItem.sAction === "copyPath") {
            VaibifyFileOps.fnCopyToClipboard(dictRow.sResolved);
        } else if (dictItem.sAction === "editItem") {
            VaibifyFileOps.fnInlineEditItem(
                dictRow.elItem, dictRow.iStep,
                dictRow.sArray, dictRow.iIdx);
        } else if (dictItem.sAction === "deleteItem") {
            VaibifyApp.fnDeleteDetailItem(
                dictRow.iStep, dictRow.sArray, dictRow.iIdx);
        }
    }

    function fnViewDetailRow(elDetailItem) {
        var dictRow = _fdictBuildRowContext(elDetailItem);
        if (!dictRow.sResolved) return;
        _fnViewRowFile(dictRow);
    }

    function _fnViewRowFile(dictRow) {
        var elText = dictRow.elItem.querySelector(".detail-text");
        if ((elText && elText.classList.contains("file-binary")) ||
            VaibifyUtilities.fbIsBinaryFile(dictRow.sResolved)) {
            VaibifyApp.fnShowBinaryNotViewable();
            return;
        }
        if (elText && VaibifyApp.fbIsFileMissing(elText)) {
            VaibifyApp.fnShowOutputNotAvailable();
            return;
        }
        VaibifyFigureViewer.fnDisplayInNextViewer(
            dictRow.sResolved, dictRow.sWorkdir);
    }

    function _fnViewCommandFile(sPath, sWorkdir) {
        if (VaibifyUtilities.fbIsBinaryFile(sPath)) {
            VaibifyApp.fnShowBinaryNotViewable();
            return;
        }
        VaibifyFigureViewer.fnDisplayInNextViewer(sPath, sWorkdir);
    }

    function _fnViewCommandInputs(listInputs, sWorkdir) {
        if (listInputs.length === 1) {
            _fnViewCommandFile(listInputs[0], sWorkdir);
            return;
        }
        var listChoices = listInputs.map(function (sPath) {
            return {
                sLabel: sPath,
                fnCallback: function () {
                    _fnViewCommandFile(sPath, sWorkdir);
                },
            };
        });
        VaibifyModals.fnShowFileChoiceModal(
            "View Input", "Which input file do you want to view?",
            listChoices);
    }

    async function _fnRunSyncOnce(
        sContainerId, sRemoteKey, sResolved, sCurrentState,
    ) {
        var sKey = sRemoteKey + "|" + sResolved;
        if (_setActiveFileSyncs.has(sKey)) {
            VaibifyApp.fnShowToast(
                "Sync already in progress for " +
                _DICT_REMOTE_KEY_TO_LABEL[sRemoteKey] + ".",
                "info");
            return;
        }
        _setActiveFileSyncs.add(sKey);
        var dictOutcome = await _fnEnsureTrackedThenPush(
            sContainerId, sRemoteKey, sResolved, sCurrentState);
        _setActiveFileSyncs.delete(sKey);
        _fnSurfaceSyncOutcome(dictOutcome);
        await VaibifyGitBadges.fnRefresh(sContainerId);
        VaibifyApp.fnRenderStepList();
        await _fnVerifyAfterSuccessfulPush(sRemoteKey, dictOutcome);
    }

    async function _fnVerifyAfterSuccessfulPush(sRemoteKey, dictOutcome) {
        /* A push changes the remote; it does not change what vaibify
           KNOWS about the remote. Since the badge means "verified
           identical to the published copy", a push alone can never
           turn one blue — so pushing a file and watching nothing
           happen was the honest behaviour and a dead end: the
           researcher had done the right thing and had no way to see
           it. The verify is the only thing that can close that loop,
           so the push runs it.

           Deliberately not on the scheduled sweep's terms. A daily
           cadence is right for unattended re-checking; this is a
           researcher acting on one file and waiting for the answer,
           which is the same bargain the Verify-now button strikes. */
        if (!(dictOutcome || {}).bPushed) return;
        var sService = _DICT_REMOTE_KEY_TO_PUSH_SERVICE[sRemoteKey];
        if (!sService || sService === "overleaf") return;
        await fnVerifyRemoteFromDashboard(sService, null);
    }

    function _fnSurfaceSyncOutcome(dictOutcome) {
        if (!dictOutcome) return;
        if (dictOutcome.sError) {
            VaibifyApp.fnShowToast(
                _fsSanitizeError(dictOutcome.sError), "error");
            return;
        }
        if (dictOutcome.dictFailureResult) {
            fnShowSyncError(
                dictOutcome.dictFailureResult,
                dictOutcome.sServiceLabel,
            );
        }
    }

    function _fsCurrentBadgeState(sRemoteKey, sResolved, sWorkdir) {
        var dictTriple = VaibifyGitBadges.fdictGetBadgesForFile(
            sResolved, sWorkdir);
        return dictTriple[sRemoteKey] || "none";
    }

    function _fnShowOverleafPerFileNotice() {
        VaibifyApp.fnShowToast(
            "Overleaf sync is project-level. " +
            "Use Sync › Push to Overleaf.",
            "info",
        );
    }

    function _fnShowAlreadySyncedToast(sRemoteKey) {
        VaibifyApp.fnShowToast(
            "Already synced with " +
            _DICT_REMOTE_KEY_TO_LABEL[sRemoteKey] + ".",
            "info",
        );
    }

    async function _fnEnsureTrackedThenPush(
        sContainerId, sRemoteKey, sResolved, sCurrentState,
    ) {
        try {
            if (sCurrentState === "none") {
                await _fnPostTrack(
                    sContainerId, sResolved, sRemoteKey, true);
            }
            return await _fnPushFileToRemote(
                sContainerId, sRemoteKey, sResolved);
        } catch (error) {
            return {sError: error.message || String(error)};
        }
    }

    function _fnPostTrack(
        sContainerId, sResolved, sRemoteKey, bTrack,
    ) {
        return VaibifyApi.fdictPost(
            "/api/sync/" + sContainerId + "/track",
            {
                sPath: sResolved,
                sService: _DICT_REMOTE_KEY_TO_SERVICE[sRemoteKey],
                bTrack: bTrack,
            }
        );
    }

    async function _fnPushFileToRemote(
        sContainerId, sRemoteKey, sResolved,
    ) {
        var sLabel = _DICT_REMOTE_KEY_TO_LABEL[sRemoteKey];
        VaibifyApp.fnShowToast(
            "Syncing to " + sLabel + "…", "info");
        if (sRemoteKey === "sGithub") {
            var dictGh = await VaibifyApi.fdictPost(
                "/api/github/" + sContainerId + "/add-file",
                {sFilePath: sResolved}
            );
            return _fdictBuildPushOutcome(dictGh, "GitHub");
        }
        // No Zenodo branch, deliberately: fnSyncFileToRemote diverts
        // that service to the archive modal before this runs, and a
        // reachable single-file archive here would re-create the
        // shrunken-version footgun the divert exists to close.
        return {};
    }

    function _fdictBuildPushOutcome(dictResult, sServiceLabel) {
        if (dictResult && dictResult.bSuccess) {
            // "Pushed", not "Synced". Since the badge started meaning
            // "verified identical to the published copy", `synced` is
            // a verdict only a verify can reach — and this call made
            // no comparison at all. The verify that follows is what
            // gets to use the stronger word.
            //
            // A file that was already committed and pushed produces
            // "Everything up-to-date" and no new commit. Saying
            // "Pushed" there would describe work that did not happen,
            // and this is exactly the case a researcher hits on a file
            // whose badge is orange for want of a VERIFY rather than
            // for want of a push.
            var bAlready = /everything up-to-date/i.test(
                (dictResult.sOutput || ""));
            VaibifyApp.fnShowToast(
                (bAlready ? "Already published to " : "Pushed to ") +
                sServiceLabel + ".", "success");
            return {bPushed: true};
        }
        return {
            dictFailureResult: dictResult || {},
            sServiceLabel: sServiceLabel,
        };
    }

    function _fnToggleEditZenodoMetadataButton(sService) {
        var elButton = document.getElementById(
            "btnPushEditZenodoMetadata");
        if (!elButton) return;
        elButton.style.display = sService === "zenodo" ? "" : "none";
    }

    async function fnOpenZenodoMetadataModal() {
        var sContainerId = VaibifyApp.fsGetContainerId();
        if (!sContainerId) return false;
        var dictMeta;
        try {
            dictMeta = await VaibifyApi.fdictGet(
                "/api/zenodo/" + sContainerId + "/metadata"
            );
        } catch (error) {
            VaibifyApp.fnShowToast(
                "Failed to load metadata: " +
                _fsSanitizeError(error.message), "error");
            return false;
        }
        return await _fbRunZenodoMetadataModal(
            sContainerId, dictMeta || {});
    }

    function _fbRunZenodoMetadataModal(sContainerId, dictMeta) {
        return new Promise(function (fnResolve) {
            _fnPopulateZenodoMetadataForm(dictMeta);
            var elModal = document.getElementById(
                "modalZenodoMetadata");
            elModal.style.display = "flex";
            _fnBindZenodoMetadataButtons(
                sContainerId, elModal, fnResolve);
        });
    }

    function _fnPopulateZenodoMetadataForm(dictMeta) {
        document.getElementById("zmTitle").value =
            dictMeta.sTitle || "";
        document.getElementById("zmDescription").value =
            dictMeta.sDescription || "";
        document.getElementById("zmKeywords").value =
            (dictMeta.listKeywords || []).join(", ");
        document.getElementById("zmRelatedUrl").value =
            dictMeta.sRelatedGithubUrl || "";
        _fnPopulateZmLicense(
            dictMeta.sLicense || "CC-BY-4.0");
        _fnRenderZmCreators(
            dictMeta.listCreators || [],
            dictMeta.sDefaultCreatorName || "");
        var elError = document.getElementById("zmError");
        elError.style.display = "none";
        elError.textContent = "";
    }

    var _LIST_ZM_LICENSE_CHOICES = [
        "CC-BY-4.0", "CC0-1.0", "MIT", "Apache-2.0",
        "GPL-3.0-or-later", "BSD-3-Clause",
    ];

    function _fnPopulateZmLicense(sLicense) {
        var elSelect = document.getElementById("zmLicense");
        var elCustom = document.getElementById("zmLicenseCustom");
        if (_LIST_ZM_LICENSE_CHOICES.indexOf(sLicense) >= 0) {
            elSelect.value = sLicense;
            elCustom.style.display = "none";
            elCustom.value = "";
        } else {
            elSelect.value = "__custom__";
            elCustom.style.display = "";
            elCustom.value = sLicense;
        }
        elSelect.onchange = function () {
            elCustom.style.display =
                elSelect.value === "__custom__" ? "" : "none";
        };
    }

    function _fnRenderZmCreators(listCreators, sDefaultName) {
        var elList = document.getElementById("zmCreators");
        elList.innerHTML = "";
        var listToRender = listCreators && listCreators.length
            ? listCreators
            : [{sName: sDefaultName, sAffiliation: "", sOrcid: ""}];
        listToRender.forEach(function (dictCreator) {
            elList.appendChild(_fnBuildZmCreatorRow(dictCreator));
        });
    }

    function _fnBuildZmCreatorRow(dictCreator) {
        var elRow = document.createElement("div");
        elRow.className = "zm-creator-row";
        elRow.innerHTML =
            '<input type="text" class="zm-creator-name" ' +
            'placeholder="Name (required)" value="' +
            VaibifyUtilities.fnEscapeHtml(
                dictCreator.sName || "") + '">' +
            '<input type="text" class="zm-creator-affiliation" ' +
            'placeholder="Affiliation" value="' +
            VaibifyUtilities.fnEscapeHtml(
                dictCreator.sAffiliation || "") + '">' +
            '<input type="text" class="zm-creator-orcid" ' +
            'placeholder="ORCID" value="' +
            VaibifyUtilities.fnEscapeHtml(
                dictCreator.sOrcid || "") + '">' +
            '<button type="button" class="zm-creator-remove" ' +
            'title="Remove creator">&times;</button>';
        elRow.querySelector(".zm-creator-remove")
            .addEventListener("click", function () {
                var elList = document.getElementById("zmCreators");
                if (elList.children.length > 1) elRow.remove();
            });
        return elRow;
    }

    function _fnBindZenodoMetadataButtons(
        sContainerId, elModal, fnResolve,
    ) {
        document.getElementById("btnZmAddCreator").onclick =
            function () {
                document.getElementById("zmCreators").appendChild(
                    _fnBuildZmCreatorRow({}));
            };
        document.getElementById("btnZmCancel").onclick =
            function () {
                elModal.style.display = "none";
                fnResolve(false);
            };
        document.getElementById("btnZmSave").onclick =
            async function () {
                var bSaved = await _fbSaveZenodoMetadata(
                    sContainerId, elModal);
                if (bSaved) fnResolve(true);
            };
    }

    async function _fbSaveZenodoMetadata(sContainerId, elModal) {
        var dictBody = _fdictCollectZmFormValues();
        var elError = document.getElementById("zmError");
        try {
            await VaibifyApi.fdictPost(
                "/api/zenodo/" + sContainerId + "/metadata",
                dictBody);
        } catch (error) {
            elError.textContent = _fsSanitizeError(error.message);
            elError.style.display = "";
            return false;
        }
        elModal.style.display = "none";
        VaibifyApp.fnShowToast(
            "Zenodo metadata saved.", "success");
        return true;
    }

    function _fdictCollectZmFormValues() {
        var sLicenseSelect = document.getElementById(
            "zmLicense").value;
        var sLicense = sLicenseSelect === "__custom__"
            ? document.getElementById("zmLicenseCustom").value.trim()
            : sLicenseSelect;
        var sKeywordsRaw = document.getElementById(
            "zmKeywords").value.trim();
        var listKeywords = sKeywordsRaw
            ? sKeywordsRaw.split(",")
                .map(function (s) { return s.trim(); })
                .filter(function (s) { return !!s; })
            : [];
        return {
            sTitle: document.getElementById("zmTitle").value.trim(),
            sDescription: document.getElementById(
                "zmDescription").value.trim(),
            listCreators: _flistCollectZmCreators(),
            sLicense: sLicense,
            listKeywords: listKeywords,
            sRelatedGithubUrl: document.getElementById(
                "zmRelatedUrl").value.trim(),
        };
    }

    function _flistCollectZmCreators() {
        var listRows = document.querySelectorAll(
            "#zmCreators .zm-creator-row");
        var listOut = [];
        for (var iRow = 0; iRow < listRows.length; iRow += 1) {
            var el = listRows[iRow];
            var sName = el.querySelector(
                ".zm-creator-name").value.trim();
            if (!sName) continue;
            listOut.push({
                sName: sName,
                sAffiliation: el.querySelector(
                    ".zm-creator-affiliation").value.trim(),
                sOrcid: el.querySelector(
                    ".zm-creator-orcid").value.trim(),
            });
        }
        return listOut;
    }

    async function _fbEnsureZenodoMetadataBeforePush(sContainerId) {
        try {
            var dictMeta = await VaibifyApi.fdictGet(
                "/api/zenodo/" + sContainerId + "/metadata");
        } catch (error) {
            return true;
        }
        if (_fbZenodoMetadataComplete(dictMeta)) return true;
        VaibifyApp.fnShowToast(
            "Zenodo needs a title and at least one creator. " +
            "Fill in the metadata form first.", "warning");
        var bSaved = await _fbRunZenodoMetadataModal(
            sContainerId, dictMeta || {});
        return bSaved;
    }

    function _fbZenodoMetadataComplete(dictMeta) {
        if (!dictMeta) return false;
        if (!(dictMeta.sTitle || "").trim()) return false;
        var listCreators = dictMeta.listCreators || [];
        for (var iC = 0; iC < listCreators.length; iC += 1) {
            if ((listCreators[iC].sName || "").trim()) return true;
        }
        return false;
    }

    function _fsHumanizeAge(sIsoTimestamp) {
        if (!sIsoTimestamp) return "never verified";
        var dWhen = Date.parse(sIsoTimestamp);
        if (isNaN(dWhen)) return "never verified";
        var iMs = Date.now() - dWhen;
        if (iMs < 0) iMs = 0;
        var iSec = Math.floor(iMs / 1000);
        if (iSec < 60) return "verified just now";
        if (iSec < 3600) {
            return "verified " + Math.floor(iSec / 60) + "m ago";
        }
        if (iSec < 86400) {
            return "verified " + Math.floor(iSec / 3600) + "h ago";
        }
        return "verified " + Math.floor(iSec / 86400) + "d ago";
    }

    function _fsClassifyVerifyState(dictStatus) {
        if (!dictStatus || !dictStatus.sLastVerified) return "unknown";
        var iTotal = dictStatus.iTotalFiles || 0;
        var listDiverged = dictStatus.listDiverged || [];
        if (listDiverged.length > 0) return "diverged";
        var iMatching = dictStatus.iMatching || 0;
        if (iTotal > 0 && iMatching === iTotal) {
            return _fbVerifyIsStale(dictStatus.sLastVerified)
                ? "stale" : "synced";
        }
        return "unknown";
    }

    function _fbVerifyIsStale(sIsoTimestamp) {
        var dWhen = Date.parse(sIsoTimestamp);
        if (isNaN(dWhen)) return true;
        return (Date.now() - dWhen) > _I_VERIFY_STALE_AGE_MS;
    }

    function _fsRenderStatusPill(sState) {
        if (sState === "synced") {
            return '<span class="sync-status-pill sync-status-green" ' +
                'title="all files match">\u25CF</span>';
        }
        if (sState === "diverged") {
            return '<span class="sync-status-pill sync-status-red" ' +
                'title="files have drifted">\u25CF</span>';
        }
        return '<span class="sync-status-pill sync-status-yellow" ' +
            'title="never verified or stale">\u25D0</span>';
    }

    function _fiCoerceCount(iValue) {
        var iNumber = parseInt(iValue, 10);
        return isNaN(iNumber) || iNumber < 0 ? 0 : iNumber;
    }

    function _fsRenderSummaryText(dictStatus) {
        if (!dictStatus || !dictStatus.sLastVerified) {
            return "Never verified \u2014 click Re-verify";
        }
        var iTotal = _fiCoerceCount(dictStatus.iTotalFiles);
        var iMatching = _fiCoerceCount(dictStatus.iMatching);
        var listDiverged = Array.isArray(dictStatus.listDiverged)
            ? dictStatus.listDiverged : [];
        if (listDiverged.length === 0 && iTotal > 0 &&
            iMatching === iTotal) {
            return iTotal + "/" + iTotal + " files match SHA-256";
        }
        if (listDiverged.length > 0) {
            return iMatching + "/" + iTotal + " files match \u00b7 " +
                listDiverged.length + " drifted (" +
                _fsFormatDivergedSample(listDiverged) + ")";
        }
        return iMatching + "/" + iTotal + " files match";
    }

    function _fsFormatDivergedSample(listDiverged) {
        if (!listDiverged || listDiverged.length === 0) return "";
        var sFirst = listDiverged[0];
        if (typeof sFirst === "object" && sFirst !== null) {
            sFirst = sFirst.sPath || sFirst.sName || "";
        }
        var sEscaped = VaibifyUtilities.fnEscapeHtml(sFirst || "");
        if (listDiverged.length === 1) return sEscaped;
        return sEscaped + " +" + (listDiverged.length - 1) + " more";
    }

    function _fsRenderRemoteBusyMarkup(sService) {
        if (!_setActiveVerifyServices.has(sService)) return "";
        return '<span class="spinner sync-verify-spinner"></span>';
    }

    function _fsRenderRemoteAgeMarkup(dictStatus) {
        var sAge = _fsHumanizeAge(dictStatus && dictStatus.sLastVerified);
        return '<span class="sync-remote-age">' +
            VaibifyUtilities.fnEscapeHtml(sAge) + '</span>';
    }

    function _fsRenderRemoteReverifyButton(sService) {
        var bDisabled = _setActiveVerifyServices.has(sService);
        return '<button type="button" class="btn btn-small ' +
            'sync-reverify-btn" data-service="' + sService + '"' +
            (bDisabled ? " disabled" : "") +
            '>Re-verify</button>';
    }

    function _fsRenderRemoteRowHtml(sService, dictStatus) {
        var sState = _fsClassifyVerifyState(dictStatus);
        var sLabel = _DICT_VERIFY_SERVICE_LABELS[sService] || sService;
        return '<div class="sync-remote-row" data-service="' +
            sService + '">' +
            '<span class="sync-remote-label">' + sLabel + '</span>' +
            _fsRenderStatusPill(sState) +
            '<span class="sync-remote-summary">' +
            _fsRenderSummaryText(dictStatus) + '</span>' +
            _fsRenderRemoteAgeMarkup(dictStatus) +
            _fsRenderRemoteBusyMarkup(sService) +
            _fsRenderRemoteReverifyButton(sService) +
            '</div>';
    }

    async function _fdictFetchVerifyStatus(sContainerId, sService) {
        try {
            var dictResult = await VaibifyApi.fdictGet(
                "/api/sync/" + encodeURIComponent(sContainerId) + "/" +
                encodeURIComponent(sService) + "/status"
            );
            return dictResult || {};
        } catch (error) {
            return {};
        }
    }

    async function _fnLoadAllVerifyStatus(sContainerId) {
        var sRequestedIdentity = _fsCacheIdentity(sContainerId);
        var listPromises = _LIST_VERIFY_SERVICES.map(
            function (sService) {
                return _fdictFetchVerifyStatus(
                    sContainerId, sService).then(
                    function (dictStatus) {
                        if (_fsCacheIdentity(sContainerId) !==
                            sRequestedIdentity) return;
                        _dictVerifyStatusCache[sService] =
                            dictStatus || {};
                    }
                );
            });
        await Promise.all(listPromises);
    }

    var _dictReverifySchedule = {};

    function _fsRenderReverifyScheduleHtml() {
        /* The background loop rewrites the same verify cache these
           rows read. Saying when it last completed a pass — and
           saying "never" when it never has — keeps a stale row from
           implying that something is keeping it current. */
        var sWhen = _dictReverifySchedule.bEverRan
            ? _fsHumanizeAge(_dictReverifySchedule.sLastReverifyIso)
                .replace("verified", "ran")
            : "never run";
        var fHours = _dictReverifySchedule.fHoursCadence;
        var sCadence = typeof fHours === "number" && fHours > 0
            ? " (every " + fHours + "h)" : "";
        return '<div class="sync-reverify-schedule">' +
            'Background re-verify: ' +
            VaibifyUtilities.fnEscapeHtml(sWhen + sCadence) +
            '</div>';
    }

    function _fnRedrawRemoteSyncPanel(sContainerId, elContainer) {
        if (!elContainer) return;
        var sHtml = '<div class="sync-remote-panel">' +
            _LIST_VERIFY_SERVICES.map(function (sService) {
                return _fsRenderRemoteRowHtml(
                    sService, _dictVerifyStatusCache[sService]);
            }).join("") +
            _fsRenderReverifyScheduleHtml() + '</div>';
        elContainer.innerHTML = sHtml;
        _fnBindReverifyButtons(sContainerId, elContainer);
    }

    async function _fnLoadReverifySchedule(sContainerId) {
        try {
            _dictReverifySchedule = await VaibifyApi.fdictGet(
                "/api/sync/" + encodeURIComponent(sContainerId) +
                "/reverify-schedule"
            ) || {};
        } catch (error) {
            _dictReverifySchedule = {};
        }
    }

    function _fnBindReverifyButtons(sContainerId, elContainer) {
        var listButtons = elContainer.querySelectorAll(
            ".sync-reverify-btn");
        listButtons.forEach(function (elBtn) {
            elBtn.addEventListener("click", function () {
                var sService = elBtn.dataset.service;
                if (!sService) return;
                _fnScheduleReverify(sContainerId, sService, elContainer);
            });
        });
    }

    function _fnScheduleReverify(sContainerId, sService, elContainer) {
        if (_dictTimerByService[sService]) {
            clearTimeout(_dictTimerByService[sService]);
        }
        _dictTimerByService[sService] = setTimeout(function () {
            _dictTimerByService[sService] = null;
            _fnTriggerReverify(sContainerId, sService, elContainer);
        }, _I_DIFF_DEBOUNCE_MS);
    }

    async function _fdictPostVerify(sContainerId, sService) {
        return await VaibifyApi.fdictPost(
            "/api/sync/" + encodeURIComponent(sContainerId) + "/" +
            encodeURIComponent(sService) + "/verify", {}
        );
    }

    function _fnReportVerifyError(error) {
        VaibifyApp.fnShowToast(
            _DICT_SYNC_ERROR_MESSAGES.verifyFailed + " (" +
            _fsSanitizeError(error.message) + ")",
            "error");
    }

    function _fsDescribeVerifyOutcome(sService, dictStatus) {
        /* Report the VERDICT, not the mechanism. "Status updates on
           the next refresh" describes vaibify's plumbing and leaves
           the researcher watching an icon; the numbers are what they
           asked the question to learn, and they are already in the
           response. */
        var dict = dictStatus || {};
        var iTotal = dict.iTotalFiles;
        var iMatching = dict.iMatching;
        if (typeof iTotal !== "number" || typeof iMatching !== "number") {
            return "Verification of " + sService + " complete.";
        }
        if (iMatching === iTotal) {
            return "Verified " + sService + ": all " + iTotal +
                " published file" + (iTotal === 1 ? "" : "s") +
                " match.";
        }
        return "Verified " + sService + ": " + iMatching + " of " +
            iTotal + " match — " + (iTotal - iMatching) +
            " differ from the published copy.";
    }

    async function fnPushEnvelopeFromDashboard(listPaths, elButton) {
        /* The GitHub-mirror row's "Push changed files" button
           (researcher-requested, 2026-09-02). Runs the same Level-2
           publication route the Repos panel and the in-container
           agent use — stage, commit, push, refresh the verify cache —
           over exactly the files the row's badges prove diverged or
           absent. A confirm stands between the click and the push
           because the push is externally visible, and the modal
           names every file so the researcher approves a list, not a
           count. */
        var sContainerId = VaibifyApp.fsGetContainerId();
        if (!sContainerId || !listPaths || !listPaths.length) return;
        VaibifyApp.fnShowConfirmModal(
            "Publish envelope files to GitHub",
            "Commit and push these " + listPaths.length + " file" +
            (listPaths.length === 1 ? "" : "s") +
            " to the GitHub mirror?\n\n" + listPaths.join("\n"),
            async function () {
                if (elButton) elButton.disabled = true;
                VaibifyApp.fnShowToast(
                    "Publishing " + listPaths.length +
                    " envelope file" +
                    (listPaths.length === 1 ? "" : "s") +
                    " to GitHub\u2026", "info");
                try {
                    var dictResult = await VaibifyApi.fdictPost(
                        "/api/github/" +
                        encodeURIComponent(sContainerId) + "/push",
                        {listFilePaths: listPaths,
                         sCommitMessage:
                             "Publish reproducibility envelope"});
                    fnInvalidateVerifyCache();
                    if (typeof VaibifyGitBadges !== "undefined") {
                        await VaibifyGitBadges.fnRefresh(sContainerId);
                    }
                    /* The route can succeed at pushing and FAIL
                       at the follow-up verify refresh, reporting
                       that as sPostPushVerifyWarning. The first
                       version of this toast ignored it and said only
                       "pushed" — so a researcher whose rows stayed
                       red had a success toast and no explanation
                       (researcher-reported, 2026-09-02). A warning
                       is surfaced as one, with the remedy. */
                    var sWarning = dictResult &&
                        (dictResult.sPostPushVerifyWarning ||
                         dictResult.sBookkeepingWarning) || "";
                    if (dictResult && dictResult.bSuccess === false) {
                        VaibifyApp.fnShowToast(
                            "Push failed: " +
                            (dictResult.sError || "see the hub log"),
                            "error");
                    } else if (sWarning) {
                        VaibifyApp.fnShowToast(
                            "Pushed, but: " + sWarning +
                            " Click Verify now to settle the row.",
                            "warning");
                    } else {
                        VaibifyApp.fnShowToast(
                            "Envelope pushed \u2014 the row settles " +
                            "when the refreshed verify lands.",
                            "success");
                    }
                } catch (error) {
                    VaibifyApp.fnShowToast(
                        "Push failed: " + VaibifyUtilities
                            .fsSanitizeErrorForUser(error.message),
                        "error");
                } finally {
                    if (elButton) elButton.disabled = false;
                }
            },
            {sConfirmLabel: "Commit and push"}
        );
    }

    async function fnVerifyRemoteFromDashboard(sService, elButton) {
        // The Project block's per-row "Verify now" button. Runs the
        // same verify the Repos panel uses; the requirement row picks
        // up the rewritten cache on the next poll, so no optimistic
        // state is painted here — only the button disables while the
        // network round trip is live.
        var sContainerId = VaibifyApp.fsGetContainerId();
        if (!sContainerId) return;
        /* A verify fetches and hashes every published file against the
           remote, which took ~10s on a real project and showed the
           researcher nothing at all — a disabled button is not visible
           when the click came from a picklist that has already
           dismissed itself, and there is no elButton on that path. Say
           it has started, and say what it is doing, so a slow answer
           is distinguishable from a dead one. */
        VaibifyApp.fnShowToast(
            "Verifying " + sService + " — comparing every published " +
            "file against the remote. This can take a few seconds.",
            "info");
        if (elButton) elButton.disabled = true;
        try {
            var dictStatus = await _fdictPostVerify(
                sContainerId, sService,
            );
            fnInvalidateVerifyCache();
            /* Repaint HERE rather than waiting for the epoch to come
               back round on a poll. The epoch path is the general
               signal — it has to be, since a verify can also come from
               the in-container agent or the scheduled sweep — but a
               researcher who just clicked the button should not watch
               a stale badge for a poll interval wondering whether
               anything happened. */
            if (typeof VaibifyGitBadges !== "undefined") {
                await VaibifyGitBadges.fnRefresh(sContainerId);
            }
            VaibifyApp.fnShowToast(
                _fsDescribeVerifyOutcome(sService, dictStatus),
                "success");
        } catch (error) {
            if (error && error.iStatus === 409) {
                // A 409 is a precondition refusal computed locally —
                // the remote was never contacted, so the generic
                // "remote could not be reached" boilerplate would
                // misdescribe it. The server's detail already says
                // exactly what to do; show it verbatim.
                VaibifyApp.fnShowToast(
                    _fsSanitizeError(error.message), "error");
            } else {
                _fnReportVerifyError(error);
            }
        } finally {
            if (elButton) elButton.disabled = false;
        }
    }

    async function fnRefreshConfiguredRemotes(sContainerId) {
        /* Called on entering a project and on WebSocket reconnect.
           Reopening a project after a day showed orange
           Published-copies badges purely because the cached verify
           had aged past its staleness window — a status that changes
           colour while nothing is wrong is the black box vaibify
           exists to prevent. So the dashboard asks again, and the
           badges pulse until each service answers.

           Deliberately fire-and-forget: the response says only which
           services it began asking about. The VERDICT arrives through
           the poll, like every other piece of container truth, and
           the check state it reports is what stops the pulse. No
           toast on failure — the badges are unchanged and already say
           "stale — re-verify", which is the accurate thing to show a
           researcher whose remote could not be reached. */
        if (!sContainerId) return;
        try {
            await VaibifyApi.fdictPost(
                "/api/workflow/" + encodeURIComponent(sContainerId) +
                    "/remotes/refresh", {});
        } catch (error) {
            console.warn(
                "[remotes] open-time refresh did not start:",
                error && error.message);
        }
    }

    async function _fnTriggerReverify(
        sContainerId, sService, elContainer,
    ) {
        if (_setActiveVerifyServices.has(sService)) return;
        _setActiveVerifyServices.add(sService);
        _fnRedrawRemoteSyncPanel(sContainerId, elContainer);
        var sRequestedIdentity = _fsCacheIdentity(sContainerId);
        try {
            var dictResult = await _fdictPostVerify(sContainerId, sService);
            /* A verify that finished after the dashboard switched
               projects describes the project it was asked about. */
            if (_fsCacheIdentity(sContainerId) === sRequestedIdentity) {
                _dictVerifyStatusCache[sService] = dictResult || {};
            }
        } catch (error) {
            _fnReportVerifyError(error);
        } finally {
            _setActiveVerifyServices.delete(sService);
            _fnRedrawRemoteSyncPanel(sContainerId, elContainer);
        }
    }

    async function fnRenderRemoteSyncPanel(sContainerId, elContainer) {
        if (!sContainerId || !elContainer) return;
        _fnInvalidateCacheIfWorkflowChanged(sContainerId);
        if (!_fbCacheHasAnyEntry()) {
            elContainer.innerHTML =
                '<div class="sync-remote-panel-loading">' +
                'Loading sync status\u2026</div>';
        }
        await _fnLoadAllVerifyStatus(sContainerId);
        await _fnLoadReverifySchedule(sContainerId);
        _fnRedrawRemoteSyncPanel(sContainerId, elContainer);
    }

    function _fdictTallyDriftedRemotes() {
        var dictTally = { iDrifted: 0, iDivergedRemotes: 0,
            iConfigured: 0, bAnyVerified: false };
        _LIST_VERIFY_SERVICES.forEach(function (sService) {
            var dictStatus = _dictVerifyStatusCache[sService];
            if (!dictStatus || !dictStatus.sLastVerified) return;
            dictTally.iConfigured += 1;
            dictTally.bAnyVerified = true;
            var listDiverged = dictStatus.listDiverged || [];
            if (listDiverged.length > 0) {
                dictTally.iDivergedRemotes += 1;
                dictTally.iDrifted += listDiverged.length;
            }
        });
        return dictTally;
    }

    function _fsFormatDriftedBanner(dictTally) {
        return "Remote consistency: \u26A0 " + dictTally.iDrifted +
            " " + (dictTally.iDrifted === 1 ? "file" : "files") +
            " drifted across " + dictTally.iDivergedRemotes +
            " of " + dictTally.iConfigured +
            " " + (dictTally.iConfigured === 1 ? "remote" : "remotes");
    }

    function _fsAggregateBannerText() {
        var dictTally = _fdictTallyDriftedRemotes();
        if (!dictTally.bAnyVerified) {
            return "Remote consistency: not yet verified";
        }
        if (dictTally.iDrifted === 0) {
            return "Remote consistency: \u2713 all " +
                dictTally.iConfigured +
                " configured " +
                (dictTally.iConfigured === 1 ? "remote" : "remotes") +
                " in sync";
        }
        return _fsFormatDriftedBanner(dictTally);
    }

    async function fnRenderRemoteConsistencyBanner(
        sContainerId, elContainer,
    ) {
        if (!sContainerId || !elContainer) return;
        _fnInvalidateCacheIfWorkflowChanged(sContainerId);
        if (!_fbCacheHasAnyEntry()) {
            await _fnLoadAllVerifyStatus(sContainerId);
        }
        var sText = _fsAggregateBannerText();
        elContainer.innerHTML =
            '<div class="sync-consistency-banner">' +
            VaibifyUtilities.fnEscapeHtml(sText) +
            '</div>';
    }

    function _fsCacheIdentity(sContainerId) {
        /* The container AND the project: a container hosts several,
           and each has its own remotes and verify records. */
        return sContainerId + "\n" + (VaibifyApp.fsGetWorkflowPath() || "");
    }

    function _fnInvalidateCacheIfWorkflowChanged(sContainerId) {
        var sIdentity = _fsCacheIdentity(sContainerId);
        if (sIdentity === _sCacheWorkflowId) return;
        _sCacheWorkflowId = sIdentity;
        fnInvalidateVerifyCache();
    }

    function fnInvalidateVerifyCache() {
        Object.keys(_dictVerifyStatusCache).forEach(function (sKey) {
            delete _dictVerifyStatusCache[sKey];
        });
        _setActiveVerifyServices.clear();
        Object.keys(_dictTimerByService).forEach(function (sKey) {
            if (_dictTimerByService[sKey]) {
                clearTimeout(_dictTimerByService[sKey]);
            }
            delete _dictTimerByService[sKey];
        });
    }

    function _fbCacheHasAnyEntry() {
        for (var iIdx = 0; iIdx < _LIST_VERIFY_SERVICES.length;
            iIdx += 1) {
            if (_dictVerifyStatusCache[_LIST_VERIFY_SERVICES[iIdx]]) {
                return true;
            }
        }
        return false;
    }

    function fnResetState() {
        _setActiveFileSyncs.clear();
        fnInvalidateVerifyCache();
    }


    var _RE_GIT_EMAIL_CLIENT =
        /^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$/;

    var _fnGitIdentityEscapeHandler = null;


    function _fnAttachGitIdentityEscapeHandler() {
        _fnGitIdentityEscapeHandler = function (event) {
            if (event.key === "Escape") {
                event.stopPropagation();
                fnCloseGitIdentityModal();
            }
        };
        document.addEventListener(
            "keydown", _fnGitIdentityEscapeHandler);
    }


    function _fnDetachGitIdentityEscapeHandler() {
        if (!_fnGitIdentityEscapeHandler) return;
        document.removeEventListener(
            "keydown", _fnGitIdentityEscapeHandler);
        _fnGitIdentityEscapeHandler = null;
    }


    function fnOpenGitIdentityModal() {
        var elModal = document.getElementById("modalGitIdentity");
        if (!elModal) return;
        document.getElementById("inputGitIdentityName").value = "";
        document.getElementById("inputGitIdentityEmail").value = "";
        _fnClearGitIdentityError();
        elModal.style.display = "flex";
        _fnAttachGitIdentityEscapeHandler();
        document.getElementById("inputGitIdentityName").focus();
    }


    function fnCloseGitIdentityModal() {
        var elModal = document.getElementById("modalGitIdentity");
        if (elModal) elModal.style.display = "none";
        _fnDetachGitIdentityEscapeHandler();
    }


    function _fnClearGitIdentityError() {
        var elError = document.getElementById("gitIdentityError");
        if (!elError) return;
        elError.textContent = "";
        elError.hidden = true;
    }


    function _fnShowGitIdentityError(sMessage) {
        var elError = document.getElementById("gitIdentityError");
        if (!elError) return;
        elError.textContent = sMessage;
        elError.hidden = false;
    }


    function _fbValidateGitIdentityClient(sName, sEmail) {
        if (!sName) {
            _fnShowGitIdentityError("Enter your name.");
            return false;
        }
        if (!sEmail) {
            _fnShowGitIdentityError("Enter your email.");
            return false;
        }
        if (!_RE_GIT_EMAIL_CLIENT.test(sEmail)) {
            _fnShowGitIdentityError(
                "Email does not look right (e.g. you@example.com).");
            return false;
        }
        return true;
    }


    async function fnSaveGitIdentity() {
        _fnClearGitIdentityError();
        var sName = document.getElementById(
            "inputGitIdentityName").value.trim();
        var sEmail = document.getElementById(
            "inputGitIdentityEmail").value.trim();
        if (!_fbValidateGitIdentityClient(sName, sEmail)) return;
        var sContainerId = VaibifyApp.fsGetContainerId();
        if (!sContainerId) return;
        try {
            await VaibifyApi.fdictPost(
                "/api/github/" + encodeURIComponent(sContainerId) +
                    "/identity",
                {sName: sName, sEmail: sEmail},
            );
            VaibifyApp.fnShowToast(
                "Git identity saved. Try the sync again.",
                "success");
            fnCloseGitIdentityModal();
        } catch (error) {
            _fnShowGitIdentityError(
                error.message || "Failed to save identity.");
        }
    }


    return {
        fnOpenPushModal: fnOpenPushModal,
        fpromiseConnectZenodoCredentialOnly:
            fpromiseConnectZenodoCredentialOnly,
        fpromiseStoreCredentialForReview: fpromiseStoreCredentialForReview,
        fnVerifyRemoteFromDashboard: fnVerifyRemoteFromDashboard,
        fnPushEnvelopeFromDashboard: fnPushEnvelopeFromDashboard,
        fnRefreshConfiguredRemotes: fnRefreshConfiguredRemotes,
        fnOpenZenodoMetadataModal: fnOpenZenodoMetadataModal,
        fnBindPushModalEvents: fnBindPushModalEvents,
        fnShowSyncError: fnShowSyncError,
        fnShowHelpPopup: fnShowHelpPopup,
        fnSyncFileToRemote: fnSyncFileToRemote,
        fsFormatFileCount: fsFormatFileCount,
        fnRenderRemoteSyncPanel: fnRenderRemoteSyncPanel,
        fnRenderRemoteConsistencyBanner: fnRenderRemoteConsistencyBanner,
        fnInvalidateVerifyCache: fnInvalidateVerifyCache,
        fnResetState: fnResetState,
        fnOpenRemotePicklistForBadge: fnOpenRemotePicklistForBadge,
        fnOpenRowOverflowMenu: fnOpenRowOverflowMenu,
        fnOpenActionMenu: fnOpenActionMenu,
        fnDismissPicklistsBeforeRender: fnDismissPicklistsBeforeRender,
        fnReanchorActionMenuAfterRender: fnReanchorActionMenuAfterRender,
        fnViewDetailRow: fnViewDetailRow,
        fnDismissAllPicklists: fnDismissAllPicklists,
        fnOpenGitIdentityModal: fnOpenGitIdentityModal,
        fnCloseGitIdentityModal: fnCloseGitIdentityModal,
        fnSaveGitIdentity: fnSaveGitIdentity,
        /* Exported for the browser lane: the redaction rules have a
           false-positive history (a file path eaten as a token) and
           an unexported sanitizer is one no test can drive. */
        fsSanitizeRawError: _fsSanitizeRawError,
    };
})();
