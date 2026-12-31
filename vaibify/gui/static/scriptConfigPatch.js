/* Vaibify — Startup warning remediation & pre-rebuild ad-hoc package UI.

   Renders per-warning actions from the server's parsed startup warnings,
   previews build-only vaibify.yml diffs before applying them through the
   researcher-only patch route, displays redacted container startup logs,
   and populates the pre-rebuild checklist for packages pip-installed in
   a running container since its image was built. */

var VaibifyConfigPatch = (function () {
    "use strict";

    var fnEscapeHtml = VaibifyUtilities.fnEscapeHtml;

    var _DICT_ACTION_LABELS = {
        "add-packages": "Review & add packages\u2026",
        "set-reference": "Set reference\u2026",
        "change-branch": "Change branch\u2026",
        "view-log": "View startup log",
    };

    function _fsPatchUrl(sContainerName) {
        return "/api/containers/" + encodeURIComponent(sContainerName)
            + "/config-patch";
    }

    function _fnRemoveModal(sModalId) {
        var elExisting = document.getElementById(sModalId);
        if (elExisting) elExisting.remove();
    }

    function _felementBuildWarningRow(dictRow, sContainerName, fnOnRebuild) {
        var elItem = document.createElement("li");
        elItem.className = "build-warning-row";
        var elText = document.createElement("span");
        elText.textContent = dictRow.sLine || "";
        elItem.appendChild(elText);
        var sAction = dictRow.sAction || "";
        var sLabel = _DICT_ACTION_LABELS[sAction];
        if (!sContainerName || !sLabel) return elItem;
        var elButton = document.createElement("button");
        elButton.type = "button";
        elButton.className = "btn btn-sm build-warning-action";
        elButton.dataset.warningAction = sAction;
        elButton.dataset.warningSubject = dictRow.sSubject || "";
        elButton.textContent = sLabel;
        elButton.addEventListener("click", function () {
            _fnDispatchWarningAction(dictRow, sContainerName, fnOnRebuild);
        });
        elItem.appendChild(elButton);
        return elItem;
    }

    function fnRenderWarningItems(
        elList, listWarnings, listParsedWarnings, sContainerName, fnOnRebuild
    ) {
        elList.innerHTML = "";
        var listRows = (listParsedWarnings && listParsedWarnings.length)
            ? listParsedWarnings
            : (listWarnings || []).map(function (sLine) {
                return {sLine: sLine, sAction: ""};
            });
        listRows.forEach(function (dictRow) {
            elList.appendChild(
                _felementBuildWarningRow(dictRow, sContainerName, fnOnRebuild)
            );
        });
    }

    function _fnDispatchWarningAction(dictRow, sContainerName, fnOnRebuild) {
        if (dictRow.sAction === "add-packages") {
            fnOpenDroppedPackagesModal(
                sContainerName, dictRow.sSubject || "",
                dictRow.listDroppedPackages || [], fnOnRebuild
            );
            return;
        }
        if (dictRow.sAction === "set-reference") {
            fnOpenDiffConfirmModal(
                sContainerName,
                "Set installMethod: reference for " + (dictRow.sSubject || ""),
                {
                    listRepositoryUpdates: [{
                        sName: dictRow.sSubject || "",
                        sInstallMethod: "reference",
                    }],
                },
                fnOnRebuild
            );
            return;
        }
        if (dictRow.sAction === "change-branch") {
            VaibifyModals.fnShowInputModal(
                "Update branch for " + (dictRow.sSubject || ""),
                "a branch, tag, or full commit",
                function (sBranch) {
                    fnOpenDiffConfirmModal(
                        sContainerName,
                        "Change branch for " + (dictRow.sSubject || ""),
                        {
                            listRepositoryUpdates: [{
                                sName: dictRow.sSubject || "",
                                sBranch: sBranch,
                            }],
                        },
                        fnOnRebuild
                    );
                },
                "Preview diff"
            );
            return;
        }
        if (dictRow.sAction === "view-log") {
            fnOpenStartupLogModal(sContainerName, dictRow.sSubject || "");
        }
    }

    function _fnBindEscapeClose(elModal) {
        function fnOnKeyDown(eventKey) {
            if (!document.body.contains(elModal)) {
                document.removeEventListener("keydown", fnOnKeyDown);
                return;
            }
            if (eventKey.key === "Escape") {
                elModal.remove();
                document.removeEventListener("keydown", fnOnKeyDown);
            }
        }
        document.addEventListener("keydown", fnOnKeyDown);
    }

    function _fnRenderPatchDiffResult(elDiff, elStatus, elApply, dictPlan) {
        if (!dictPlan.bChanged) {
            elDiff.style.display = "none";
            elDiff.textContent = "";
            elStatus.textContent =
                "No changes needed: vaibify.yml already carries these values.";
            elApply.disabled = true;
            return;
        }
        elDiff.textContent = dictPlan.sDiff || "";
        elDiff.style.display = "block";
        var listSkipped = dictPlan.listSkippedAlreadyPresent || [];
        elStatus.textContent = listSkipped.length > 0
            ? "Already in vaibify.yml (skipped): " + listSkipped.join(", ")
            : "Review the diff below, then apply to vaibify.yml.";
        elApply.disabled = false;
    }

    function _fnShowAppliedState(elModal, sContainerName, fnOnRebuild) {
        var elStatus = elModal.querySelector(".config-patch-status");
        var elActions = elModal.querySelector(".modal-actions");
        if (elStatus) {
            elStatus.textContent =
                "Updated vaibify.yml. Rebuild the container to apply changes.";
        }
        if (!elActions) return;
        elActions.innerHTML = "";
        var elClose = document.createElement("button");
        elClose.type = "button";
        elClose.className = "btn";
        elClose.textContent = "Close";
        elClose.addEventListener("click", function () { elModal.remove(); });
        elActions.appendChild(elClose);
        if (typeof fnOnRebuild === "function") {
            var elRebuild = document.createElement("button");
            elRebuild.type = "button";
            elRebuild.className = "btn btn-primary";
            elRebuild.id = "btnConfigPatchRebuild";
            elRebuild.textContent = "Rebuild now";
            elRebuild.addEventListener("click", function () {
                elModal.remove();
                fnOnRebuild(sContainerName);
            });
            elActions.appendChild(elRebuild);
        }
    }

    function fnOpenDiffConfirmModal(
        sContainerName, sTitle, dictPatchBody, fnOnRebuild
    ) {
        _fnRemoveModal("modalConfigPatch");
        var elModal = document.createElement("div");
        elModal.id = "modalConfigPatch";
        elModal.className = "modal-overlay";
        elModal.style.display = "flex";
        elModal.innerHTML =
            '<div class="modal config-patch-modal">' +
            '<h2>' + fnEscapeHtml(sTitle) + '</h2>' +
            '<p class="config-patch-status">Preparing diff preview\u2026</p>' +
            '<pre class="config-patch-diff" style="display:none"></pre>' +
            '<div class="modal-actions">' +
            '<button type="button" class="btn" id="btnConfigPatchCancel">' +
            'Cancel</button>' +
            '<button type="button" class="btn btn-primary" ' +
            'id="btnConfigPatchApply" disabled>Apply to vaibify.yml</button>' +
            '</div></div>';
        document.body.appendChild(elModal);
        _fnBindEscapeClose(elModal);
        var elStatus = elModal.querySelector(".config-patch-status");
        var elDiff = elModal.querySelector(".config-patch-diff");
        var elApply = elModal.querySelector("#btnConfigPatchApply");
        elModal.querySelector("#btnConfigPatchCancel").addEventListener(
            "click", function () { elModal.remove(); }
        );
        var dictDryRun = Object.assign({}, dictPatchBody, {bDryRun: true});
        VaibifyApi.fdictPost(_fsPatchUrl(sContainerName), dictDryRun).then(
            function (dictPlan) {
                _fnRenderPatchDiffResult(elDiff, elStatus, elApply, dictPlan);
            },
            function (error) {
                elStatus.textContent = "Could not build diff preview.";
                VaibifyDiagnosis.fnReportFailureFromError(error);
            }
        );
        elApply.addEventListener("click", async function () {
            elApply.disabled = true;
            try {
                await VaibifyApi.fdictPost(
                    _fsPatchUrl(sContainerName),
                    Object.assign({}, dictPatchBody, {bDryRun: false})
                );
                VaibifyApp.fnShowToast(
                    "Updated vaibify.yml. Rebuild to apply changes.", "success"
                );
                _fnShowAppliedState(elModal, sContainerName, fnOnRebuild);
            } catch (error) {
                elApply.disabled = false;
                VaibifyDiagnosis.fnReportFailureFromError(error);
            }
        });
    }

    function _flistCheckedPackages(elContainer) {
        var listSelected = [];
        elContainer.querySelectorAll('input[type="checkbox"]:checked').forEach(
            function (elBox) {
                if (elBox.value) listSelected.push(elBox.value);
            }
        );
        return listSelected;
    }

    function _fnLoadImportHints(
        elModal, sContainerName, sSubject, listPackages
    ) {
        if (!sSubject || !listPackages.length) return;
        var sUrl = "/api/containers/" + encodeURIComponent(sContainerName)
            + "/warning-package-hints?sSubject="
            + encodeURIComponent(sSubject)
            + "&sPackages=" + encodeURIComponent(listPackages.join(","));
        VaibifyApi.fdictGet(sUrl).then(function (dictHints) {
            if (!document.body.contains(elModal)) return;
            var listImported = (dictHints && dictHints.listImported) || [];
            if (!dictHints || !dictHints.bChecked || !listImported.length) {
                return;
            }
            var setImported = new Set(listImported);
            elModal.querySelectorAll(".config-patch-pkg-row").forEach(
                function (elRow) {
                    var sPkg = elRow.dataset.packageName || "";
                    if (!setImported.has(sPkg)) return;
                    var elBadge = document.createElement("span");
                    elBadge.className = "config-patch-imported-badge";
                    elBadge.textContent = "imported";
                    elRow.appendChild(elBadge);
                }
            );
            var elSelectImported = elModal.querySelector(
                "#btnConfigPatchSelectImported"
            );
            if (elSelectImported) {
                elSelectImported.textContent =
                    "Select imported (" + listImported.length + ")";
                elSelectImported.style.display = "inline-block";
                elSelectImported.addEventListener("click", function () {
                    var elList = elModal.querySelector(".config-patch-pkg-list");
                    if (!elList) return;
                    elList.querySelectorAll('input[type="checkbox"]').forEach(
                        function (elBox) {
                            elBox.checked = setImported.has(elBox.value);
                        }
                    );
                    elList.dispatchEvent(new Event("change"));
                });
            }
        }, function () {
            /* import hints are advisory; omit quietly when unavailable */
        });
    }

    function fnOpenDroppedPackagesModal(
        sContainerName, sSubject, listPackages, fnOnRebuild
    ) {
        _fnRemoveModal("modalConfigPatch");
        var elModal = document.createElement("div");
        elModal.id = "modalConfigPatch";
        elModal.className = "modal-overlay";
        elModal.style.display = "flex";
        var sItemsHtml = (listPackages || []).map(function (sPackage) {
            return '<label class="config-patch-pkg-row" data-package-name="'
                + fnEscapeHtml(sPackage) + '">'
                + '<input type="checkbox" value="'
                + fnEscapeHtml(sPackage) + '"> '
                + '<code>' + fnEscapeHtml(sPackage) + '</code></label>';
        }).join("");
        elModal.innerHTML =
            '<div class="modal config-patch-modal">' +
            '<h2>Add dropped packages to vaibify.yml</h2>' +
            '<p class="config-patch-intro">These packages were declared ' +
            'only in <code>' + fnEscapeHtml(sSubject || "repository") +
            '/.vaibify/requirements.txt</code> and were absent from the ' +
            'image. Tick the ones to add to <code>pythonPackages</code>.</p>' +
            '<div class="config-patch-select-bar">' +
            '<button type="button" class="btn btn-sm" ' +
            'id="btnConfigPatchSelectAll">Select all</button>' +
            '<button type="button" class="btn btn-sm" ' +
            'id="btnConfigPatchSelectImported" style="display:none">' +
            'Select imported</button>' +
            '<button type="button" class="btn btn-sm" ' +
            'id="btnConfigPatchSelectNone">Clear</button>' +
            '</div>' +
            '<div class="config-patch-pkg-list">' + sItemsHtml + '</div>' +
            '<p class="config-patch-status"></p>' +
            '<pre class="config-patch-diff" style="display:none"></pre>' +
            '<div class="modal-actions">' +
            '<button type="button" class="btn" id="btnConfigPatchCancel">' +
            'Cancel</button>' +
            '<button type="button" class="btn" id="btnConfigPatchPreview">' +
            'Preview diff</button>' +
            '<button type="button" class="btn btn-primary" ' +
            'id="btnConfigPatchApply" disabled>Apply to vaibify.yml</button>' +
            '</div></div>';
        document.body.appendChild(elModal);
        _fnBindEscapeClose(elModal);
        var elList = elModal.querySelector(".config-patch-pkg-list");
        var elStatus = elModal.querySelector(".config-patch-status");
        var elDiff = elModal.querySelector(".config-patch-diff");
        var elApply = elModal.querySelector("#btnConfigPatchApply");
        var listPreviewed = [];
        function fnInvalidatePreview() {
            elApply.disabled = true;
            elDiff.style.display = "none";
            elDiff.textContent = "";
            listPreviewed = [];
        }
        elList.addEventListener("change", fnInvalidatePreview);
        elModal.querySelector("#btnConfigPatchSelectAll").addEventListener(
            "click", function () {
                elList.querySelectorAll('input[type="checkbox"]').forEach(
                    function (elBox) { elBox.checked = true; }
                );
                fnInvalidatePreview();
            }
        );
        elModal.querySelector("#btnConfigPatchSelectNone").addEventListener(
            "click", function () {
                elList.querySelectorAll('input[type="checkbox"]').forEach(
                    function (elBox) { elBox.checked = false; }
                );
                fnInvalidatePreview();
            }
        );
        elModal.querySelector("#btnConfigPatchCancel").addEventListener(
            "click", function () { elModal.remove(); }
        );
        elModal.querySelector("#btnConfigPatchPreview").addEventListener(
            "click", async function () {
                var listSelected = _flistCheckedPackages(elList);
                if (!listSelected.length) {
                    elStatus.textContent = "Select at least one package first.";
                    fnInvalidatePreview();
                    return;
                }
                elStatus.textContent = "Preparing diff preview\u2026";
                try {
                    var dictPlan = await VaibifyApi.fdictPost(
                        _fsPatchUrl(sContainerName),
                        {listAddPythonPackages: listSelected, bDryRun: true}
                    );
                    listPreviewed = listSelected;
                    _fnRenderPatchDiffResult(
                        elDiff, elStatus, elApply, dictPlan
                    );
                } catch (error) {
                    elStatus.textContent = "Could not build diff preview.";
                    VaibifyDiagnosis.fnReportFailureFromError(error);
                }
            }
        );
        elApply.addEventListener("click", async function () {
            if (!listPreviewed.length) return;
            elApply.disabled = true;
            try {
                await VaibifyApi.fdictPost(
                    _fsPatchUrl(sContainerName),
                    {listAddPythonPackages: listPreviewed, bDryRun: false}
                );
                VaibifyApp.fnShowToast(
                    "Added packages to vaibify.yml. Rebuild to install them.",
                    "success"
                );
                _fnShowAppliedState(elModal, sContainerName, fnOnRebuild);
            } catch (error) {
                elApply.disabled = false;
                VaibifyDiagnosis.fnReportFailureFromError(error);
            }
        });
        _fnLoadImportHints(elModal, sContainerName, sSubject, listPackages);
    }

    function fnOpenStartupLogModal(sContainerName, sSubject) {
        _fnRemoveModal("modalStartupLogs");
        var elModal = document.createElement("div");
        elModal.id = "modalStartupLogs";
        elModal.className = "modal-overlay";
        elModal.style.display = "flex";
        var sHeading = sSubject
            ? "Startup log: " + sSubject
            : "Container startup log";
        elModal.innerHTML =
            '<div class="modal config-patch-modal">' +
            '<h2>' + fnEscapeHtml(sHeading) + '</h2>' +
            '<p class="config-patch-status">Loading redacted container logs\u2026</p>' +
            '<pre class="config-patch-log" style="display:none"></pre>' +
            '<div class="modal-actions">' +
            '<button type="button" class="btn" id="btnStartupLogFull" ' +
            'style="display:none">Show full tail</button>' +
            '<button type="button" class="btn" id="btnStartupLogCopy" ' +
            'disabled>Copy</button>' +
            '<button type="button" class="btn btn-primary" ' +
            'id="btnStartupLogClose">Close</button>' +
            '</div></div>';
        document.body.appendChild(elModal);
        _fnBindEscapeClose(elModal);
        var elStatus = elModal.querySelector(".config-patch-status");
        var elPre = elModal.querySelector(".config-patch-log");
        var elCopy = elModal.querySelector("#btnStartupLogCopy");
        var elFull = elModal.querySelector("#btnStartupLogFull");
        elModal.querySelector("#btnStartupLogClose").addEventListener(
            "click", function () { elModal.remove(); }
        );
        async function fnLoadLogs(sFilterSubject) {
            elStatus.textContent = "Loading redacted container logs\u2026";
            var sUrl = "/api/containers/" + encodeURIComponent(sContainerName)
                + "/startup-logs?sSubject="
                + encodeURIComponent(sFilterSubject || "");
            try {
                var dictResult = await VaibifyApi.fdictGet(sUrl);
                var sLog = (dictResult && dictResult.sLog) || "";
                elPre.textContent = sLog || "(no container log output)";
                elPre.style.display = "block";
                elCopy.disabled = !sLog;
                if (dictResult && dictResult.bFiltered) {
                    elStatus.textContent =
                        "Filtered around '" + sFilterSubject + "' ("
                        + dictResult.iLineCount + " lines, credentials redacted).";
                    elFull.style.display = "inline-block";
                } else {
                    elStatus.textContent =
                        "Showing recent container log ("
                        + ((dictResult && dictResult.iLineCount) || 0)
                        + " lines, credentials redacted).";
                    elFull.style.display = "none";
                }
            } catch (error) {
                elStatus.textContent = "Could not load container startup logs.";
                VaibifyDiagnosis.fnReportFailureFromError(error);
            }
        }
        elFull.addEventListener("click", function () { fnLoadLogs(""); });
        elCopy.addEventListener("click", function () {
            VaibifyFileOps.fpromiseCopyText(elPre.textContent || "");
        });
        fnLoadLogs(sSubject);
    }

    function _fnRenderAdHocCheckboxes(elHost, dictResult, setSelected) {
        var listTop = (dictResult && dictResult.listTopLevel) || [];
        var listTransitive = (dictResult && dictResult.listTransitive) || [];
        var sState = (dictResult && dictResult.sState) || "unreadable";
        if (sState !== "measured") {
            if (dictResult && dictResult.sReason && sState !== "notRunning"
                    && sState !== "notApplicable") {
                elHost.innerHTML =
                    '<p class="adhoc-packages-note">'
                    + fnEscapeHtml(
                        "Ad-hoc pip installs not diffed: " + dictResult.sReason
                    ) + '</p>';
            }
            return;
        }
        if (!listTop.length && !listTransitive.length) {
            return;
        }
        function fsBuildRows(listNames) {
            return listNames.map(function (sName) {
                return '<label class="config-patch-pkg-row">'
                    + '<input type="checkbox" value="'
                    + fnEscapeHtml(sName) + '"> <code>'
                    + fnEscapeHtml(sName) + '</code></label>';
            }).join("");
        }
        var sTransitiveHtml = listTransitive.length > 0
            ? '<details class="adhoc-transitive-details">'
              + '<summary>Transitive dependencies ('
              + listTransitive.length + ')</summary>'
              + '<div class="config-patch-pkg-list">'
              + fsBuildRows(listTransitive) + '</div></details>'
            : "";
        elHost.innerHTML =
            '<div class="adhoc-packages-box">' +
            '<p class="adhoc-packages-title">Installed in this container ' +
            'since build &mdash; tick any to add to ' +
            '<code>pythonPackages</code> in <code>vaibify.yml</code> ' +
            'before rebuilding:</p>' +
            '<div class="config-patch-select-bar">' +
            '<button type="button" class="btn btn-sm adhoc-select-top">' +
            'Select top-level</button>' +
            '<button type="button" class="btn btn-sm adhoc-select-none">' +
            'Clear</button></div>' +
            '<div class="config-patch-pkg-list adhoc-top-list">' +
            fsBuildRows(listTop) + '</div>' +
            sTransitiveHtml + '</div>';
        function fnSyncSelected() {
            setSelected.clear();
            elHost.querySelectorAll('input[type="checkbox"]:checked').forEach(
                function (elBox) {
                    if (elBox.value) setSelected.add(elBox.value);
                }
            );
        }
        elHost.addEventListener("change", fnSyncSelected);
        var elTopBtn = elHost.querySelector(".adhoc-select-top");
        if (elTopBtn) {
            elTopBtn.addEventListener("click", function () {
                elHost.querySelectorAll(
                    '.adhoc-top-list input[type="checkbox"]'
                ).forEach(function (elBox) { elBox.checked = true; });
                fnSyncSelected();
            });
        }
        var elNoneBtn = elHost.querySelector(".adhoc-select-none");
        if (elNoneBtn) {
            elNoneBtn.addEventListener("click", function () {
                elHost.querySelectorAll('input[type="checkbox"]').forEach(
                    function (elBox) { elBox.checked = false; }
                );
                fnSyncSelected();
            });
        }
    }

    function fdictCreateRebuildPackagePicker(sContainerName) {
        var setSelected = new Set();
        return {
            flistGetSelected: function () {
                return Array.from(setSelected);
            },
            fnAttachToModal: function (elModal) {
                var elActions = elModal.querySelector(".modal-actions");
                if (!elActions) return;
                var elHost = document.createElement("div");
                elHost.id = "confirmModalAdHocPackages";
                elActions.parentNode.insertBefore(elHost, elActions);
                var sUrl = "/api/containers/"
                    + encodeURIComponent(sContainerName) + "/ad-hoc-packages";
                VaibifyApi.fdictGet(sUrl).then(function (dictResult) {
                    if (!document.body.contains(elModal)) return;
                    _fnRenderAdHocCheckboxes(elHost, dictResult, setSelected);
                }, function () {
                    /* never block rebuild if ad-hoc check fails */
                });
            },
            fbApplySelectedBeforeRebuild: async function () {
                var listSelected = Array.from(setSelected);
                if (!listSelected.length) return true;
                try {
                    var dictResult = await VaibifyApi.fdictPost(
                        _fsPatchUrl(sContainerName),
                        {listAddPythonPackages: listSelected, bDryRun: false}
                    );
                    var listAdded =
                        (dictResult && dictResult.listAddedPythonPackages)
                        || listSelected;
                    if (listAdded.length > 0) {
                        VaibifyApp.fnShowToast(
                            "Added to vaibify.yml: " + listAdded.join(", "),
                            "success"
                        );
                    }
                    return true;
                } catch (error) {
                    VaibifyDiagnosis.fnReportFailureFromError(error);
                    return false;
                }
            },
        };
    }

    return {
        fnRenderWarningItems: fnRenderWarningItems,
        fnOpenDroppedPackagesModal: fnOpenDroppedPackagesModal,
        fnOpenDiffConfirmModal: fnOpenDiffConfirmModal,
        fnOpenStartupLogModal: fnOpenStartupLogModal,
        fdictCreateRebuildPackagePicker: fdictCreateRebuildPackagePicker,
    };
})();
