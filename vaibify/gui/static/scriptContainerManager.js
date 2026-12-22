/* Vaibify — Container landing page (extracted from scriptApplication.js) */

var VaibifyContainerManager = (function () {
    "use strict";

    var _sSelectedContainerId = null;
    var _sSelectedContainerName = null;
    var _sSelectedContainerDirectory = "";
    var _bSelectedContainerIsProject = false;
    /* Each environment's exec-watch claim as of the latest poll, read
       when its chip is clicked. Kept apart from the tile HTML, which is
       reused while it is unchanged even as the claim's list of commands
       grows. */
    var _dictExecWatchByName = {};
    /* The tile list as last rendered by fnRenderContainerList. The
       picker polls every few seconds and the tiles carry nothing
       time-varying, so most polls would rebuild an identical list --
       replacing the nodes a researcher is hovering, or that a click is
       about to land on (measured on a loaded CI runner: a click on a
       tile starved for 30 seconds while the list was rebuilt under
       it). An unchanged list is left alone. Any OTHER writer of
       #listContainers must reset this to null, or its message would
       survive the next identical poll. */
    var _sLastRenderedContainerListHtml = null;
    /* Names whose deletion this tab requested and has not heard back
       about; every render reads it, so mutate it, never reassign it. */
    var _setNamesBeingDeleted = new Set();
    /* New names of the renames this tab started or saw under way, whose
       outcome it has not yet announced; mutate it, never reassign it. */
    var _setNamesAwaitingRenameOutcome = new Set();
    /* The container whose start the readiness banners describe. They
       are drawn only when a start is checked, so entering any other
       project -- or the same project after its container was removed,
       which leaves no container to describe -- must clear them. */
    var _sReadinessBannersContainerId = "";
    var _S_NETWORK_BANNER_KEY = "networkBanner";
    /* The last Docker status this tab read; the hub-load advice is
       drawn only while it says Docker answers. */
    var _bDockerAnswered = false;

    async function fnLoadContainers() {
        try {
            await fnRefreshContainerHub();
        } catch (error) {
            _fnShowContainerListLoadError(error);
        }
    }

    /* Throwing variant for the picker poller: a registry fetch failure
       must propagate so VaibifyPolling can route it to the connection
       monitor instead of leaving a stale list and hammering on. */
    async function fnRefreshContainerHub() {
        await _fnRefreshDockerStatusBanner();
        var dictResult = await VaibifyApi.fdictGet(_fsRegistryUrl());
        fnRenderContainerList(dictResult.listContainers || []);
        _fnAnnounceFinishedRenames(dictResult.listContainers || []);
        fnRenderUnrecognizedList(dictResult.listUnrecognized || []);
        VaibifyRemnants.fnRenderSummary(dictResult.dictRemnantSummary || null);
    }

    function _fnShowContainerListLoadError(error) {
        var elList = document.getElementById("listContainers");
        _sLastRenderedContainerListHtml = null;
        var sReason = VaibifyUtilities.fsSanitizeErrorForUser(
            error && error.message);
        elList.innerHTML =
            '<p class="picker-load-error">The environment list could ' +
            'not be loaded: ' + VaibifyUtilities.fnEscapeHtml(sReason) +
            ' Use \u21bb to try again, or ' +
            '<button type="button" class="btn-link" ' +
            'id="btnDiagnoseListLoad">run a diagnosis</button>.</p>';
        var elDiagnose = document.getElementById("btnDiagnoseListLoad");
        if (elDiagnose) {
            elDiagnose.addEventListener(
                "click", VaibifyDiagnosis.fnShowDoctorReport);
        }
    }

    async function _fnRefreshDockerStatusBanner() {
        var elBanner = document.getElementById("dockerStatusBanner");
        if (!elBanner) return;
        try {
            var dictStatus = await VaibifyApi.fdictGet(
                "/api/system/docker-status"
            );
            _bDockerAnswered = !!dictStatus.bAvailable;
            if (dictStatus.bAvailable) {
                _fnShowSetupAdviceWhileDockerAnswers(elBanner);
                return;
            }
            _fnRenderDockerStatusBanner(elBanner, dictStatus);
        } catch (error) {
            _bDockerAnswered = false;
            /* Hiding the banner here used to read as "Docker is fine"
               whenever the PROBE failed, which is the one moment the
               researcher most needs to hear that vaibify cannot tell. */
            _fnRenderDockerStatusBanner(
                elBanner, _fdictDescribeUncheckedDocker(error));
        }
    }

    /* A failed check is a statement about the check, never about
       Docker: with vaibify's own server stopped, this banner once read
       "Docker is unavailable" over a Docker that was answering
       (researcher-reported, 2026-10-26). Retry and Set up Docker both
       ask that server, so a server that is not answering gets Reload,
       the remedy the connection toast also offers. */
    function _fdictDescribeUncheckedDocker(error) {
        if (error && error.sKind === "network") {
            return {
                sHeadline: "vaibify's server is not answering.",
                sHint: "Docker was not checked. Start vaibify again: it " +
                    "opens a fresh dashboard. If it comes back on this " +
                    "page's port, Reload works too.",
                bServerNotAnswering: true,
            };
        }
        return {
            sHeadline: "Docker was not checked.",
            sHint: "vaibify could not ask whether Docker is available: " +
                VaibifyUtilities.fsSanitizeErrorForUser(
                    error && error.message) + " Click Retry.",
        };
    }

    function _fsDockerBannerActionsHtml(dictStatus) {
        if (dictStatus.bServerNotAnswering) {
            return '<button id="btnReloadDashboard" type="button">' +
                'Reload</button>';
        }
        return '<button id="btnSetupDocker" type="button">' +
            'Set up Docker</button>' +
            '<button id="btnRetryDockerStatus" type="button">' +
            'Retry</button>';
    }

    /* Docker answering is not Docker being ready: the Colima machine
       can be too small to build in, and the wizard is how that is
       fixed. The "unavailable" text goes at once; the advice is the
       hub's answer from this page load, rendered in place. */
    function _fnShowSetupAdviceWhileDockerAnswers(elBanner) {
        if (!elBanner.classList.contains("docker-status-banner-advice")) {
            elBanner.style.display = "none";
            elBanner.innerHTML = "";
        }
        VaibifyRuntimeSetup.fpromiseReadHubAdvice().then(function (dictAdvice) {
            if (_bDockerAnswered) {
                VaibifyRuntimeSetup.fnRenderAdviceInBanner(elBanner, dictAdvice);
            }
        });
    }

    function _fnRenderDockerStatusBanner(elBanner, dictStatus) {
        elBanner.classList.remove("docker-status-banner-advice");
        delete elBanner.dataset.adviceKey;
        var sHint = VaibifyUtilities.fnEscapeHtml(dictStatus.sHint || "");
        var sCommand = VaibifyUtilities.fnEscapeHtml(
            dictStatus.sCommand || ""
        );
        var sError = VaibifyUtilities.fnEscapeHtml(dictStatus.sError || "");
        var sEndpoint = VaibifyUtilities.fnEscapeHtml(
            dictStatus.sEndpoint || ""
        );
        var sDetail =
            (sEndpoint
                ? 'Endpoint vaibify used: <code>' + sEndpoint + '</code>.'
                : '') +
            (sError ? '<div>' + sError + '</div>' : '');
        var sHeadline = VaibifyUtilities.fnEscapeHtml(
            dictStatus.sHeadline || "Docker is unavailable.");
        elBanner.innerHTML =
            '<div class="docker-status-banner-message">' +
            '<strong>' + sHeadline + '</strong> ' + sHint +
            (sCommand
                ? ' Usually this failure means you need to run <code>'
                  + sCommand + '</code> and then click Retry. If that '
                  + 'does not fix it, run <code>vaibify doctor</code> '
                  + 'for a full diagnosis.'
                : '') +
            (sDetail
                ? '<details class="docker-status-banner-detail">'
                  + '<summary>Details</summary>' + sDetail + '</details>'
                : '') +
            '</div>' +
            '<div class="docker-status-banner-actions">' +
            _fsDockerBannerActionsHtml(dictStatus) + '</div>';
        elBanner.style.display = "flex";
        var elRetry = document.getElementById("btnRetryDockerStatus");
        if (elRetry) {
            elRetry.addEventListener("click", _fnRetryDockerStatus);
        }
        var elSetup = document.getElementById("btnSetupDocker");
        if (elSetup) {
            elSetup.addEventListener("click", VaibifyRuntimeSetup.fnOpen);
        }
        var elReload = document.getElementById("btnReloadDashboard");
        if (elReload) {
            elReload.addEventListener("click", function () {
                window.location.reload();
            });
        }
    }

    async function _fnRetryDockerStatus() {
        var elRetry = document.getElementById("btnRetryDockerStatus");
        if (elRetry) elRetry.disabled = true;
        try {
            var dictStatus = await VaibifyApi.fdictPostRaw(
                "/api/system/docker-status/retry"
            );
            if (dictStatus.bAvailable) {
                VaibifyApp.fnShowToast(
                    "Docker is available. To start a container, open "
                    + "its \u22ee menu and choose Start.",
                    "success"
                );
                await fnLoadContainers();
                return;
            }
            VaibifyApp.fnShowToast(
                "Docker still unavailable. " + (dictStatus.sHint || ""),
                "error"
            );
            await _fnRefreshDockerStatusBanner();
        } catch (error) {
            VaibifyDiagnosis.fnReportFailureFromError(error);
        } finally {
            var elRetryAfter = document.getElementById(
                "btnRetryDockerStatus"
            );
            if (elRetryAfter) elRetryAfter.disabled = false;
        }
    }

    function fnRenderContainerList(listContainers) {
        var elList = document.getElementById("listContainers");
        _dictExecWatchByName = {};
        listContainers.forEach(function (dictContainer) {
            if (dictContainer.dictExecWatch) {
                _dictExecWatchByName[dictContainer.sName] =
                    dictContainer.dictExecWatch;
            }
        });
        var sHtml = listContainers.length === 0
            ? '<p class="muted-text" style="text-align: center;">' +
                "No containers registered. Click + to add one.</p>"
            : listContainers.map(function (dictContainer) {
                return fsRenderContainerTile(dictContainer);
            }).join("");
        if (sHtml === _sLastRenderedContainerListHtml) return;
        _sLastRenderedContainerListHtml = sHtml;
        elList.innerHTML = sHtml;
        if (listContainers.length > 0) fnBindContainerTiles(elList);
    }

    function fnRenderUnrecognizedList(listUnrecognized) {
        var elSection = document.getElementById("unrecognizedSection");
        var elList = document.getElementById("listUnrecognized");
        if (listUnrecognized.length === 0) {
            elSection.style.display = "none";
            return;
        }
        elSection.style.display = "";
        elList.innerHTML = listUnrecognized.map(function (c) {
            return (
                '<div class="container-card unrecognized" data-id="' +
                VaibifyUtilities.fnEscapeHtml(c.sContainerId) +
                '" data-name="' +
                VaibifyUtilities.fnEscapeHtml(c.sName) + '">' +
                '<span class="name">' +
                VaibifyUtilities.fnEscapeHtml(c.sName) + "</span>" +
                '<span class="image">' +
                VaibifyUtilities.fnEscapeHtml(c.sImage) + "</span></div>"
            );
        }).join("");
        elList.querySelectorAll(".container-card").forEach(function (el) {
            el.addEventListener("click", function () {
                _fnClaimAndConnectUnrecognized(
                    el.dataset.id, el.dataset.name);
            });
        });
    }

    async function _fnClaimAndConnectUnrecognized(sId, sName) {
        /* An unrecognized container has no registry entry, but its docker
           NAME is still the canonical claim key. Claim it before
           connecting so the session holds a lease the pipeline and
           terminal WebSockets can present; without the claim every WS
           closes 4403. The claim is keyed by name, the connect by id. */
        if (sName) {
            var bClaimed = await fbClaimContainer(sName);
            if (!bClaimed) return;
        }
        fnConnectToContainer(sId);
    }

    function _fbHostProject(dictContainer) {
        /* Absent sMode means container: that is what every registry
           entry written before host mode existed meant. */
        return dictContainer.sMode === "host";
    }

    function _fbIsProject(dictContainer) {
        /* A container is a Project by definition; a host entry is a
           Project only when it has been promoted (bIsProject true). The
           backend enrichment carries the flag, so the tile never
           re-derives the sandbox/Project distinction. */
        if (!_fbHostProject(dictContainer)) return true;
        return dictContainer.bIsProject === true;
    }

    function fsRenderContainerTile(dictContainer) {
        var bDeleting = _setNamesBeingDeleted.has(dictContainer.sName) ||
            Boolean(dictContainer.dictPendingRename);
        var sStatusClass = bDeleting
            ? "status-pending" : _fsStatusDotClass(dictContainer.sStatus);
        var bHost = _fbHostProject(dictContainer);
        var bIsProject = _fbIsProject(dictContainer);
        /* A host project has no container, so the registry sends no
           sContainerId. Its resource id IS its registry name -- the
           same substitution the backend claim path makes -- and the
           tile has to carry it, or the click path resolves nothing
           and returns silently. */
        var sId = bHost
            ? (dictContainer.sName || "")
            : (dictContainer.sContainerId || "");
        var bQuarantined = dictContainer.bQuarantined === true;
        /* A quarantined container is refused for a reason the researcher
           can act on, so it must NOT wear the generic "locked" grey and
           its "in use by another session" message -- that mislabels a
           zombie-process problem as somebody else's tab. It gets its own
           attention state and a clickable chip instead. */
        var bUnavailable = !bQuarantined && _fbContainerUnavailable(
            dictContainer);
        var sStateClass = bDeleting ? " container-tile--deleting" : (
            bQuarantined
                ? " container-tile--quarantined"
                : (bUnavailable ? " container-tile--locked" : ""));
        var sLockedMessage = _fsUnavailableMessage(dictContainer);
        var sLockedTitle = bUnavailable
            ? ' title="' + sLockedMessage + '"' : "";
        var sLockedAttr = bUnavailable
            ? ' data-locked="true" data-locked-message="' +
              sLockedMessage + '"'
            : "";
        var sStatusTitle = (bDeleting || bUnavailable || bQuarantined)
            ? "" : ' title="' + VaibifyUtilities.fnEscapeHtml(
                _fsTileStatusTooltip(dictContainer, bHost)) + '"';
        return (
            '<div class="container-tile' + sStateClass +
            '" data-name="' +
            VaibifyUtilities.fnEscapeHtml(dictContainer.sName) +
            '" data-container-id="' + VaibifyUtilities.fnEscapeHtml(sId) +
            '" data-mode="' + (bHost ? "host" : "container") +
            '" data-is-project="' + (bIsProject ? "true" : "false") +
            '" data-quarantined="' + (bQuarantined ? "true" : "false") +
            '" data-renaming="' +
            (dictContainer.dictPendingRename ? "true" : "false") +
            _fsRenderNameDisagreementData(dictContainer) +
            '" data-image-source="' +
            (_fbImageObtained(dictContainer) ? "archive" : "build") +
            '" data-allow-emulation="' +
            (_fbImageObtained(dictContainer) &&
                dictContainer.dictImageSource.bAllowEmulation === true
                ? "true" : "false") +
            '" data-pinned-obtainable="' +
            (dictContainer.bPinnedImageObtainable === true
                ? "true" : "false") +
            '"' + _fsRenderHostTileData(dictContainer, bHost) +
            sLockedAttr + sLockedTitle + '>' +
            '<div class="container-tile-main"' + sStatusTitle + '>' +
            '<span class="status-dot ' + sStatusClass + '"></span>' +
            '<span class="container-tile-name">' +
            VaibifyUtilities.fnEscapeHtml(dictContainer.sName) + "</span>" +
            _fsRenderLifecycleProgress(dictContainer) +
            _fsRenderNameDisagreementChip(dictContainer) +
            _fsRenderContainmentChip(dictContainer, bHost) +
            _fsRenderExecWatchChip(dictContainer) +
            _fsRenderContainerizingChip(dictContainer, bHost) +
            _fsRenderHeldChip(dictContainer) +
            _fsRenderHostTileNote(dictContainer, bHost) +
            _fsRenderRenameFailureNote(dictContainer) +
            "</div>" +
            '<button class="btn-icon container-tile-actions" ' +
            'title="Actions">&#8942;</button>' +
            _fsRenderTileGear(bHost) +
            '<div class="container-tile-menu" style="display:none;">' +
            _fsRenderContainerOnlyMenuItems(
                bHost, _fbImageObtained(dictContainer),
                dictContainer.bPinnedImageObtainable === true,
                dictContainer.sRebuiltImageIso || "") +
            _fsRenderHostConvertMenuItem(bHost) +
            _fsRenderReleaseMenuItem(dictContainer) +
            _fsRenderRenameMenuItem(dictContainer) +
            /* "Remove from list" stopped being the destructive item
               here the moment a permanent Delete joined the menu
               beneath it. It deletes nothing -- the container, the
               image and every file survive it, and re-adding the
               directory brings the tile back -- so it no longer wears
               the red the irreversible action needs to own. Two
               controls with opposite consequences, one line apart and
               painted identically, is the same defect the Determinism
               row shipped: the researcher reads a pair and cannot see
               which one they cannot undo. */
            '<div class="container-menu-item" ' +
            'data-action="remove">Remove from list</div>' +
            _fsRenderDeleteMenuItem(bHost) +
            "</div></div>"
        );
    }

    function _fsRenderLifecycleProgress(dictContainer) {
        /* A rename re-keys everything the tile stands for, so while one
           runs the tile says so and offers nothing: the hub's journal is
           the authority, read on every poll. The new name shows only
           once the registry has switched to it (ruling D3). */
        var dictRename = dictContainer.dictPendingRename;
        var sText = "";
        if (_setNamesBeingDeleted.has(dictContainer.sName)) {
            sText = "Deleting…";
        } else if (dictRename && !dictRename.bLive) {
            sText = "Rename to " + dictRename.sNewName + " did not " +
                "finish: restart vaibify, or run 'vaibify reconcile'";
        } else if (dictRename && dictRename.sStage === "finishing") {
            sText = "Finishing rename…";
        } else if (dictRename) {
            var listSizes = (dictRename.listCopySizes || []).filter(
                function (sSize) { return Boolean(sSize); });
            sText = "Renaming to " + dictRename.sNewName + "…" +
                (listSizes.length
                    ? " (copying " + listSizes.join(" + ") + ")" : "");
        }
        if (!sText) return "";
        return '<span class="container-tile-progress">' +
            VaibifyUtilities.fnEscapeHtml(sText) + "</span>";
    }

    function _fsRenderRenameFailureNote(dictContainer) {
        if (!dictContainer.sRenameFailure) return "";
        var sFailure = VaibifyUtilities.fnEscapeHtml(
            dictContainer.sRenameFailure);
        return '<span class="container-tile-note" title="' + sFailure +
            '">' + sFailure + "</span>";
    }

    function _fnAnnounceFinishedRenames(listContainers) {
        /* The server's sentence about the rename's one commit: what was
           committed and where to push it, or why nothing was and the
           command that would. Shown as written, once, and only in a tab
           that saw the rename under way: the listing keeps carrying it,
           and a tab opened later would repeat news already read. It
           stays until closed because it tells the researcher what to do
           next. */
        listContainers.forEach(function (dictContainer) {
            var dictRename = dictContainer.dictPendingRename;
            if (dictRename) {
                _setNamesAwaitingRenameOutcome.add(dictRename.sNewName);
                return;
            }
            if (!_setNamesAwaitingRenameOutcome.delete(dictContainer.sName)) {
                return;
            }
            if (dictContainer.sRenameOutcome) {
                VaibifyApp.fnShowToast(dictContainer.sRenameOutcome, "info",
                    null, "", null, true);
            }
        });
    }

    function _fsRenderNameDisagreementData(dictContainer) {
        var dictDisagreement = dictContainer.dictNameDisagreement;
        if (!dictDisagreement) return '" data-name-disagreement="false';
        return '" data-name-disagreement="true" data-file-name="' +
            VaibifyUtilities.fnEscapeHtml(dictDisagreement.sFileName) +
            '" data-name-message="' +
            VaibifyUtilities.fnEscapeHtml(dictDisagreement.sMessage);
    }

    function _fsRenderNameDisagreementChip(dictContainer) {
        /* The file and the registry name this environment differently,
           so nothing can start until they agree. The chip is the
           affordance: it opens the two remedies, as the quarantined
           chip opens its explanation. */
        if (!dictContainer.dictNameDisagreement) return "";
        return '<button type="button" class="containment-chip ' +
            'containment-chip--name-differs" title="' +
            VaibifyUtilities.fnEscapeHtml(
                dictContainer.dictNameDisagreement.sMessage) +
            '">name differs</button>';
    }

    function _fsRenderExecWatchChip(dictContainer) {
        /* A command Vaibify did not start ran in this container, so
           Vaibify cannot prove the container is quiet. Only that state
           earns a chip; "none seen" and "cannot watch" assert nothing
           a researcher must act on. */
        var dictClaim = dictContainer.dictExecWatch;
        if (!dictClaim || dictClaim.sState !== "unproven") return "";
        return '<button type="button" class="containment-chip ' +
            'containment-chip--unproven" title="A command Vaibify did ' +
            'not start ran in this container. Click to see what.">' +
            "outside command</button>";
    }

    function _fnShowExecWatchExplanation(sName) {
        /* Every line is set as text: the commands were reported from
           inside the container, so none of it is markup. */
        var dictClaim = _dictExecWatchByName[sName];
        if (!dictClaim) return;
        VaibifyModals.fnShowInfoModal("A command from outside Vaibify", "");
        var elBody = document.querySelector("#modalInfo .modal-info-body");
        var fnAppendText = function (sTag, sText) {
            var el = document.createElement(sTag);
            el.textContent = sText;
            elBody.appendChild(el);
            return el;
        };
        fnAppendText("p", dictClaim.sReason || "");
        var elList = document.createElement("ul");
        (dictClaim.listForeignExecs || []).slice().reverse()
            .forEach(function (dictExec) {
                var elItem = document.createElement("li");
                elItem.textContent = dictExec.sStartedIso + "  " +
                    (dictExec.sCommand || "(no command reported)");
                elList.appendChild(elItem);
            });
        if (elList.children.length) elBody.appendChild(elList);
        if (dictClaim.sWatchingSinceIso) {
            fnAppendText("p", "Watched since " +
                dictClaim.sWatchingSinceIso + "; nothing is known about " +
                "any time before then.");
        }
        fnAppendText("p", "Stopping or restarting the container ends " +
            "whatever these commands started and clears this. To see " +
            "what is still open, run:");
        fnAppendText("pre", dictClaim.sRemedy || "");
    }

    function _fsRenderRenameMenuItem(dictContainer) {
        /* Allowed only while the environment is stopped (ruling D2):
           its volumes are copied, and a running container could write
           to them mid-copy. The server refuses a running one anyway. */
        if (dictContainer.sStatus === "running") {
            return '<div class="container-menu-item disabled" ' +
                'data-action="rename-disabled" title="Stop the ' +
                'environment to rename it.">Rename…</div>';
        }
        return '<div class="container-menu-item" data-action="rename">' +
            "Rename…</div>";
    }

    function _fsRenderDeleteMenuItem(bHost) {
        /* Container tiles only. A host project owns no container, no
           volume and no image -- the only thing vaibify holds for it is
           the registry entry, which "Remove from list" above already
           removes in full. Offering "Delete" there could only mean
           deleting the researcher's own directory, which no dashboard
           button will ever do. */
        if (bHost) return "";
        return (
            '<div class="container-menu-separator"></div>' +
            '<div class="container-menu-item danger ' +
            'container-menu-item--irreversible" ' +
            'data-action="delete-environment">Delete environment…</div>'
        );
    }

    function _fsRenderHeldChip(dictContainer) {
        /* The tab that started or claimed a container holds it until it
           opens or releases it. A held tile that looked like every other
           running one is how a researcher came to be refused a second
           container with no idea why. */
        if (dictContainer.bOwnedByThisSession !== true) return "";
        return '<span class="containment-chip containment-chip--held" ' +
            'title="This browser tab holds this container. Open it, or ' +
            'release it from the \u22ee menu to open another.">' +
            "held by this tab</span>";
    }

    function _fsRenderReleaseMenuItem(dictContainer) {
        if (dictContainer.bOwnedByThisSession !== true) return "";
        return '<div class="container-menu-item" data-action="release">' +
            "Release</div>";
    }

    async function fnReleaseHeldContainer(sName) {
        await fnReleaseClaim(sName);
        if (!VaibifyApp.fsGetLeaseForContainer(sName)) {
            VaibifyApp.fnShowToast(
                "Released '" + sName + "'. This tab can now open " +
                "another container.", "success");
        }
        await fnLoadContainers();
    }

    var _DICT_CONTAINERIZING_LABELS = {
        "obtaining": "Containerizing…",
        "committing": "Containerizing…",
        "waiting": "Download stopped: your decision",
        "ready": "Image ready: close the project to finish",
        "interrupted": "Containerizing was interrupted",
    };

    function _fsRenderContainerizingChip(dictContainer, bHost) {
        /* A host project the hub is containerizing stays a host project
           until the image is in hand, so the tile stays usable and the
           chip says where the hub has got to. The chip opens the
           window the decisions are taken from; its words come from the
           hub's state on every poll, never from this tab's memory. */
        var dictPending = dictContainer.dictPendingConversion;
        if (!bHost || !dictPending) return "";
        var sState = dictPending.sState || "obtaining";
        /* The progress itself lives in the window the chip opens; the
           chip only names the state, so the two never disagree. */
        var sLabel = _DICT_CONTAINERIZING_LABELS[sState] || "Containerizing…";
        return (
            '<button type="button" class="containment-chip ' +
            'containment-chip--containerizing" data-pending-conversion-state="' +
            VaibifyUtilities.fnEscapeHtml(sState) + '" data-containerizing-name="' +
            VaibifyUtilities.fnEscapeHtml(dictContainer.sName) +
            '" title="Open the containerizing window">' +
            VaibifyUtilities.fnEscapeHtml(sLabel) + "</button>"
        );
    }

    function _fsRenderContainmentChip(dictContainer, bHost) {
        /* The list is grouped by MACHINE, so the tile has to say the
           other thing: whether the work is contained. It used to be
           said by the status dot alone, in the brand colour, which
           spent vaibify's own blue on "this one is the odd one out"
           and told a researcher nothing about why. The uncontained
           chip deliberately matches the in-workflow badge, because it
           is the same claim about the same project.

           A quarantined container overrides that label entirely: the
           chip becomes a clickable "quarantined" button that opens the
           explanation, because the researcher's first question is not
           "is this contained" but "why can't I get in". */
        if (dictContainer.bQuarantined === true) {
            return (
                '<button type="button" class="containment-chip ' +
                'containment-chip--quarantined" ' +
                'data-quarantine-name="' +
                VaibifyUtilities.fnEscapeHtml(dictContainer.sName) +
                '" title="Why is this container blocked?">' +
                "quarantined</button>"
            );
        }
        return (
            '<span class="containment-chip containment-chip--' +
            (bHost ? "direct" : "contained") + '">' +
            (bHost ? "uncontained" : "contained") + "</span>"
        );
    }

    function _fsRenderHostTileData(dictContainer, bHost) {
        /* The directory is what the acknowledgement is keyed by, and
           whether it HAS been acknowledged is the backend's answer --
           it canonicalises the path, so a symlinked alias of an
           accepted project is not warned about a second time. */
        if (!bHost) return "";
        return (
            ' data-directory="' +
            VaibifyUtilities.fnEscapeHtml(dictContainer.sDirectory || "") +
            '" data-warning-acknowledged="' +
            (dictContainer.bHostWarningAcknowledged ? "true" : "false") +
            '"'
        );
    }

    function _fsRenderTileGear(bHost) {
        /* The settings modal is entirely container fields -- keep the
           host awake while the CONTAINER runs, CPU and memory limits
           on a container that does not exist. Hiding it is courtesy;
           the routes refuse a host project on their own. */
        if (bHost) return "";
        return (
            '<button class="btn-icon container-tile-gear" ' +
            'title="Settings">&#9881;</button>'
        );
    }

    function _fbImageObtained(dictContainer) {
        /* The registry entry is the authority on how a project's image
           comes to exist. A tile branches on THIS, never on what the
           conversion answered a while ago. */
        var dictSource = dictContainer && dictContainer.dictImageSource;
        return Boolean(dictSource && dictSource.sSource === "archive");
    }

    function _fsRenderContainerOnlyMenuItems(bHost, bObtained,
                                             bPinnedObtainable,
                                             sRebuiltImageIso) {
        /* Start, stop, restart and the two rebuilds all drive Docker
           machinery a host project has none of. The server refuses
           them with a 409 naming host mode; this only keeps the
           researcher from being offered them. A project whose image
           was OBTAINED from the author's pin is offered a re-obtain
           and an explicit switch instead of a rebuild: a silent build
           over the author's image is exactly what the server refuses.
           A BUILT project whose clone pins an obtainable image is
           offered the switch the other way, because a build's digest
           can never match the author's bytes and the researcher who
           pressed Next through the wizard has no other way back. */
        if (bHost) return "";
        var sSwitchToPinned = bPinnedObtainable
            ? '<div class="container-menu-item" ' +
              'data-action="switch-to-pinned-image">' +
              "Switch to the author’s pinned image</div>"
            : "";
        /* Update vaibify tools restacks vaibify's own files on the
           environment the container runs, obtained or built, so it is
           offered to both; it never rebuilds the environment. */
        var sUpdateTools = '<div class="container-menu-item" ' +
            'data-action="update-tools">Update vaibify tools</div>';
        var sRebuildItems = bObtained
            ? '<div class="container-menu-item" data-action="reobtain">' +
              "Re-obtain the pinned image</div>" +
              '<div class="container-menu-item" ' +
              'data-action="switch-to-building">' +
              "Switch to building from the Dockerfile</div>" + sUpdateTools +
              _fsRenderSwitchToRebuiltItem(sRebuiltImageIso)
            : '<div class="container-menu-item" data-action="rebuild">' +
              "Rebuild</div>" +
              '<div class="container-menu-item" data-action="force-rebuild">' +
              "Force Rebuild</div>" + sUpdateTools +
              _fsRenderSwitchToRebuiltItem(sRebuiltImageIso) +
              sSwitchToPinned;
        return (
            '<div class="container-menu-item" data-action="start">' +
            "Start</div>" +
            '<div class="container-menu-item" data-action="cancel-start">' +
            "Cancel Start</div>" +
            '<div class="container-menu-item" data-action="stop">' +
            "Stop</div>" +
            '<div class="container-menu-item" data-action="restart">' +
            "Restart</div>" +
            sRebuildItems +
            '<div class="container-menu-separator"></div>'
        );
    }

    function _fsRenderSwitchToRebuiltItem(sRebuiltImageIso) {
        /* A rebuild's staged image that nobody switched to -- the hub
           restarted, or a switch waited on a run and was never taken.
           The server reports it on the listing; the next Rebuild
           overwrites it. */
        if (!sRebuiltImageIso) return "";
        return '<div class="container-menu-item" ' +
            'data-action="switch-to-rebuilt-image">' +
            "Switch to the rebuilt image (built " +
            VaibifyUtilities.fnEscapeHtml(
                _fsLocalTime(sRebuiltImageIso)) + ")</div>";
    }

    function _fsLocalTime(sIso) {
        var dateParsed = new Date(sIso);
        if (isNaN(dateParsed.getTime())) return sIso || "";
        return dateParsed.toLocaleString();
    }

    function _fsRenderHostConvertMenuItem(bHost) {
        /* Only a host tile carries this action; a container tile has
           nothing here.

           ONE label for both host states (2026-09-04). It used to read
           "Make a Project…" for a sandbox and "Containerize…" for a
           promoted host Project, which asked a researcher to create
           the thing they had spent the whole walkthrough working
           inside: the dashboard says Project everywhere, the file is
           named project.json, and the PROOF tab grades it -- so an
           action offering to MAKE one reads as though the project
           does not exist (researcher-reported). The sandbox/Project
           distinction is a registry flag, not something the reader can
           see, and containerizing is what either state is here to do.

           The noun is ENVIRONMENT, not Project (researcher-reported
           2026-09-04, second pass). Nothing here happens to the
           project: the directory, the git history and the outputs are
           untouched, and the tile sits in the Environments hub. What
           the action replaces is the interpreter, the libraries and
           the OS the steps run against -- which is also the only
           thing PROOF Level 3 is asking for. "Containerize Project"
           named the one part that does not change.

           The two flows still differ underneath: a sandbox reaches the
           destination step (host Project or container), a promoted
           Project skips it because there is no destination left to
           choose. */
        if (!bHost) return "";
        var sLabel = "Containerize Environment";
        return (
            '<div class="container-menu-item" data-action="convert">' +
            sLabel + "</div>" +
            '<div class="container-menu-separator"></div>'
        );
    }

    function _fsRenderHostTileNote(dictContainer, bHost) {
        /* A missing host project is a directory that moved or a
           config that was deleted. Naming the path is the whole
           remedy: the researcher can see at a glance whether they
           renamed a folder or are looking at a stale entry. */
        if (!bHost || dictContainer.sStatus !== "missing") return "";
        return (
            '<span class="container-tile-note">' +
            VaibifyUtilities.fnEscapeHtml(
                dictContainer.sDirectory || "directory unknown") +
            "</span>"
        );
    }

    function _fbContainerUnavailable(dictContainer) {
        return dictContainer.bLocked === true
            || dictContainer.bOwnedByOtherSession === true;
    }

    /* The listing locks a tile whose operation journal is BUSY: an
       operation is still running, often this very hub's own (a request
       a closed tab started). That is not "another vaibify session", and
       telling the researcher to close one sends them looking for a
       window that does not exist. */
    var _S_BUSY_MESSAGE = "An operation on it is still finishing.";

    function _fsUnavailableMessage(dictContainer) {
        if (dictContainer.bOwnedByOtherSession === true) {
            return "In use in another browser session.";
        }
        if (dictContainer.sJournalState === "BUSY") {
            return _S_BUSY_MESSAGE;
        }
        if (dictContainer.bLocked === true) {
            return _fsLockedMessage(dictContainer.iLockedByPort);
        }
        return "";
    }

    function _fsUnavailableRemedy(sLockedMessage, bBusy) {
        /* The obstacle alone ("in use in another ...") left the
           researcher at the same tile with nothing to try. */
        if (bBusy === true || sLockedMessage === _S_BUSY_MESSAGE) {
            return "Wait a few seconds for it to finish, then select " +
                "it again.";
        }
        if (sLockedMessage.indexOf("browser session") >= 0) {
            return "Close it in that tab, or use \u29C9 New vaibify " +
                "window to work on a different environment here.";
        }
        return "Close it in that vaibify window, or run 'vaibify " +
            "sessions' in a terminal to see and stop it.";
    }

    function _fsLockedMessage(iLockedByPort) {
        var sSuffix = iLockedByPort
            ? " on port " + iLockedByPort : "";
        return "In use by another vaibify session" + sSuffix + ".";
    }

    async function _fnShowQuarantineExplanation(sName) {
        /* The "why" a researcher would otherwise reach an agent for. The
           detail route is read-only and returns only the journal's
           allowlisted fields, so nothing here needs the container's
           lease. */
        try {
            var dictDetail = await VaibifyApi.fdictGet(
                "/api/registry/" + encodeURIComponent(sName) +
                "/quarantine");
            VaibifyModals.fnShowInfoModal(
                "Container '" + sName + "' is blocked (quarantined)",
                _fsRenderQuarantineExplanation(dictDetail));
            _fnBindQuarantineRemedyCopy(dictDetail.sRemedy || "");
            _fnBindQuarantineReconcile(sName, dictDetail);
        } catch (error) {
            VaibifyDiagnosis.fnReportFailureFromError(error);
        }
    }

    function _fsRenderQuarantineExplanation(dictDetail) {
        var listRecords = dictDetail.listRecords || [];
        var sIntro =
            "<p>Vaibify blocked this container because it could not " +
            "prove that every operation on it finished cleanly — most " +
            "often a terminal or command left a process running inside " +
            "the container. This is a safety check to keep the " +
            "dashboard honest, <strong>not</strong> data loss: your " +
            "workspace is untouched.</p>";
        var sBody = listRecords.length
            ? _fsRenderQuarantineRecords(listRecords)
            : ("<p>The container's operation journal could not be read " +
               "(state: " +
               VaibifyUtilities.fnEscapeHtml(dictDetail.sReadState || "") +
               ").</p>");
        var sActions = dictDetail.bReconcilableHere
            ? ('<p><strong>To clear it,</strong> reconcile: vaibify ' +
               "re-checks every operation above and unblocks the " +
               "container once all of them are proven finished.</p>" +
               '<button class="btn btn-primary ' +
               'quarantine-reconcile-button" type="button">' +
               "Reconcile now</button>" +
               '<p class="quarantine-reconcile-outcome" ' +
               'style="display:none"></p>')
            : ("<p>This journal cannot be cleared from the dashboard " +
               "— run the command below on the host machine, which " +
               "can inspect it and offer the recovery options.</p>");
        var sRemedy =
            "<p>The command-line equivalent, on the host machine (not " +
            "inside the container):</p>" +
            '<pre class="quarantine-remedy">' +
            VaibifyUtilities.fnEscapeHtml(dictDetail.sRemedy || "") +
            "</pre>" +
            '<button class="btn quarantine-copy-button" type="button">' +
            "Copy command</button>";
        return sIntro + sBody + sActions + sRemedy;
    }

    function _fnBindQuarantineReconcile(sName, dictDetail) {
        var elButton = document.querySelector(
            "#modalInfo .quarantine-reconcile-button");
        if (!elButton) return;
        var listExpectedIds = (dictDetail.listRecords || []).map(
            function (dictRecord) { return dictRecord.sOperationId; });
        elButton.addEventListener("click", function () {
            _fnReconcileQuarantine(sName, listExpectedIds, dictDetail);
        });
    }

    async function _fnReconcileQuarantine(sName, listExpectedIds, dictDetail) {
        /* The same proving transaction the CLI runs: it clears the
           quarantine only when every shown record proves settled, and
           otherwise reports the refusal verbatim. On a refusal a
           container project is offered the kernel-proven escalation —
           stop the container (nothing survives that), reconcile again. */
        var elButton = document.querySelector(
            "#modalInfo .quarantine-reconcile-button");
        if (elButton) {
            elButton.disabled = true;
            elButton.textContent = "Reconciling…";
        }
        try {
            await VaibifyApi.fdictPost(
                "/api/registry/" + encodeURIComponent(sName) +
                "/reconcile",
                { listExpectedOperationIds: listExpectedIds });
        } catch (error) {
            _fnOfferQuarantineEscalation(
                sName, listExpectedIds, dictDetail, error);
            return;
        }
        _fnFinishQuarantineReconcile(sName);
    }

    function _fnFinishQuarantineReconcile(sName) {
        var elModal = document.getElementById("modalInfo");
        if (elModal) elModal.remove();
        VaibifyApp.fnShowToast(
            "Container '" + sName + "' reconciled — it is claimable " +
            "again.", "success");
        fnLoadContainers();
    }

    function _fnOfferQuarantineEscalation(
        sName, listExpectedIds, dictDetail, error
    ) {
        var elOutcome = document.querySelector(
            "#modalInfo .quarantine-reconcile-outcome");
        var elButton = document.querySelector(
            "#modalInfo .quarantine-reconcile-button");
        if (elButton) {
            elButton.disabled = false;
            elButton.textContent = "Reconcile now";
        }
        if (!elOutcome) return;
        elOutcome.style.display = "";
        elOutcome.textContent = "Refused: " +
            VaibifyUtilities.fsSanitizeErrorForUser(error.message);
        if (dictDetail.bHostProject) return;
        if (elOutcome.dataset.bEscalationOffered === "1") return;
        elOutcome.dataset.bEscalationOffered = "1";
        var elStop = document.createElement("button");
        elStop.className = "btn quarantine-stop-certify-button";
        elStop.type = "button";
        elStop.textContent = "Stop container & certify";
        elStop.title = "Stops the container — nothing survives a " +
            "stop, so the check can then prove it settled — and " +
            "reconciles again. Start the container afterwards as usual.";
        elOutcome.insertAdjacentElement("afterend", elStop);
        elStop.addEventListener("click", function () {
            _fnStopAndCertifyQuarantine(sName, listExpectedIds, elStop);
        });
    }

    async function _fnStopAndCertifyQuarantine(sName, listExpectedIds, elStop) {
        elStop.disabled = true;
        elStop.textContent = "Stopping…";
        try {
            await VaibifyApi.fdictPost(
                "/api/containers/" + encodeURIComponent(sName) + "/stop");
            elStop.textContent = "Certifying…";
            await VaibifyApi.fdictPost(
                "/api/registry/" + encodeURIComponent(sName) +
                "/reconcile",
                { listExpectedOperationIds: listExpectedIds });
        } catch (error) {
            elStop.disabled = false;
            elStop.textContent = "Stop container & certify";
            var elOutcome = document.querySelector(
                "#modalInfo .quarantine-reconcile-outcome");
            if (elOutcome) {
                elOutcome.textContent = "Refused: " +
                    VaibifyUtilities.fsSanitizeErrorForUser(error.message);
            }
            return;
        }
        _fnFinishQuarantineReconcile(sName);
    }

    function _fnBindQuarantineRemedyCopy(sRemedy) {
        /* The info modal renders plain HTML, so the button is wired
           here, after it exists in the DOM. */
        var elButton = document.querySelector(
            "#modalInfo .quarantine-copy-button");
        if (!elButton || !sRemedy) return;
        elButton.addEventListener("click", function () {
            VaibifyFileOps.fpromiseCopyText(sRemedy)
                .then(function (bCopied) {
                    elButton.textContent = bCopied
                        ? "Copied" : "Copy failed";
                    window.setTimeout(function () {
                        elButton.textContent = "Copy command";
                    }, 1500);
                });
        });
    }

    function _fsRenderQuarantineRecords(listRecords) {
        var sRows = listRecords.map(function (dictRecord) {
            var sReason = dictRecord.sNote || dictRecord.sState || "";
            var sWhen = dictRecord.sPreparedIso
                ? ' <span class="quarantine-when">(since ' +
                  VaibifyUtilities.fnEscapeHtml(dictRecord.sPreparedIso) +
                  ")</span>"
                : "";
            return (
                "<li><strong>" +
                VaibifyUtilities.fnEscapeHtml(
                    dictRecord.sKind || "operation") +
                "</strong>: " +
                VaibifyUtilities.fnEscapeHtml(sReason) + sWhen + "</li>");
        }).join("");
        return (
            "<p>Unsettled operations still holding this container:</p>" +
            "<ul class=\"quarantine-records\">" + sRows + "</ul>");
    }

    /* What the tile is and what a click on it does, in words: a dot
       alone never said that clicking a stopped tile starts it
       (researcher-reported, 2026-10-26). Each sentence states what
       fnHandleContainerClick does for that state; locked, quarantined
       and deleting tiles keep their own explanation. */
    function _fsTileStatusTooltip(dictContainer, bHost) {
        var sStatus = dictContainer.sStatus;
        if (bHost && sStatus === "missing") {
            return "Its folder is gone: " +
                (dictContainer.sDirectory || "directory unknown") +
                ". Move it back, or remove the tile with \u22ee \u2192 " +
                "Remove from list.";
        }
        if (bHost) {
            return "Ready on this machine, with no container. Click to " +
                "open it.";
        }
        if (sStatus === "running") return "Running. Click to open it.";
        if (sStatus === "stopped") {
            return "Stopped. Click to start it and open it, or use " +
                "\u22ee \u2192 Start to start it without opening.";
        }
        if (_fbImageObtained(dictContainer)) {
            return "Not built yet. Click to obtain the author's image " +
                "and start it.";
        }
        return "Not built yet. Click to build its image and start it.";
    }

    function _fsStatusDotClass(sStatus) {
        if (sStatus === "running") return "status-running";
        if (sStatus === "stopped") return "status-stopped";
        /* Host vocabulary. A host project is ready or its directory is
           gone; it is never built, started or stopped, and reusing
           "not built" for it would offer a build that cannot happen. */
        if (sStatus === "ready") return "status-host-ready";
        if (sStatus === "missing") return "status-missing";
        return "status-not-built";
    }

    function fnBindContainerTiles(elParent) {
        elParent.querySelectorAll(".container-tile").forEach(function (el) {
            var sName = el.dataset.name;
            el.querySelector(".container-tile-main").addEventListener(
                "click", function () {
                    fnHandleContainerClick(sName);
                }
            );
            _fnBindTileControls(el, sName);
        });
    }

    function _fnBindTileControls(elTile, sName) {
        var elActions = elTile.querySelector(".container-tile-actions");
        var elGear = elTile.querySelector(".container-tile-gear");
        var elMenu = elTile.querySelector(".container-tile-menu");
        var elQuarantine = elTile.querySelector(
            ".containment-chip--quarantined");
        if (elQuarantine) {
            elQuarantine.addEventListener("click", function (event) {
                /* Stop the bubble to the tile-main handler so the modal
                   opens exactly once, from the affordance the chip is. */
                event.stopPropagation();
                _fnCloseAllActionsMenus();
                _fnShowQuarantineExplanation(sName);
            });
        }
        var elNameDiffers = elTile.querySelector(
            ".containment-chip--name-differs");
        if (elNameDiffers) {
            elNameDiffers.addEventListener("click", function (event) {
                event.stopPropagation();
                _fnCloseAllActionsMenus();
                _fnShowNameDisagreement(sName, elTile);
            });
        }
        var elUnproven = elTile.querySelector(
            ".containment-chip--unproven");
        if (elUnproven) {
            elUnproven.addEventListener("click", function (event) {
                event.stopPropagation();
                _fnCloseAllActionsMenus();
                _fnShowExecWatchExplanation(sName);
            });
        }
        var elContainerizing = elTile.querySelector(
            ".containment-chip--containerizing");
        if (elContainerizing) {
            elContainerizing.addEventListener("click", function (event) {
                event.stopPropagation();
                _fnCloseAllActionsMenus();
                VaibifyAcquisitionWindow.fnWatch(sName);
            });
        }
        elActions.addEventListener("click", function (event) {
            event.stopPropagation();
            _fnToggleActionsMenu(elMenu);
        });
        /* A host tile renders no gear -- its settings are all
           container settings -- so binding one is conditional. */
        if (elGear) {
            elGear.addEventListener("click", function (event) {
                event.stopPropagation();
                _fnCloseAllActionsMenus();
                fnShowContainerSettings(sName);
            });
        }
        elMenu.querySelectorAll(".container-menu-item").forEach(
            function (elItem) {
                elItem.addEventListener("click", function (event) {
                    event.stopPropagation();
                    elMenu.style.display = "none";
                    fnHandleContainerAction(sName, elItem.dataset.action);
                });
            }
        );
    }

    function _fnCloseAllActionsMenus() {
        document.querySelectorAll(".container-tile-menu").forEach(
            function (el) { el.style.display = "none"; }
        );
    }

    function _fnToggleActionsMenu(elMenu) {
        var bVisible = elMenu.style.display !== "none";
        _fnCloseAllActionsMenus();
        elMenu.style.display = bVisible ? "none" : "";
    }

    async function fnHandleContainerClick(sName) {
        var elTile = document.querySelector(
            '.container-tile[data-name="' + sName + '"]'
        );
        if (elTile && elTile.dataset.quarantined === "true") {
            await _fnShowQuarantineExplanation(sName);
            return;
        }
        if (elTile && elTile.dataset.nameDisagreement === "true") {
            /* A start would be refused until the names agree, so the
               click opens the remedies instead of a refusal. */
            _fnShowNameDisagreement(sName, elTile);
            return;
        }
        if (elTile && elTile.dataset.locked === "true") {
            VaibifyApp.fnShowToast(
                "Container '" + sName + "': " +
                (elTile.dataset.lockedMessage ||
                 _fsLockedMessage(0)) + " " +
                _fsUnavailableRemedy(elTile.dataset.lockedMessage || ""),
                "warning");
            return;
        }
        if (elTile && elTile.dataset.mode === "host") {
            await _fnOpenHostProject(sName, elTile);
            return;
        }
        var elDot = elTile ? elTile.querySelector(".status-dot") : null;
        var bRunning = elDot && elDot.classList.contains("status-running");
        var bNotBuilt = elDot &&
            elDot.classList.contains("status-not-built");
        if (bNotBuilt) {
            if (_fbTileImageObtained(elTile)) {
                await fnAcquireImage(sName, _fbTileAllowsEmulation(elTile));
            } else {
                await fnBuildContainer(sName);
            }
            return;
        }
        if (!bRunning && !(await fbStartContainer(sName))) return;
        var bClaimed = await fbClaimContainer(sName);
        if (!bClaimed) {
            await fnLoadContainers();
            return;
        }
        var sStoredId = elTile ? elTile.dataset.containerId : "";
        var sTargetId = sStoredId ||
            await fsResolveContainerId(sName);
        if (!sTargetId) {
            VaibifyApp.fnShowToast(
                "Container '" + sName + "' is claimed, but its id is " +
                "not in the environment list yet. Refresh the list " +
                "(\u21bb) and open it again.", "warning");
            return;
        }
        _fnShowInitializingOverlay();
        var dictReadiness = await _fdictWaitForContainerReady(sTargetId);
        _fnHideInitializingOverlay();
        _fnSurfaceReadinessOutcome(dictReadiness, sTargetId, sName);
        if (!dictReadiness || !dictReadiness.bReady) {
            var sStatus = dictReadiness ? dictReadiness.sStatus : "";
            if (sStatus !== "failed" && sStatus !== "stalled") {
                VaibifyApp.fnShowToast(
                    "Container '" + sName + "' is running but did not " +
                    "report ready within two minutes. Connecting " +
                    "anyway; if the dashboard stays empty, choose " +
                    "Restart from its \u22ee menu.", "warning");
            }
        }
        fnConnectToContainer(sTargetId);
    }

    async function _fnOpenHostProject(sName, elTile) {
        /* A host project skips every step the container path takes
           before connecting: there is no image to build, nothing to
           start, and no entrypoint to become ready. It is ready when
           the directory and its config are there, and the claim is
           the only arbitration left. Falling into the container path
           would offer a build for a project that can never have one
           -- the `not built -> click -> build` trap. */
        var elDot = elTile.querySelector(".status-dot");
        if (elDot && elDot.classList.contains("status-missing")) {
            var elNote = elTile.querySelector(".container-tile-note");
            VaibifyApp.fnShowToast(
                "Project '" + sName + "' is not on disk any more" +
                (elNote ? ": " + elNote.textContent : "") +
                ". Restore the directory and its vaibify.yml, or " +
                "remove the project from the list.", "error");
            return;
        }
        var bClaimed = await fbClaimContainer(sName);
        if (!bClaimed) {
            await fnLoadContainers();
            return;
        }
        /* The warning comes AFTER the claim: arbitration has to run
           first, or a researcher reads and accepts a disclosure about
           a project another session is already holding. */
        if (elTile.dataset.warningAcknowledged !== "true") {
            _fnWarnBeforeEnteringHostProject(sName, elTile);
            return;
        }
        /* The resource id of a host project is its registry name. */
        fnConnectToContainer(elTile.dataset.containerId || sName);
    }

    var _S_HOST_WARNING_TITLE =
        "⚠ You are working directly on your host machine.";

    var _S_HOST_WARNING_BODY =
        "Changes are not contained in a Docker environment. Pipeline " +
        "commands and any AI agent you run here execute with your " +
        "full user authority: your files, your network, your stored " +
        "credentials, and vaibify's own state on this machine.\n\n" +
        "Vaibify cannot prove that finished runs left nothing behind, " +
        "cannot reach reproducibility Level 3, and cannot provide " +
        "Supervised attribution for this project.\n\n" +
        "For contained, attestable work, create a containerized " +
        "project.";

    function _fnWarnBeforeEnteringHostProject(sName, elTile) {
        VaibifyModals.fnShowConfirmModal(
            _S_HOST_WARNING_TITLE, _S_HOST_WARNING_BODY,
            function (bDoNotWarnAgain) {
                _fnEnterHostProject(sName, elTile, bDoNotWarnAgain);
            },
            {
                sCheckboxLabel:
                    "Don't warn me again for this project",
                sCancelLabel: "Go back",
                sConfirmLabel: "I understand, continue",
                /* Going back must give the project up. The claim
                   already succeeded, so without this the project
                   stays held by a tab that never opened it and the
                   picker renders it as somebody else's. */
                fnOnCancel: async function () {
                    await fnReleaseClaim(sName);
                    await fnLoadContainers();
                },
            }
        );
    }

    async function _fnEnterHostProject(sName, elTile, bDoNotWarnAgain) {
        if (bDoNotWarnAgain) {
            await _fnRecordHostWarningAcknowledged(elTile);
        }
        fnConnectToContainer(elTile.dataset.containerId || sName);
    }

    async function _fnRecordHostWarningAcknowledged(elTile) {
        /* Keyed by the project DIRECTORY, never the display name: a
           reused name must not suppress the warning for a different
           directory. The backend canonicalises it. */
        var sDirectory = elTile.dataset.directory || "";
        if (!sDirectory) return;
        try {
            await VaibifyApi.fdictPut(
                "/api/preferences/host-warning-acknowledged",
                { sProjectDirectory: sDirectory }
            );
        } catch (error) {
            /* A preference that failed to save is a nuisance, not a
               reason to refuse entry -- the warning simply shows
               again next time, which is the safe direction. */
            VaibifyApp.fnShowToast(
                "Could not save the preference; the warning will " +
                "show again next time.", "warning");
        }
    }

    async function fdictClaimContainer(sName) {
        /* Any re-claim lease rides the X-Vaibify-Lease header the
           authenticated-fetch wrapper attaches, never a query param.
           Says what happened and shows nothing: the recovery that
           claims on the researcher's behalf and the click that claims
           at their request report a refusal differently. */
        try {
            var dictResult = await VaibifyApi.fdictPost(
                "/api/registry/" + encodeURIComponent(sName) +
                "/claim", {});
            VaibifyApp.fnRecordClaimedLease(sName, dictResult.sLeaseId);
            return {bClaimed: true, error: null};
        } catch (error) {
            return {bClaimed: false, error: error};
        }
    }

    async function fbClaimContainer(sName) {
        var dictOutcome = await fdictClaimContainer(sName);
        if (!dictOutcome.bClaimed) {
            _fnReportClaimRefusal(sName, dictOutcome.error);
        }
        return dictOutcome.bClaimed;
    }

    async function fsRecoverLostClaim(
        sName, iViewGeneration, bFailedRequestWasConnect
    ) {
        /* The recovery VaibifyApi runs when the hub says a claim lapsed:
           claim again, and when a project is open on the dashboard
           connect it again, which is what hands the container's agent
           the fresh token the new claim minted. A refusal is reported
           in the claim route's own sentence, which names who holds the
           project. A failed request that WAS a connect skips the
           reconnect: its retry is the connect. A recovery whose
           reconnect failed is INCOMPLETE, not recovered: the claim
           stands but the agent still holds the retired token, so the
           original request is not retried as though all were well. */
        var dictClaim = await fdictClaimContainer(sName);
        if (!dictClaim.bClaimed) {
            _fnReportClaimRefusal(sName, dictClaim.error);
            return VaibifyApi.S_CLAIM_RECOVERY_REFUSED;
        }
        if (!VaibifyApp.fbClaimRecoveryIsAllowed()) {
            await _fnGiveBackAClaimTakenTooLate(sName);
            return VaibifyApi.S_CLAIM_RECOVERY_ABANDONED;
        }
        if (!bFailedRequestWasConnect && !await VaibifyWorkflowManager
                .fbReconnectOpenWorkflow(iViewGeneration)) {
            return VaibifyApi.S_CLAIM_RECOVERY_INCOMPLETE;
        }
        if (VaibifyApp.fiGetViewGeneration() !== iViewGeneration) {
            return VaibifyApi.S_CLAIM_RECOVERY_ABANDONED;
        }
        return VaibifyApi.S_CLAIM_RECOVERY_RECOVERED;
    }

    async function _fnGiveBackAClaimTakenTooLate(sName) {
        /* A claim request already on the wire cannot be recalled: the
           researcher left (or began giving the claim up) while it was
           in flight, and it landed anyway. Taking it was the page's
           doing, so giving it back is too. */
        await fnReleaseClaim(sName);
    }

    VaibifyApi.fnRegisterClaimRecovery(fsRecoverLostClaim);

    function _fsHeldContainerNameFromRefusal(error) {
        var dictDetail = (error && error.dictDetail) || {};
        return dictDetail.sHeldContainerName || "";
    }

    function _fbOfferReleaseOfHeldContainer(error, sName, fnRetry) {
        /* A refusal because THIS tab already holds a different container
           names the obstacle; the remedy it implies -- release that one,
           then do what was asked -- is offered here rather than left for
           the researcher to work out. Releasing drops only this tab's
           hold: the held container keeps running, and a release the
           server refuses (a run or an agent is live in it) keeps the
           lease and says so, in which case nothing is retried. */
        var sHeldName = _fsHeldContainerNameFromRefusal(error);
        if (!sHeldName || sHeldName === sName) return false;
        VaibifyModals.fnShowConfirmModal(
            "This tab already holds a container",
            "This browser tab holds '" + sHeldName + "', and a tab can " +
            "hold one container at a time. Release it to continue with '" +
            sName + "'?\n\nReleasing does not stop '" + sHeldName +
            "'; it only frees this tab to open another container.",
            async function () {
                await fnReleaseClaim(sHeldName);
                if (VaibifyApp.fsGetLeaseForContainer(sHeldName)) {
                    await fnLoadContainers();
                    return;
                }
                await fnRetry(sName);
            },
            {
                sConfirmLabel: "Release and continue",
                sCancelLabel: "Keep '" + sHeldName + "'",
            }
        );
        return true;
    }

    function _fnReportClaimRefusal(sName, error) {
        if (_fbOfferReleaseOfHeldContainer(
                error, sName, fnHandleContainerClick)) {
            return;
        }
        var dictDetail = error.dictDetail || {};
        var sReason = dictDetail.sMessage
            || (dictDetail.iLockedByPort
                ? _fsLockedMessage(dictDetail.iLockedByPort)
                : _fsLockedMessage(0));
        VaibifyApp.fnShowToast(
            "Container '" + sName + "': " + sReason + " " +
            _fsUnavailableRemedy(sReason, dictDetail.bBusy), "warning");
    }

    async function fdictReleaseClaimOutcome(sName) {
        /* What the hub did with a release, in three words: "released"
           (this tab no longer holds it), "retained" (the hub refused
           and the claim is still ours -- a run or an agent is live) or
           "uncertain" (the hub did not say, or its answer was lost).
           bServerAnswered tells an answer that did not settle the
           question apart from no answer at all. */
        try {
            var dictResult = await VaibifyApi.fdictPost(
                "/api/registry/" + encodeURIComponent(sName) +
                "/release", {});
            if (dictResult && dictResult.bReleased === true) {
                return {sOutcome: "released", sMessage: "",
                        bServerAnswered: true};
            }
            return {sOutcome: "uncertain",
                    sMessage: (dictResult && dictResult.sMessage) || "",
                    bServerAnswered: true};
        } catch (error) {
            return _fdictReleaseOutcomeFromError(error);
        }
    }

    function _fdictReleaseOutcomeFromError(error) {
        var iStatus = (error && error.iStatus) || 0;
        var dictDetail = (error && error.dictDetail) || {};
        if (iStatus === 409) {
            return {sOutcome: "retained",
                    sMessage: dictDetail.sMessage || error.message,
                    bServerAnswered: true};
        }
        if (!iStatus || iStatus >= 500) {
            return {sOutcome: "uncertain", sMessage: "",
                    bServerAnswered: false};
        }
        /* A definite 4xx means the lease is already worthless. */
        return {sOutcome: "released", sMessage: "",
                bServerAnswered: true};
    }

    async function fnReleaseClaim(sName) {
        if (!sName) return;
        /* No lease for this name means this tab cannot release it --
           the server refuses a lease-less release -- and firing the
           doomed request anyway races its fnForgetLease below against
           a claim this tab may be making on ANOTHER name (the
           promotion re-entry hit exactly that: the stray release's
           completion wiped the freshly claimed lease). */
        if (!VaibifyApp.fsGetLeaseForContainer(sName)) return;
        var dictOutcome = await fdictReleaseClaimOutcome(sName);
        /* A RETAINED release leaves the container ours (a run is live,
           or an agent is working in it): dropping the lease would leave
           this tab unable to act on a container it still owns, and the
           picker would render it as somebody else's. Say so and keep
           it. An UNANSWERED release does not say whether it committed,
           so only a CONFIRMED outcome may drop the lease and the grace
           reaper is the backstop. */
        if (dictOutcome.sOutcome === "retained") {
            VaibifyApp.fnShowToast(dictOutcome.sMessage, "warning");
            return;
        }
        if (!dictOutcome.bServerAnswered) {
            VaibifyApp.fnShowToast(
                "Could not confirm the release of '" + sName +
                "'. Keeping this session's claim -- retry, or let " +
                "it time out.", "warning");
            return;
        }
        VaibifyApp.fnForgetLease();
    }

    async function fnHandleContainerAction(sName, sAction) {
        if (sAction === "start") await fbStartContainer(sName);
        else if (sAction === "cancel-start")
            await fnCancelStartContainer(sName);
        else if (sAction === "stop") await fnStopContainer(sName);
        else if (sAction === "release") await fnReleaseHeldContainer(sName);
        else if (sAction === "restart") await fnRestartContainer(sName);
        else if (sAction === "rebuild") await fnRebuildContainer(sName);
        else if (sAction === "reobtain") await fnReobtainPinnedImage(sName);
        else if (sAction === "switch-to-building")
            await fnSwitchToBuilding(sName);
        else if (sAction === "switch-to-pinned-image")
            await fnSwitchToPinnedImage(sName);
        else if (sAction === "force-rebuild")
            await fnForceRebuildContainer(sName);
        else if (sAction === "switch-to-rebuilt-image")
            _fnConfirmSwitchToLeftover(sName);
        else if (sAction === "update-tools") _fnConfirmUpdateTools(sName);
        else if (sAction === "convert") _fnStartConversion(sName);
        else if (sAction === "remove") await fnRemoveContainer(sName);
        else if (sAction === "rename") fnRenameEnvironment(sName);
        else if (sAction === "rename-disabled") {
            VaibifyApp.fnShowToast(
                "Stop '" + sName + "' to rename it.", "info");
        }
        else if (sAction === "delete-environment")
            fnDeleteEnvironment(sName);
        else VaibifyApp.fnShowToast(
            "'" + sAction + "' is not an action this page knows. " +
            "Reload the page and try again.", "warning");
    }

    function _fnStartConversion(sName) {
        /* The convert wizard needs the project's directory too. It is
           read from the tile by name-equality rather than an attribute
           selector, so a host name carrying a space cannot break the
           lookup.

           This door containerizes, in BOTH host states (2026-09-04
           ruling). It used to hand a sandbox the destination choice --
           host Project or container -- so a researcher who had just
           clicked "Containerize Environment" was asked whether they meant
           it, with one card offering to keep the project exactly where
           it already was. Promotion to a host Project did not go away:
           it lives on the Files panel's own "Convert to Project" bar,
           which is shown for a sandbox and calls this same wizard
           WITHOUT this argument, so it still opens the choice. One
           door, one outcome. */
        var elTile = _felTileByName(sName);
        var sDirectory = elTile ? (elTile.dataset.directory || "") : "";
        VaibifyWorkflowManager.fnOpenConvertWizard(
            sName, sDirectory, false);
    }

    function _felTileByName(sName) {
        var listTiles = document.querySelectorAll(".container-tile");
        for (var i = 0; i < listTiles.length; i++) {
            if (listTiles[i].dataset.name === sName) return listTiles[i];
        }
        return null;
    }

    async function fnShowContainerSettings(sName, sFocusFieldId) {
        try {
            var dictSettings = await VaibifyApi.fdictGet(
                "/api/containers/" + encodeURIComponent(sName)
                + "/settings"
            );
            fnShowContainerSettingsModal(sName, dictSettings);
            var elFocus = sFocusFieldId
                ? document.getElementById(sFocusFieldId) : null;
            if (elFocus) elFocus.focus();
        } catch (error) {
            VaibifyDiagnosis.fnReportFailureFromError(error);
        }
    }

    function fnShowContainerSettingsModal(sName, dictSettings) {
        var elExisting = document.getElementById("modalSettings");
        if (elExisting) elExisting.remove();
        var elModal = document.createElement("div");
        elModal.id = "modalSettings";
        elModal.className = "modal-overlay";
        elModal.style.display = "flex";
        elModal.innerHTML =
            '<div class="modal">' +
            '<h2>Settings for ' +
            VaibifyUtilities.fnEscapeHtml(sName) + '</h2>' +
            '<p class="settings-intro">Configure how this ' +
            'container behaves while running. Most changes take ' +
            'effect the next time the container starts; a raised ' +
            'memory limit or a changed CPU limit applies at once, ' +
            'and saving says which.</p>' +
            '<div class="settings-option">' +
            '<label class="settings-option-row">' +
            '<input type="checkbox" id="settingNeverSleep"' +
            (dictSettings.bNeverSleep ? " checked" : "") + '>' +
            '<span class="settings-option-label">' +
            'Keep host awake while running</span></label>' +
            '<p class="settings-option-help">' +
            'On macOS, long simulations can be interrupted ' +
            'when the laptop sleeps. Enabling this runs ' +
            '<code>caffeinate</code> on the host for as long ' +
            'as this container is running, preventing sleep. ' +
            'Has no effect on Linux.</p>' +
            '</div>' +
            _fsRenderNetworkModeSetting(dictSettings) +
            _fsRenderX11Setting(dictSettings) +
            _fsRenderResourceLimitSettings(dictSettings) +
            _fsRenderImageTrustSetting(dictSettings) +
            '<div class="modal-actions">' +
            '<button class="btn" id="btnSettingsCancel">Cancel</button>' +
            '<button class="btn btn-primary" ' +
            'id="btnSettingsSave">Save</button>' +
            '</div></div>';
        document.body.appendChild(elModal);
        document.getElementById("btnSettingsCancel").addEventListener(
            "click", function () { elModal.remove(); });
        _fnBindImageTrustSetting(sName, elModal);
        _fnBindOpenModeQuestion();
        document.getElementById("btnSettingsSave").addEventListener(
            "click", async function () {
                if (_bOpenModeQuestionPending) return;
                var bNeverSleep = document.getElementById(
                    "settingNeverSleep").checked;
                var bX11Forwarding = document.getElementById(
                    "settingX11Forwarding").checked;
                /* The placeholder of an unstated file has no value;
                   null leaves the mode as it is, so the other settings
                   still save. */
                var sNetworkMode = document.getElementById(
                    "settingNetworkMode").value || null;
                var iCpuLimit = _fiParsePositiveNumber(
                    "settingCpuLimit", true);
                var fMemoryLimitGigabytes = _fiParsePositiveNumber(
                    "settingMemoryLimit", false);
                elModal.remove();
                await fnSaveContainerSettings(sName, {
                    bNeverSleep: bNeverSleep,
                    bX11Forwarding: bX11Forwarding,
                    sNetworkMode: sNetworkMode,
                    iCpuLimit: iCpuLimit,
                    fMemoryLimitGigabytes: fMemoryLimitGigabytes,
                });
            });
    }

    var _bOpenModeQuestionPending = false;

    function _fnBindOpenModeQuestion() {
        /* Choosing open in the settings dialog asks first; Cancel puts
           the select back, and Save does not submit while the question
           is open. The save itself records the approval (ruling D2). */
        var elMode = document.getElementById("settingNetworkMode");
        if (!elMode) return;
        var sSettledMode = elMode.value;
        elMode.addEventListener("change", function () {
            if (elMode.value !== "open" || sSettledMode === "open") {
                sSettledMode = elMode.value;
                return;
            }
            _bOpenModeQuestionPending = true;
            VaibifyModals.fnConfirmOpenNetworkMode(function () {
                _bOpenModeQuestionPending = false;
                sSettledMode = "open";
            }, function () {
                _bOpenModeQuestionPending = false;
                elMode.value = sSettledMode;
            });
        });
    }

    function _fsNetworkModeOf(dictSettings) {
        /* "" is a file that names no mode (ruling D1): not open, not
           sealed, and no container can be created until one is
           written. The old boolean's true still means isolated. */
        if (dictSettings.sNetworkMode) return dictSettings.sNetworkMode;
        return dictSettings.bNetworkIsolation === true ? "isolated" : "";
    }

    function _fsRenderNetworkModeSetting(dictSettings) {
        var sMode = _fsNetworkModeOf(dictSettings);
        var bX11 = dictSettings.bX11Forwarding === true;
        var listModes = [
            ["web", "Web (the public internet, but not this computer or " +
                "your network)"],
            ["allowlist", "Allowlist (agents' services, GitHub, package " +
                "indexes, hosts you allow)"],
            ["open", "Open (the whole network, including this computer)"],
            ["isolated", "Isolated (no network)"],
        ];
        var sPlaceholder = sMode === ""
            ? '<option value="" disabled selected>Choose a network ' +
              'mode</option>' : "";
        var listAllowed = dictSettings.listAllowedHosts || [];
        return '<div class="settings-option">' +
            '<label class="settings-option-row">' +
            '<span class="settings-option-label">Network mode</span> ' +
            '<select id="settingNetworkMode"' + (bX11 ? " disabled" : "") +
            '>' + sPlaceholder + listModes.map(function (tMode) {
                return '<option value="' + tMode[0] + '"' +
                    (tMode[0] === sMode ? " selected" : "") + '>' +
                    VaibifyUtilities.fnEscapeHtml(tMode[1]) + '</option>';
            }).join("") + '</select></label>' +
            '<p class="settings-option-help">What the container may ' +
            'reach. It takes effect when the container is created ' +
            'again.' + (sMode === "" ? ' No mode is written; the ' +
            'container cannot be created until one is chosen.' : '') +
            (bX11 ? ' Locked to open while X11 display ' +
            'forwarding is on.' : '') +
            _fsReachApprovalNote(dictSettings.dictReachApproval) +
            (listAllowed.length ? ' Hosts you allowed: ' +
                VaibifyUtilities.fnEscapeHtml(listAllowed.join(", ")) + '.'
                : '') + '</p></div>';
    }

    function _fsReachApprovalNote(dictReachApproval) {
        /* The host-held record that the file's reach-widening settings
           were approved, by its date; no record means none is needed
           or none was given, and the start asks when it matters. */
        if (!dictReachApproval || !dictReachApproval.sRecordedIso) return "";
        return ' <span id="settingReachApproval">Settings that widen ' +
            'what the container reaches were approved on this computer ' +
            'on ' + VaibifyUtilities.fnEscapeHtml(
                String(dictReachApproval.sRecordedIso).slice(0, 10)) +
            '.</span>';
    }

    function _fsRenderX11Setting(dictSettings) {
        var bSealed = _fsNetworkModeOf(dictSettings) !== "open";
        return '<div class="settings-option">' +
            '<label class="settings-option-row">' +
            '<input type="checkbox" id="settingX11Forwarding"' +
            (dictSettings.bX11Forwarding ? " checked" : "") +
            (bSealed ? " disabled" : "") + '>' +
            '<span class="settings-option-label">' +
            'X11 display forwarding</span></label>' +
            '<p class="settings-option-help">' +
            'Lets graphical programs in the container open windows ' +
            'on your screen. A connected program can draw on it, so ' +
            'this is off by default. It takes effect when the ' +
            'container is created again.' +
            (bSealed ? ' Unavailable while the network mode is not open.' : '') +
            '</p></div>';
    }

    function _fsRenderImageTrustSetting(dictSettings) {
        if (!dictSettings.bImageObtained && !dictSettings.dictImageTrust) {
            return "";
        }
        return '<div class="settings-option">' +
            '<div class="settings-option-row">' +
            '<span class="settings-option-label" id="settingImageTrust">' +
            VaibifyUtilities.fnEscapeHtml(
                VaibifyImageTrust.fsBadgeText(dictSettings.dictImageTrust)) +
            '</span> <button class="btn" id="btnSettingsImageTrust">' +
            'Change\u2026</button></div>' +
            '<p class="settings-option-help">How this image, which vaibify ' +
            'did not build, may run. A change takes effect when the ' +
            'container is recreated, which asks first.</p></div>';
    }

    function _fnBindImageTrustSetting(sName, elModal) {
        var elButton = document.getElementById("btnSettingsImageTrust");
        if (!elButton) return;
        elButton.addEventListener("click", async function () {
            try {
                var dictPrompt = await VaibifyApi.fdictGet(
                    "/api/registry/" + encodeURIComponent(sName) +
                    "/image-trust");
                elModal.remove();
                VaibifyImageTrust.fnPromptForImageTrust(sName, dictPrompt, {
                    fnOnConfirmed: function () {
                        _fnApplyImageTrustChange(sName);
                    },
                });
            } catch (error) {
                VaibifyDiagnosis.fnReportFailureFromError(error);
            }
        });
    }

    function _fnApplyImageTrustChange(sName) {
        /* The answer governs how the container is CREATED, so a running
           container keeps its old posture until it is recreated; that
           asks first. A stopped one simply uses the answer next time. */
        var elDot = document.querySelector(
            '.container-tile[data-name="' + CSS.escape(sName) +
            '"] .status-dot');
        if (elDot && elDot.classList.contains("status-running")) {
            fnRestartContainer(sName);
            return;
        }
        VaibifyApp.fnShowToast(
            "Saved. It applies the next time '" + sName +
            "' is created.", "success");
        fnLoadContainers();
    }

    function _fsRenderResourceLimitSettings(dictSettings) {
        var sCpuValue = dictSettings.iCpuLimit > 0
            ? String(dictSettings.iCpuLimit) : "";
        var sMemoryValue = dictSettings.fMemoryLimitGigabytes > 0
            ? String(dictSettings.fMemoryLimitGigabytes) : "";
        return '<div class="settings-option">' +
            '<div class="settings-option-row">' +
            '<input type="number" id="settingCpuLimit" min="1" ' +
            'step="1" placeholder="all cores − 1" value="' +
            sCpuValue + '" class="settings-number-input">' +
            '<span class="settings-option-label">' +
            'CPU core limit</span></div>' +
            '<div class="settings-option-row">' +
            '<input type="number" id="settingMemoryLimit" ' +
            'min="0.25" step="0.25" placeholder="unlimited" ' +
            'value="' + sMemoryValue +
            '" class="settings-number-input">' +
            '<span class="settings-option-label">' +
            'Memory limit (GB)</span></div>' +
            '<p class="settings-option-help">' +
            VaibifyUtilities.S_RESOURCE_LIMIT_HELP + '</p>' +
            '</div>';
    }

    function _fiParsePositiveNumber(sId, bInteger) {
        /* Blank, zero, or unparsable all mean "no limit" (0). */
        var elInput = document.getElementById(sId);
        if (!elInput) return 0;
        var fParsed = bInteger
            ? parseInt(elInput.value, 10)
            : parseFloat(elInput.value);
        return (isNaN(fParsed) || fParsed <= 0) ? 0 : fParsed;
    }

    async function fnSaveContainerSettings(sName, dictSettings) {
        try {
            var dictSaved = await VaibifyApi.fdictPost(
                "/api/containers/" + encodeURIComponent(sName)
                + "/settings",
                dictSettings
            );
            VaibifyApp.fnShowToast(
                _fsDescribeSavedSettings(dictSaved || {}), "success");
            var listAdvisories = (dictSaved || {}).listResourceAdvisories || [];
            if (listAdvisories.length) {
                VaibifyApp.fnShowToast(listAdvisories.join(" "), "warning");
            }
        } catch (error) {
            VaibifyDiagnosis.fnReportFailureFromError(error);
        }
    }

    function _fsDescribeSavedSettings(dictSaved) {
        /* Each changed limit carries the server's own sentence saying
           what will happen to it; only the other settings, which have
           no per-field outcome, fall back to the Restart reminder. */
        var listSentences = (dictSaved.listLimitOutcomes || []).map(
            function (dictOutcome) { return dictOutcome.sSentence; });
        if (listSentences.length === 0 && dictSaved.bRestartRequired) {
            listSentences.push("Use Restart to apply.");
        }
        return ["Settings saved."].concat(listSentences).join(" ");
    }

    var _iBuildProgressTimer = null;

    function _fnRenderBuildProgress(dictProgress) {
        var elTail = document.getElementById("buildProgressTail");
        if (!elTail) return;
        var saLines = dictProgress.saTailLines || [];
        if (!saLines.length) return;
        elTail.style.display = "block";
        elTail.textContent = saLines.join("\n");
        elTail.scrollTop = elTail.scrollHeight;
    }

    function _fnStartBuildProgressPoll(sName) {
        _fnStopBuildProgressPoll();
        _iBuildProgressTimer = setInterval(async function () {
            try {
                _fnRenderBuildProgress(await _fdictFetchBuildProgress(
                    sName));
            } catch (error) {
                // A transient poll failure must not disturb the build;
                // the blocking POST owns success/failure reporting.
            }
        }, 1500);
    }

    function _fnStopBuildProgressPoll() {
        if (_iBuildProgressTimer !== null) {
            clearInterval(_iBuildProgressTimer);
            _iBuildProgressTimer = null;
        }
    }

    function _fdictFetchBuildProgress(sName) {
        return VaibifyApi.fdictGet(
            "/api/containers/" + encodeURIComponent(sName)
            + "/build/progress");
    }

    function _fnResetBuildProgressTail() {
        var elTail = document.getElementById("buildProgressTail");
        if (!elTail) return;
        elTail.textContent = "";
        elTail.style.display = "none";
    }

    function _fnShowBuildProgressPanel(sName, sMessage) {
        /* A panel docked beside the dashboard, never a window over it:
           a build can take an hour, and the researcher keeps working
           (gap 9). The live tail and the toasts carry the news. */
        var elPanel = document.getElementById("modalBuildProgress");
        var elMessage = document.getElementById("buildProgressMessage");
        if (elMessage && sMessage) elMessage.textContent = sMessage;
        _fnResetBuildProgressTail();
        elPanel.style.display = "flex";
        _fnStartBuildProgressPoll(sName);
    }

    function _fnHideBuildProgressPanel() {
        _fnStopBuildProgressPoll();
        document.getElementById("modalBuildProgress").style.display = "none";
        var elMessage = document.getElementById("buildProgressMessage");
        if (elMessage && _sProgressMessageBuilding !== null) {
            elMessage.textContent = _sProgressMessageBuilding;
        }
    }

    /* Two ways to stop owning a long-running server job, one
       behaviour. A 409 means another tab started it; a network error
       means THIS tab's request was abandoned in flight. The POST is
       held open for the whole job -- minutes for a first image -- and
       a browser abandons a request left open that long on its own. */
    var _S_BUILD_ALREADY_RUNNING =
        "A build for this project is already running; " +
        "attaching to its progress.";
    var _S_BUILD_LOST_THE_REQUEST =
        "The connection to the build dropped, but the build is " +
        "still running; attaching to its progress.";
    var _S_OBTAIN_ALREADY_RUNNING =
        "This project's image is already being obtained; " +
        "attaching to its progress.";
    var _S_OBTAIN_LOST_THE_REQUEST =
        "The connection dropped, but the image is still being " +
        "obtained; attaching to its progress.";

    async function fnBuildContainer(sName, bNoCache) {
        VaibifyApp.fnShowToast(
            "Building the image for '" + sName + "'. The container " +
            "starts when the build finishes.", "info");
        /* Returns whether the container is now BUILT AND RUNNING. It
           reports its own failures, so a caller has nothing to add --
           but a caller with follow-on work needs to know not to
           attempt it. Without this, a failed build was followed by an
           attempt to copy files into a container that did not exist,
           and the researcher was told their files were not copied
           because it was "not reporting as running yet" -- true, and
           useless, when the real answer was three lines up in the
           build log (live report, 2026-08-21). */
        var bBuiltAndRunning = false;
        var fnRetry = function () { fnBuildContainer(sName, bNoCache); };
        _fnRememberProgressMessage();
        _fnShowBuildProgressPanel(sName, "");
        try {
            var sUrl = "/api/containers/" +
                encodeURIComponent(sName) + "/build";
            if (bNoCache) sUrl += "?bNoCache=true";
            await VaibifyApi.fdictPostRaw(sUrl);
            VaibifyApp.fnShowToast("Build complete", "success");
            await fbStartContainer(sName);
            bBuiltAndRunning = true;
        } catch (error) {
            /* A DROPPED CONNECTION IS NOT A FAILED BUILD. The
               docker build outlives the request that started it,
               which is why the progress endpoint exists; so a
               network drop attaches to it exactly as a 409 does. A
               truly dead server still reports honestly -- the first
               progress poll fails and says contact was lost. */
            if (_fbRefusalNamesTheSwitch(error)) {
                _fnReportSwitchRefusal(error);
            } else if (_fbRefusalIsNotABuild(error)) {
                /* The route refused before any build started (a
                   pythonPackages name pypi.org does not know). There
                   is nothing to attach to; the sentence names the
                   fix. */
                VaibifyApp.fnShowToast(
                    VaibifyDiagnosis.fsExplainError(error), "error");
            } else if (error.iStatus === 409) {
                bBuiltAndRunning = await _fnWatchRunningBuild(
                    sName, _S_BUILD_ALREADY_RUNNING, false, fnRetry);
            } else if (error.sKind === "network") {
                bBuiltAndRunning = await _fnWatchRunningBuild(
                    sName, _S_BUILD_LOST_THE_REQUEST, false, fnRetry);
            } else {
                _fnReportBuildFailure(error, fnRetry);
            }
        } finally {
            _fnHideBuildProgressPanel();
            fnLoadContainers();
        }
        return bBuiltAndRunning;
    }

    function _fnRememberProgressMessage() {
        var elMessage = document.getElementById("buildProgressMessage");
        if (elMessage && _sProgressMessageBuilding === null) {
            _sProgressMessageBuilding = elMessage.textContent;
        }
    }

    function _fbRefusalIsNotABuild(error) {
        return Boolean(error && error.iStatus === 409 && error.dictDetail &&
            error.dictDetail.sRefusal);
    }

    function _fbRefusalNamesTheSwitch(error) {
        return Boolean(error && error.iStatus === 409 && error.dictDetail &&
            error.dictDetail.sAction === "switch-to-building");
    }

    function _fnReportSwitchRefusal(error) {
        /* A 409 that names the switch is not a running build to attach
           to: the project's image is the author's pinned one, and the
           remedy is on the Rebuild menu. Say so. */
        VaibifyApp.fnShowToast(
            VaibifyUtilities.fsSanitizeErrorForUser(
                (error.dictDetail && error.dictDetail.sMessage) ||
                error.message), "error");
    }

    function _fbTileImageObtained(elTile) {
        return Boolean(elTile && elTile.dataset.imageSource === "archive");
    }

    function _fbTileAllowsEmulation(elTile) {
        return Boolean(elTile && elTile.dataset.allowEmulation === "true");
    }

    function _felTileNamed(sName) {
        var listTiles = document.querySelectorAll(".container-tile");
        for (var i = 0; i < listTiles.length; i += 1) {
            if (listTiles[i].dataset.name === sName) return listTiles[i];
        }
        return null;
    }

    async function fnAcquireImage(sName, bAllowEmulation, bWithoutAdditions) {
        /* The twin of fnBuildContainer for a project whose image is
           the author's pinned one: same modal, same progress record,
           same follow-on start. Returns whether the container is now
           obtained AND running, for the same reason the build does.
           bWithoutAdditions is the retry an unproven baseline names:
           the server drops the added agents before obtaining. */
        var elOverlay = document.getElementById("modalBuildProgress");
        var bObtainedAndRunning = false;
        _fnResetBuildProgressTail();
        _fnWordTheProgressModalForObtaining(true);
        elOverlay.style.display = "flex";
        _fnStartBuildProgressPoll(sName);
        try {
            var sUrl = "/api/containers/" +
                encodeURIComponent(sName) + "/acquire-image" +
                "?bAllowEmulation=" + (bAllowEmulation ? "true" : "false") +
                (bWithoutAdditions ? "&bWithoutAdditions=true" : "");
            await VaibifyApi.fdictPostRaw(sUrl);
            VaibifyApp.fnShowToast(
                "Obtained the author’s pinned image", "success");
            await fbStartContainer(sName);
            bObtainedAndRunning = true;
        } catch (error) {
            var sAction = (error.dictDetail && error.dictDetail.sAction) || "";
            if (error.iStatus === 409 && !sAction) {
                bObtainedAndRunning = await _fnWatchRunningBuild(
                    sName, _S_OBTAIN_ALREADY_RUNNING, true);
            } else if (error.sKind === "network") {
                bObtainedAndRunning = await _fnWatchRunningBuild(
                    sName, _S_OBTAIN_LOST_THE_REQUEST, true);
            } else if (sAction === "reobtain-without-additions") {
                _fnOfferReobtainWithoutAdditions(sName, bAllowEmulation, error);
            } else {
                _fnReportAcquisitionFailure(error, sName);
            }
        } finally {
            _fnStopBuildProgressPoll();
            elOverlay.style.display = "none";
            _fnWordTheProgressModalForObtaining(false);
            fnLoadContainers();
        }
        return bObtainedAndRunning;
    }

    var _S_PROGRESS_TITLE_BUILDING = "Building Container";
    var _S_PROGRESS_TITLE_OBTAINING = "Obtaining the author’s environment";
    var _S_PROGRESS_MESSAGE_OBTAINING =
        "Downloading the author’s image, then adding the agents you " +
        "chose. Live output appears below.";
    var _sProgressMessageBuilding = null;

    function _fnWordTheProgressModalForObtaining(bObtaining) {
        /* The modal was built for docker build; an acquisition shares
           its record and its tail but is not a build, and said so only
           in the heading (2026-10-13). The building words are kept and
           restored, so the build path reads as it always did. */
        var elModal = document.getElementById("modalBuildProgress");
        var elTitle = elModal ? elModal.querySelector("h2") : null;
        var elMessage = document.getElementById("buildProgressMessage");
        if (!elTitle || !elMessage) return;
        if (_sProgressMessageBuilding === null) {
            _sProgressMessageBuilding = elMessage.textContent;
        }
        elTitle.textContent = bObtaining
            ? _S_PROGRESS_TITLE_OBTAINING : _S_PROGRESS_TITLE_BUILDING;
        elMessage.textContent = bObtaining
            ? _S_PROGRESS_MESSAGE_OBTAINING : _sProgressMessageBuilding;
    }

    function _fnReportAcquisitionFailure(error, sName) {
        /* A failed acquisition is a window that stays until dismissed,
           never a toast: the sentence the server wrote, the lines
           Docker said when there are any, and the diagnosis. */
        var sTail = (error.dictDetail && error.dictDetail.sStderrTail) || "";
        _fnShowBuildFailureModal(
            VaibifyDiagnosis.fsExplainError(error), sTail,
            "Obtaining the author’s environment for '" + sName + "' failed");
    }

    function _fnOfferReobtainWithoutAdditions(sName, bAllowEmulation, error) {
        /* The refusal's own recovery, offered rather than only named:
           the obtained image cannot prove which agents it holds, so
           nothing can be stacked on it, but it can run as the author
           pinned it. Confirming retries with the additions dropped. */
        var sReason = (error.dictDetail && error.dictDetail.sError) ||
            error.message || "";
        VaibifyApp.fnShowConfirmModal(
            "Re-obtain without the added agents?",
            "The pinned image cannot prove which agents it already " +
            "holds, so the agents this project adds cannot be stacked " +
            "on it. It can still run exactly as the author pinned it. " +
            "Re-obtain it without the added agents?",
            async function () {
                await fnAcquireImage(sName, bAllowEmulation, true);
            },
            {
                sDetails: VaibifyUtilities.fsSanitizeErrorForUser(sReason),
                sConfirmLabel: "Re-obtain without added agents",
            }
        );
    }

    async function fnReobtainPinnedImage(sName) {
        var bAllowEmulation = _fbTileAllowsEmulation(_felTileNamed(sName));
        VaibifyApp.fnShowConfirmModal(
            "Re-obtain the pinned image",
            "Stop the container, obtain the author’s pinned image " +
            "again through the published chain (registry, then the " +
            "archived deposit, then a copy on this daemon), stack the " +
            "agents this project adds, and start a fresh container.",
            async function () {
                VaibifyTerminal.fnCloseAll();
                if (!(await _fbStoppedBefore(sName, "Re-obtaining the pinned image"))) return;
                await fnAcquireImage(sName, bAllowEmulation, false);
            },
            _fdictAskWhatRecreateDiscards(sName, {
                sDetails: "The image the author pinned is what every " +
                    "verification grades. Re-obtaining it repairs a " +
                    "tag that moved or an image that was pruned.",
            })
        );
    }

    async function fnSwitchToBuilding(sName) {
        VaibifyApp.fnShowConfirmModal(
            "Switch to building from the Dockerfile",
            "This project runs the author’s pinned image. Switching " +
            "builds an image of your own from the Dockerfile instead: " +
            "it will carry a different digest, so it cannot reproduce " +
            "the author’s bytes, and the origin record is cleared.",
            async function () {
                /* The stop comes FIRST, and a failed one ends it here:
                   the switch clears the registry entry and the origin
                   record, which must not happen under a container
                   that is still running the author's image. The
                   server refuses the switch while the container
                   exists, whatever this page believes. */
                VaibifyTerminal.fnCloseAll();
                if (!(await _fbStoppedBefore(sName, "Switching to building"))) return;
                try {
                    await VaibifyApi.fdictPost(
                        "/api/containers/" + encodeURIComponent(sName) +
                        "/switch-to-building", {});
                } catch (error) {
                    VaibifyApp.fnShowToast(
                        VaibifyUtilities.fsSanitizeErrorForUser(
                            error.message), "error");
                    return;
                }
                await fnBuildContainer(sName, false);
            },
            _fdictAskWhatRecreateDiscards(sName, {
                sDetails: "Use this when you want your own " +
                    "environment rather than the author’s. To keep " +
                    "the author’s, choose Re-obtain the pinned image.",
                sCommand: "vaibify stop && vaibify build && vaibify start",
            })
        );
    }

    async function fnSwitchToPinnedImage(sName) {
        /* The way forward from a built image. The pinned-environment
           answer is fetched on the click, not on render, because the
           listing must never wait on it and the emulation question
           needs the daemon's architecture at the moment of asking. */
        var dictPinned = await _fdictPinnedEnvironmentOrNull(sName);
        var dictDaemon = (dictPinned && dictPinned.dictDaemon) || {};
        var bOfferEmulation = dictDaemon.bReachable === true &&
            dictDaemon.bArchitectureMatches !== true;
        var sDetails = "Use this when you want the bytes the author " +
            "published, which only the author’s image can reproduce. " +
            "The build’s digest differs from the pin by construction." +
            (bOfferEmulation
                ? " The pinned image was built for another processor " +
                  "architecture; obtaining it here runs it under " +
                  "emulation, which is slow and is recorded as such."
                : "");
        VaibifyApp.fnShowConfirmModal(
            "Switch to the author’s pinned image",
            "This project runs an image built from the Dockerfile. " +
            "Switching stops the container, restores the author’s " +
            "environment fields in vaibify.yml from the committed copy, " +
            "obtains the image the envelope pins (registry, then the " +
            "archived deposit, then a copy on this daemon), and starts " +
            "a fresh container from it." +
            (bOfferEmulation ? "\n\nAllow emulation?" : ""),
            async function () {
                /* Stop first; a failed stop ends the transition here,
                   and the server refuses the switch while the
                   container exists whatever this page believes. */
                VaibifyTerminal.fnCloseAll();
                var bStopped = await fnStopContainer(sName);
                if (!bStopped) return;
                var sUrl = "/api/containers/" + encodeURIComponent(sName) +
                    "/switch-to-pinned-image?bAllowEmulation=" +
                    (bOfferEmulation ? "true" : "false");
                try {
                    await VaibifyApi.fdictPostRaw(sUrl);
                } catch (error) {
                    _fnReportBuildFailure(error);
                    return;
                }
                await fnAcquireImage(sName, bOfferEmulation, false);
            },
            _fdictAskWhatRecreateDiscards(sName, {
                sDetails: sDetails,
                sConfirmLabel: bOfferEmulation
                    ? "Switch and allow emulation" : "Switch",
            })
        );
    }

    async function _fdictPinnedEnvironmentOrNull(sName) {
        try {
            return await VaibifyApi.fdictGet(
                "/api/registry/" + encodeURIComponent(sName) +
                "/pinned-environment");
        } catch (error) {
            return null;
        }
    }

    async function _fdictAwaitBuildEnd(sName) {
        /* Poll the record until the job ends; null when contact is
           lost, which is said rather than read as a failure. */
        var dictProgress;
        while (true) {
            try {
                dictProgress = await _fdictFetchBuildProgress(sName);
            } catch (error) {
                VaibifyApp.fnShowToast(
                    "Lost contact with the running build; refresh " +
                    "to check its status.", "error");
                return null;
            }
            _fnRenderBuildProgress(dictProgress);
            if (!dictProgress.bLive) return dictProgress;
            await new Promise(function (fnResolve) {
                setTimeout(fnResolve, 1500);
            });
        }
    }

    async function _fnWatchRunningBuild(sName, sReason, bObtaining, fnRetry) {
        // The job is running and this tab is no longer the request
        // that owns it. Either way it outlives that request, so watch
        // it to completion instead of reporting a failure that did
        // not happen. The caller names which way it arrived, and
        // whether it is an acquisition, so the failure says "obtaining"
        // rather than "build" for a job that built nothing.
        VaibifyApp.fnShowToast(sReason, "info");
        var dictProgress = await _fdictAwaitBuildEnd(sName);
        if (!dictProgress) return false;
        if (dictProgress.sOutcome === "succeeded") {
            VaibifyApp.fnShowToast(
                bObtaining ? "Obtained the author’s pinned image"
                    : "Build complete", "success");
            await fbStartContainer(sName);
            return true;
        }
        _fnShowBuildFailureFromProgress(sName, dictProgress, bObtaining, fnRetry);
        return false;
    }

    function _fnShowBuildFailureFromProgress(
        sName, dictProgress, bObtaining, fnRetry
    ) {
        /* The record carries the outcome the build route answers
           with, so a tab that re-attached says what the one that
           started the build would have said. */
        _fnShowBuildFailureModal(
            dictProgress.sFailureMessage || (bObtaining
                ? "Obtaining the author’s environment for '" + sName +
                  "' failed."
                : "The build of '" + sName + "' failed."),
            (dictProgress.saTailLines || []).join("\n")
            || "The hub kept no output of it.",
            bObtaining ? "Obtaining failed" : null,
            dictProgress.bOfferDiagnosis, dictProgress.dictOutcome, fnRetry);
    }

    function _fnReportBuildFailure(error, fnRetry) {
        var dictDetail = error.dictDetail || {};
        var sTail = dictDetail.sStderrTail || "";
        if (!sTail && !dictDetail.dictOutcome) {
            VaibifyDiagnosis.fnReportFailureFromError(error);
            return;
        }
        _fnShowBuildFailureModal(
            error.message, sTail, null, dictDetail.bOfferDiagnosis,
            dictDetail.dictOutcome, fnRetry);
    }

    function _fnShowBuildFailureModal(
        sMessage, sTail, sHeading, bOfferDiagnosis, dictOutcome, fnRetry
    ) {
        /* The card renders the server's outcome: one plain headline,
           what is safe (measured after the failure, or nothing), when
           it was tried, one next action, and "More details" holding the
           full sentence and the build log. A failure that carries no
           outcome (an acquisition) shows its own sentence as the next
           step. The page decides none of it. */
        var elModal = document.getElementById("modalBuildFailure");
        var dictCard = _fdictBuildFailureCard(
            sMessage, sHeading, bOfferDiagnosis, dictOutcome);
        _fnSetBuildFailureText("buildFailureHeadline", dictCard.sHeadline);
        _fnSetBuildFailureText("buildFailureSafety", dictCard.sSafety);
        _fnSetBuildFailureText("buildFailureTime", dictCard.sTriedAt);
        _fnSetBuildFailureText(
            "buildFailureNextAction", dictCard.sNextAction);
        document.getElementById("buildFailureMessage").textContent =
            VaibifyUtilities.fsSanitizeErrorForUser(dictCard.sDetails);
        document.getElementById("buildFailureTail").textContent = sTail;
        document.getElementById("buildFailureDetails").open = false;
        _fnWireBuildFailureButtons(elModal, dictCard.sKind, fnRetry);
        _fnWireCheckSourcesButton(dictCard.sKind, dictOutcome || {});
        elModal.style.display = "flex";
    }

    function _fdictBuildFailureCard(
        sMessage, sHeading, bOfferDiagnosis, dictOutcome
    ) {
        if (!dictOutcome) {
            return {
                sHeadline: sHeading || "The build stopped.", sSafety: "",
                sTriedAt: "", sDetails: sMessage,
                sNextAction: VaibifyUtilities.fsSanitizeErrorForUser(sMessage),
                sKind: bOfferDiagnosis === false ? "" : "diagnose",
            };
        }
        var bActionIsAButton = dictOutcome.sKind === "diagnose" ||
            dictOutcome.sKind === "try-again-later";
        return {
            sHeadline: dictOutcome.sHeadline, sSafety: dictOutcome.sSafety,
            sTriedAt: dictOutcome.sAttemptedIso
                ? "Tried at " + _fsLocalTime(dictOutcome.sAttemptedIso) : "",
            sNextAction: bActionIsAButton ? "" : dictOutcome.sNextAction +
                (dictOutcome.sCommand ? " Command: " + dictOutcome.sCommand
                    : ""),
            sDetails: dictOutcome.sDetails || sMessage,
            sKind: dictOutcome.sKind,
        };
    }

    function _fnSetBuildFailureText(sId, sText) {
        var elText = document.getElementById(sId);
        if (!elText) return;
        elText.textContent = sText || "";
        elText.style.display = sText ? "" : "none";
    }

    function _fnWireCheckSourcesButton(sKind, dictOutcome) {
        /* A server that failed on another machine is only worth asking
           again on the researcher's click: never on a timer, never
           with a credential (approval A2). The card shows the server's
           own summary of the host the build failed on. */
        var elButton = document.getElementById(
            "buttonBuildFailureCheckSources");
        _fnSetBuildFailureText("buildFailureSourcesCheck", "");
        var bOffered = sKind === "try-again-later" &&
            Boolean(dictOutcome.sProjectName);
        elButton.style.display = bOffered ? "" : "none";
        elButton.onclick = async function () {
            elButton.disabled = true;
            _fnSetBuildFailureText(
                "buildFailureSourcesCheck", "Checking\u2026");
            try {
                var dictSources = await VaibifyApi.fdictGet(_fsContainerUrl(
                    dictOutcome.sProjectName, "/build-sources"));
                _fnSetBuildFailureText("buildFailureSourcesCheck",
                    _fsDescribeCheckedSources(
                        dictSources.listSources || [], dictOutcome.sHost));
            } catch (error) {
                _fnSetBuildFailureText("buildFailureSourcesCheck",
                    "The check could not be made: " +
                    VaibifyUtilities.fsSanitizeErrorForUser(error.message));
            } finally {
                elButton.disabled = false;
            }
        };
    }

    function _fsDescribeCheckedSources(listSources, sHost) {
        var listShown = listSources.filter(function (dictSource) {
            return dictSource.sHost === sHost;
        });
        if (!listShown.length) listShown = listSources;
        return listShown.map(function (dictSource) {
            return "Checked " + dictSource.sHost + " at " +
                _fsLocalTime(dictSource.sCheckedIso) + ": " +
                dictSource.sSummary + ".";
        }).join(" ");
    }

    function _fnWireBuildFailureButtons(elModal, sKind, fnRetry) {
        /* One action for the kind of failure, and Close. A cause on
           another machine offers Try again, never a diagnosis of this
           one; a cause nobody recognises offers the diagnosis. */
        function fnHide() { elModal.style.display = "none"; }
        document.getElementById("buttonBuildFailureClose").onclick = fnHide;
        var elDiagnose = document.getElementById("buttonBuildFailureDiagnose");
        elDiagnose.style.display = sKind === "diagnose" ? "" : "none";
        elDiagnose.onclick = function () {
            fnHide();
            VaibifyDiagnosis.fnShowDoctorReport();
        };
        var elRetry = document.getElementById("buttonBuildFailureRetry");
        elRetry.style.display =
            fnRetry && sKind && sKind !== "diagnose" ? "" : "none";
        elRetry.onclick = function () {
            fnHide();
            if (fnRetry) fnRetry();
        };
    }

    function fnSetTilePending(sName) {
        var elTile = document.querySelector(
            '.container-tile[data-name="' + CSS.escape(sName) + '"]'
        );
        if (!elTile) return;
        var elDot = elTile.querySelector(".status-dot");
        if (!elDot) return;
        elDot.className = "status-dot status-pending";
    }

    /* Reservation ids of failed starts this tab has already SHOWN the
       researcher, keyed by container name. Naming one is how the next
       start says "I read that failure and mean to try again" -- the
       server refuses a start that would silently relaunch after an
       unacknowledged failure (design 10b). */
    var _dictAcknowledgedStartFailure = {};

    var _I_START_POLL_INTERVAL_MILLISECONDS = 1000;
    var _I_START_POLL_LIMIT = 900;
    /* A start survives the page that asked for it, so the RESUMED poll
       runs while a just-reloaded page is still settling -- the first
       /start-status can transiently fail (the session token not yet
       re-established, a network blip). Abandoning the start on that one
       failure stranded the researcher's running container and flaked
       the reload-resume browser test. Tolerate a bounded run of
       consecutive poll errors, retrying within the poll budget; a
       PERSISTENT failure still propagates. */
    var _I_START_POLL_ERROR_TOLERANCE = 5;

    /* The name of a start this tab is following, remembered across a
       reload. A start outlives the request that asked for it, so a
       researcher who reloads mid-start used to be stranded: the server
       was still pulling, the outcome and the lease were waiting on the
       poll, and nothing in the reloaded page was polling. sessionStorage
       is per-tab and survives a reload, which is exactly the scope of
       "this tab is following that start". */
    var S_PENDING_START_KEY = "vaibifyPendingStartName";

    function _fnRememberPendingStart(sName) {
        try {
            window.sessionStorage.setItem(S_PENDING_START_KEY, sName);
        } catch (error) {
            /* A tab with storage disabled simply loses reload recovery;
               it must not lose the ability to start a container. */
        }
    }

    function _fnForgetPendingStart() {
        try {
            window.sessionStorage.removeItem(S_PENDING_START_KEY);
        } catch (error) {
            /* See above. */
        }
    }

    async function fnResumeInterruptedStart() {
        var sName = null;
        try {
            sName = window.sessionStorage.getItem(S_PENDING_START_KEY);
        } catch (error) {
            return;
        }
        if (!sName) return;
        fnSetTilePending(sName);
        try {
            if (await _fnFollowStartToItsOutcome(sName, {})) {
                await _fnCopyPendingFilesIntoContainer(sName);
            }
        } catch (error) {
            _fnForgetPendingStart();
        }
    }

    async function fbStartContainer(sName) {
        /* Returns whether the container is now RUNNING. A start that
           hands the researcher a question instead (trust this image,
           approve the network, build it first, release it elsewhere)
           answers false and has already put the question on screen; so
           has a failed one. Opening a container used to carry on past
           either and claim a container that did not exist, and the
           researcher was told to refresh the list. */
        fnSetTilePending(sName);
        _fnRememberPendingStart(sName);
        try {
            var dictStart = await VaibifyApi.fdictPost(
                _fsContainerUrl(sName, "/start"),
                _fdictStartBody(sName)
            );
            if (await _fnFollowStartToItsOutcome(sName, dictStart)) {
                await _fnCopyPendingFilesIntoContainer(sName);
                await _fnReleaseClaimUnlessInside(sName);
                return true;
            }
            return false;
        } catch (error) {
            _fnForgetPendingStart();
            if (_fbOfferReleaseOfHeldContainer(
                    error, sName, fbStartContainer)) {
                return false;
            }
            if (_fbOfferBuildOfUnbuiltImage(error, sName)) return false;
            if (_fbOfferImageTrust(error, sName)) return false;
            if (_fbOfferReachApproval(error, sName)) return false;
            VaibifyDiagnosis.fnReportFailureFromError(error);
            return false;
        } finally {
            fnLoadContainers();
        }
    }

    async function _fnReleaseClaimUnlessInside(sName) {
        /* A start claims the container for this tab, because copying a
           converted project's files in needs the claim. A start that
           does not open the container has no use for it afterwards, and
           holding it left the tile "held by this tab" for a project
           nobody had opened (researcher-reported, 2026-10-15). Opening
           claims it again, so only a container this tab is inside keeps
           its claim. */
        var sInsideId = VaibifyApp.fsGetContainerId();
        if (sInsideId && _fsContainerNameById(sInsideId) === sName) return;
        await fnReleaseClaim(sName);
    }

    function _fbOfferImageTrust(error, sName) {
        /* The start route refuses an image vaibify did not build until
           the researcher has chosen how it may run, and sends the
           question with the refusal. Nothing was reserved or created,
           so declining leaves nothing behind. */
        var dictDetail = (error && error.dictDetail) || {};
        if (dictDetail.sAction !== "confirm-image-trust") return false;
        VaibifyImageTrust.fnPromptForImageTrust(
            sName, dictDetail.dictImageTrust, {
                sNotice: dictDetail.sMessage || "",
                fnOnConfirmed: function (dictRecord) {
                    _fnContinueAfterImageTrust(sName, dictRecord);
                },
            });
        return true;
    }

    function _fbOfferReachApproval(error, sName) {
        /* The start route refuses a vaibify.yml whose reach-widening
           settings (open network mode, X11, bind mounts, allowed hosts)
           this computer holds no approval for, and sends the question
           with the refusal (ruling D2). The words are the server's.
           Nothing was reserved or created, so cancelling leaves nothing
           behind. */
        var dictDetail = (error && error.dictDetail) || {};
        if (dictDetail.sAction !== "confirm-reach") return false;
        var dictPrompt = dictDetail.dictReachPrompt || {};
        VaibifyModals.fnShowConfirmModal(
            dictPrompt.sTitle || "Approve what this container may reach?",
            dictPrompt.sText || dictDetail.sMessage || "",
            function () { _fnApproveReachAndStart(sName, dictPrompt); },
            {
                sConfirmLabel: "Approve and start",
                fnOnCancel: function () {
                    VaibifyApp.fnShowToast(
                        "'" + sName + "' was not started.", "info");
                    fnLoadContainers();
                },
            });
        return true;
    }

    async function _fnApproveReachAndStart(sName, dictPrompt) {
        try {
            await VaibifyApi.fdictPost(
                "/api/registry/" + encodeURIComponent(sName) +
                "/reach-approval",
                {sReachFingerprint: dictPrompt.sReachFingerprint || ""});
        } catch (error) {
            VaibifyDiagnosis.fnReportFailureFromError(error);
            fnLoadContainers();
            return;
        }
        fbStartContainer(sName);
    }

    function _fnContinueAfterImageTrust(sName, dictRecord) {
        if (dictRecord.sChoice === "inspect") {
            VaibifyApp.fnShowToast(
                "No persistent container was created for '" + sName +
                "'; you chose not to run this image here.", "info");
            fnLoadContainers();
            return;
        }
        fbStartContainer(sName);
    }

    async function _fnOfferOtherChoicesWhenRestrictedFailed(sName) {
        /* A restricted launch can fail for reasons only the image
           knows (no shell, a root-only shell). The failure is already on
           screen; this adds the way out, and only when the stored answer
           was the restricted one. */
        try {
            var dictPrompt = await VaibifyApi.fdictGet(
                "/api/registry/" + encodeURIComponent(sName) +
                "/image-trust");
            if ((dictPrompt.dictCurrentAnswer || {}).sChoice !==
                "restricted") return;
            VaibifyImageTrust.fnPromptForImageTrust(sName, dictPrompt, {
                sNotice: "The container did not start restricted. " +
                    "Choose another option, or cancel to leave it " +
                    "stopped.",
                fnOnConfirmed: function (dictRecord) {
                    _fnContinueAfterImageTrust(sName, dictRecord);
                },
            });
        } catch (error) {
            /* The start failure itself was already reported. */
        }
    }

    function _fbOfferBuildOfUnbuiltImage(error, sName) {
        /* The start route refuses an unbuilt project before Docker is
           asked, and names the remedy; offering the build here is that
           remedy one click closer. */
        var dictDetail = (error && error.dictDetail) || {};
        if (dictDetail.sAction !== "build") return false;
        VaibifyModals.fnShowConfirmModal(
            "Build '" + sName + "' first?",
            (dictDetail.sMessage || "") + "\n\nBuild it now? The first " +
            "build takes minutes to hours; the container starts when " +
            "it finishes.",
            async function () { await fnBuildContainer(sName, false); },
            {sConfirmLabel: "Build now", sCancelLabel: "Not now"}
        );
        return true;
    }

    function _fsContainerUrl(sName, sSuffix) {
        return "/api/containers/" + encodeURIComponent(sName) + sSuffix;
    }

    function _fdictStartBody(sName) {
        var sAcknowledged = _dictAcknowledgedStartFailure[sName];
        delete _dictAcknowledgedStartFailure[sName];
        return sAcknowledged
            ? {sAcknowledgeReservationId: sAcknowledged} : {};
    }

    /* The start is a server-owned reservation: the POST only reserves
       it, so the outcome -- and the container's lease -- arrive from
       the status poll. Reporting "started" on the 202 would tell the
       researcher a container is running when it may still be pulling,
       or may have already failed. */
    async function _fnFollowStartToItsOutcome(sName, dictStart) {
        VaibifyApp.fnShowToast("Starting container...", "info");
        var iAttempt = 0;
        var iConsecutiveErrors = 0;
        while (iAttempt < _I_START_POLL_LIMIT) {
            var dictStatus;
            try {
                dictStatus = await VaibifyApi.fdictGet(
                    _fsContainerUrl(sName, "/start-status")
                );
                iConsecutiveErrors = 0;
            } catch (error) {
                /* A transient poll failure must not abandon a start that
                   is still running on the server; retry within the poll
                   budget. Only a PERSISTENT failure propagates. */
                iConsecutiveErrors += 1;
                if (iConsecutiveErrors > _I_START_POLL_ERROR_TOLERANCE) {
                    throw error;
                }
                await _fnSleepMilliseconds(
                    _I_START_POLL_INTERVAL_MILLISECONDS);
                iAttempt += 1;
                continue;
            }
            if (dictStatus.sState !== "PENDING") {
                return _fbReportStartOutcome(sName, dictStatus);
            }
            _fnWarnOnStalledStart(sName, dictStatus, iAttempt);
            await _fnSleepMilliseconds(_I_START_POLL_INTERVAL_MILLISECONDS);
            iAttempt += 1;
        }
        VaibifyApp.fnShowToast(
            "Container '" + sName + "' is still starting. Its status "
            + "stays available; use Cancel Start if it is stuck.",
            "warning");
        return false;
    }

    function _fbReportStartOutcome(sName, dictStatus) {
        /* Returns whether the container is now running and this tab
           holds it -- what the pending file copy needs to know. */
        _fnForgetPendingStart();
        if (dictStatus.sState === "SUCCEEDED") {
            if (dictStatus.sLeaseId) {
                VaibifyApp.fnRecordClaimedLease(sName, dictStatus.sLeaseId);
            }
            VaibifyApp.fnShowToast("Container started", "success");
            return true;
        }
        /* OWNED is not an outcome: it means no start result is on
           record and this session still owns the container, which is
           what a reload after a long start now recovers. It carries the
           live lease, so the tab can act again; claiming it "started"
           would invent a start that did not happen in this window. */
        if (dictStatus.sState === "OWNED") {
            if (dictStatus.sLeaseId) {
                VaibifyApp.fnRecordClaimedLease(sName, dictStatus.sLeaseId);
            }
            VaibifyApp.fnShowToast(
                "Container '" + sName + "' is running and still yours.",
                "success");
            return true;
        }
        _dictAcknowledgedStartFailure[sName] = dictStatus.sReservationId;
        VaibifyDiagnosis.fnReportFailure(
            VaibifyUtilities.fsSanitizeErrorForUser(
                dictStatus.sError
                || ("Start of '" + sName + "' failed, and the hub " +
                    "recorded no reason.")));
        _fnOfferOtherChoicesWhenRestrictedFailed(sName);
        return false;
    }

    async function _fnCopyPendingFilesIntoContainer(sName) {
        /* A conversion records the files chosen on its Files page; the
           first start that succeeds copies them, whichever action
           started it. Every later start asks as well and is told
           nothing is pending. A failed copy stays pending, so the next
           start tries again -- the originals are on the host either
           way. */
        var sContainerId = await fsResolveContainerId(sName);
        if (!sContainerId) return;
        var dictResult;
        try {
            dictResult = await VaibifyApi.fdictPost(
                "/api/files/" + encodeURIComponent(sContainerId) +
                "/seed-workspace", {bApplyPending: true});
        } catch (error) {
            VaibifyApp.fnShowToast(
                "The container started, but your project's files were " +
                "not copied in: " + VaibifyDiagnosis.fsExplainError(error) +
                " They will be copied the next time it starts; your " +
                "originals are untouched.", "error");
            return;
        }
        if (dictResult.bNothingPending) return;
        var bShortOfAsked = Boolean(dictResult.sRestoreRefusal ||
            dictResult.sAgentLinkRefusal ||
            (dictResult.listSkippedLinks || []).length);
        VaibifyApp.fnShowToast(
            "Copied " + dictResult.iCopiedCount + " item(s) into " +
            dictResult.sDestination + "." +
            _fsDescribeSeededLinks(dictResult) +
            _fsDescribeCommittedRestore(dictResult),
            bShortOfAsked ? "warning" : "success");
    }

    function _fsDescribeSeededLinks(dictResult) {
        /* Each link the copy left behind is named with the server's
           reason, and so is a failure to make the agent instruction
           links a new container would have, so a link that reads as
           deleted in the container's git status is never a mystery. */
        var sText = "";
        var listSkipped = dictResult.listSkippedLinks || [];
        if (listSkipped.length) {
            sText += " Links not copied: " + listSkipped.map(
                function (dictLink) {
                    return dictLink.sPath + " (" + dictLink.sReason + ")";
                }).join(", ") + ".";
        }
        var listCreated = dictResult.listCreatedAgentLinks || [];
        if (listCreated.length) {
            sText += " Linked " + listCreated.join(", ") +
                " to .vaibify/AGENTS.md, as a new container would.";
        }
        if (dictResult.sAgentLinkRefusal) {
            sText += " The agent instruction links were not made: " +
                dictResult.sAgentLinkRefusal;
        }
        return sText;
    }

    function _fsDescribeCommittedRestore(dictResult) {
        /* A restore that did not happen is said as loudly as the copy
           that did: the researcher asked for the committed versions,
           and a container quietly holding their own would make the
           verification they are heading for refuse without a reason. */
        if (dictResult.sRestoreRefusal) {
            return " The committed versions were NOT put in place, so " +
                "your own versions are in the container: " +
                dictResult.sRestoreRefusal;
        }
        var iRestored = (dictResult.listRestoredPaths || []).length;
        if (iRestored === 0) return "";
        return " " + iRestored + " pinned file" +
            (iRestored === 1 ? " is" : "s are") + " the committed " +
            "version" + (iRestored === 1 ? "" : "s") + ".";
    }


    function _fnWarnOnStalledStart(sName, dictStatus, iAttempt) {
        if (!dictStatus.bHeartbeatStale || iAttempt % 30 !== 0) return;
        VaibifyApp.fnShowToast(
            "Container '" + sName + "' has made no start progress for a "
            + "while. Use Cancel Start to stop it.", "warning");
    }

    function _fnSleepMilliseconds(iMilliseconds) {
        return new Promise(function (fnResolve) {
            setTimeout(fnResolve, iMilliseconds);
        });
    }

    async function fnCancelStartContainer(sName) {
        try {
            var dictCancel = await VaibifyApi.fdictPostRaw(
                _fsContainerUrl(sName, "/start/cancel")
            );
            _fnReportCancelOutcome(sName, dictCancel);
        } catch (error) {
            VaibifyDiagnosis.fnReportFailureFromError(error);
        } finally {
            fnLoadContainers();
        }
    }

    function _fnReportCancelOutcome(sName, dictCancel) {
        if (dictCancel.sReservationId) {
            _dictAcknowledgedStartFailure[sName] = dictCancel.sReservationId;
        }
        if (dictCancel.bQuarantined) {
            VaibifyApp.fnShowToast(
                "The start was stopped, but the container could not be "
                + "proven clean, so it is quarantined. Run 'vaibify "
                + "reconcile " + sName + "' before starting it again.",
                "warning");
            return;
        }
        VaibifyApp.fnShowToast(
            dictCancel.bCancelled
                ? "Start cancelled"
                : (dictCancel.sMessage || "Start is still terminating"),
            dictCancel.bCancelled ? "success" : "warning");
    }

    async function fnStopContainer(sName) {
        /* Returns whether the stop SUCCEEDED. Every transition that
           follows a stop (restart, rebuild, re-obtain, switch) reads
           the answer and goes no further on false: a stop that failed
           leaves the old container running, and rebuilding or
           retagging under it would put a container on screen that
           the registry and the tag describe as another image. */
        fnSetTilePending(sName);
        VaibifyTerminal.fnCloseAll();
        try {
            await VaibifyApi.fdictPostRaw(
                "/api/containers/" + encodeURIComponent(sName)
                + "/stop"
            );
            VaibifyApp.fnShowToast("Container stopped", "success");
            return true;
        } catch (error) {
            VaibifyDiagnosis.fnReportFailureFromError(error);
            return false;
        } finally {
            fnLoadContainers();
        }
    }

    var _S_BUILD_PREFLIGHT_ANNOUNCEMENT =
        "Checking vaibify.yml before anything is stopped: package " +
        "names, repository branches and the base image are looked up " +
        "online, which can take several seconds.";

    async function _fdictRebuildPreflight(sName) {
        /* Every refusal is asked before anything happens, so a refusal
           costs nothing; the answer also says whether the build fits
           beside the running container. The checks look package names
           and repository branches up online, which took 10-15 s on a
           real project, so the wait is announced first. Only a refusal
           that names itself blocks; an answer that could not be had is
           an empty one, and the Rebuild then stops the container first
           rather than guess that memory suffices. */
        fnSetTilePending(sName);
        VaibifyApp.fnShowToast(_S_BUILD_PREFLIGHT_ANNOUNCEMENT, "info");
        try {
            return (await VaibifyApi.fdictPostRaw(_fsContainerUrl(
                sName, "/build?bPreflightOnly=true"))) || {};
        } catch (error) {
            if (_fbRefusalIsNotABuild(error) || _fbRefusalNamesTheSwitch(error)) {
                VaibifyApp.fnShowToast(
                    VaibifyDiagnosis.fsExplainError(error), "error");
                fnLoadContainers();
                return null;
            }
            return {};
        }
    }

    async function _fbStoppedBefore(sName, sAction) {
        /* Every transition that begins with a stop used to end silently
           when the stop failed: the stop's own toast was the only word,
           and nothing said the Restart or Rebuild the researcher asked
           for had been abandoned as a whole. */
        if (await fnStopContainer(sName)) return true;
        VaibifyApp.fnShowToast(
            sAction + " of '" + sName + "' was not started, because " +
            "the container could not be stopped first.", "warning");
        return false;
    }

    /* Every action that recreates the container discards its writable
       layer -- an agent's scratch files in /tmp above all. Its
       confirmation asks the hub what that would cost, /tmp measured,
       and Confirm is enabled only once the hub's sentence is on screen.
       A request that fails still enables Confirm, with a sentence that
       says the size is unknown and why. */
    var S_DISCARD_CHECKING = "Checking what this would discard\u2026";
    var S_DISCARD_UNMEASURED = "Files in the container's writable " +
        "layer, including /tmp, are discarded (the size of /tmp could " +
        "not be measured: this dashboard could not reach the hub); " +
        "mounted volumes and host directories are preserved.";

    function _fdictAskWhatRecreateDiscards(sName, dictDetails) {
        var dictAsked = Object.assign({}, dictDetails);
        dictAsked.sPendingText = S_DISCARD_CHECKING;
        dictAsked.sPendingFailureText = S_DISCARD_UNMEASURED;
        dictAsked.fpromisePendingSentence = function () {
            return VaibifyApi.fdictGet(
                "/api/containers/" + encodeURIComponent(sName) +
                "/writable-layer-preview"
            ).then(function (dictPreview) {
                return dictPreview.sSentence;
            });
        };
        return dictAsked;
    }

    async function fnRestartContainer(sName) {
        VaibifyApp.fnShowConfirmModal(
            "Restart Container",
            "Stop the container and start it again using the " +
            "current image. Open terminal sessions will close.",
            async function () {
                VaibifyTerminal.fnCloseAll();
                if (!(await _fbStoppedBefore(sName, "Restart"))) return;
                await fbStartContainer(sName);
            },
            _fdictAskWhatRecreateDiscards(sName, {
                sDetails:
                    "Use Restart when you've rebuilt the image from " +
                    "the command line (vaibify build) and want the " +
                    "container to switch to the new image, or when " +
                    "a running container has gotten into a bad state " +
                    "and needs a fresh process. No image rebuild " +
                    "happens, so this is fast.",
                sCommand: "vaibify stop && vaibify start",
            })
        );
    }

    /* ---------------------------------------------------------------
       Rebuild: build beside the running container, switch on success.
       The build writes staged tags, so a failure changes nothing the
       container runs; the switch, refused while a run is live, makes
       the new image the live one. When the build cannot fit beside
       the container, the first confirmation says so and the container
       is stopped first, as it always used to be.
       --------------------------------------------------------------- */

    var _S_REBUILD_BESIDE_MESSAGE =
        "vaibify builds a new image beside your running container and " +
        "switches to it when the build succeeds. Open terminal sessions " +
        "close at the switch.";
    var _S_REBUILD_STOP_FIRST_UNDETERMINED =
        "vaibify could not tell how much memory Docker or your running " +
        "container has, so it will stop the container before building. " +
        "If the build fails, you'll need to start the container again.";
    var _S_REBUILD_LEAD =
        "Rebuilding changes the environment your results are computed in.";
    var _S_CONSEQUENCES_PENDING =
        "Checking what each project in this container stands to " +
        "lose…";
    var _S_BUILDING_BESIDE =
        "Building the new image beside your running container. You can " +
        "keep working; vaibify will switch when the build finishes.";
    var _S_BUILDING_AFTER_STOP =
        "Building the new image. The container starts on it when the " +
        "build finishes.";
    var _S_SWITCHING =
        "The new image is built. Switching your container to it now; " +
        "open terminals will close.";
    var _S_SWITCHED = "Your container now runs the new image.";
    var _S_SWITCH_WAITS_FOR_RUN =
        "The new image is built. vaibify will switch when your run " +
        "finishes.";
    var _I_SWITCH_RETRY_MILLISECONDS = 15000;
    var _dictPendingSwitchTimers = {};

    async function fnRebuildContainer(sName) {
        await _fnRebuild(sName, false);
    }

    async function fnForceRebuildContainer(sName) {
        await _fnRebuild(sName, true);
    }

    async function _fnRebuild(sName, bNoCache) {
        /* Preflight, then two confirmations -- the second ALWAYS
           (ruling D2: a rebuild can waste work on the way to Level 3
           at any level) -- then the build and the switch. Try again on
           a failure card comes back here, so both confirmations are
           asked again: the projects may have moved on. */
        _fnCancelPendingSwitch(sName);
        var dictPreflight = await _fdictRebuildPreflight(sName);
        if (!dictPreflight) return;
        var dictBeside = dictPreflight.dictBuildBeside || {};
        var dictPicker = VaibifyConfigPatch.fdictCreateRebuildPackagePicker(
            sName);
        _fnConfirmRebuildFirst(
            sName, bNoCache, dictBeside, dictPicker, async function () {
                if (!(await _fbApplyPickedPackages(sName, dictPicker))) return;
                _fnConfirmRebuildSecond(sName, function () {
                    _fnRunRebuild(sName, bNoCache, dictBeside.bBeside === true);
                });
            });
    }

    async function _fbApplyPickedPackages(sName, dictPicker) {
        /* Packages ticked in the first confirmation are written into
           vaibify.yml before anything is built. The preflight read the
           file before that write, so it is asked again whenever the
           picker changed it: a misspelled name is still refused before
           the build, never an hour into it. */
        if (!(await dictPicker.fbApplySelectedBeforeRebuild())) return false;
        if (!dictPicker.flistGetSelected().length) return true;
        return Boolean(await _fdictRebuildPreflight(sName));
    }

    function _fnConfirmRebuildFirst(
        sName, bNoCache, dictBeside, dictPicker, fnNext
    ) {
        var bBeside = dictBeside.bBeside === true;
        var dictDetails = _fdictAskWhatRecreateDiscards(sName, {
            sDetails: _fsRebuildHelp(bNoCache, dictBeside, bBeside),
            sCommand: bNoCache
                ? "vaibify stop && vaibify build --no-cache && vaibify start"
                : "vaibify stop && vaibify build && vaibify start",
        });
        dictDetails.sConfirmLabel = bBeside ? "Continue" : "Stop and rebuild";
        dictDetails.fnOnCancel = fnLoadContainers;
        dictDetails.fnOnMount = dictPicker.fnAttachToModal;
        VaibifyApp.fnShowConfirmModal(
            bNoCache ? "Force Rebuild (Slow)" : "Rebuild Container",
            bBeside ? _S_REBUILD_BESIDE_MESSAGE
                : (dictBeside.sMessage || _S_REBUILD_STOP_FIRST_UNDETERMINED),
            fnNext, dictDetails);
    }

    function _fsRebuildHelp(bNoCache, dictBeside, bBeside) {
        var sHelp = bNoCache
            ? "Use Force Rebuild only when the image seems corrupted, or " +
              "when a layer needs to re-fetch from the network — " +
              "for example, a repository pinned to a moving branch like " +
              "main. For routine changes, use Rebuild instead; it is " +
              "much faster and produces the same result."
            : "Use Rebuild after editing vaibify.yml to change Python " +
              "packages, system packages, repositories, or other project " +
              "settings. Docker reuses cached layers where possible, so " +
              "only the parts that changed are rebuilt.";
        if (bBeside || !dictBeside.sRemedy) return sHelp;
        return sHelp + "\n\n" + dictBeside.sRemedy +
            (dictBeside.sCommand ? " " + dictBeside.sCommand : "");
    }

    function _fnConfirmRebuildSecond(sName, fnNext) {
        VaibifyApp.fnShowConfirmModal(
            "Rebuild the environment?", _S_REBUILD_LEAD, fnNext, {
                sPendingText: _S_CONSEQUENCES_PENDING,
                sPendingFailureText:
                    "The consequences could not be determined.",
                fpromisePendingSentence: function () {
                    return _fpromiseRebuildConsequences(sName);
                },
                sConfirmLabel: "Rebuild the environment",
                fnOnCancel: fnLoadContainers,
            });
    }

    function _fpromiseRebuildConsequences(sName) {
        /* The server's sentences, never a level the page works out: a
           confirmation that misstated what a project stands to lose
           would be the dashboard overstating what it knows. */
        return VaibifyApi.fdictGet(
            _fsContainerUrl(sName, "/rebuild-consequences")
        ).then(function (dictConsequences) {
            return (dictConsequences.listSentences || []).join("\n\n");
        }, function (error) {
            return "The consequences could not be determined: " +
                VaibifyUtilities.fsSanitizeErrorForUser(
                    (error && error.message) || String(error));
        });
    }

    async function _fnRunRebuild(sName, bNoCache, bBeside) {
        if (!bBeside) {
            VaibifyTerminal.fnCloseAll();
            if (!(await _fbStoppedBefore(
                sName, bNoCache ? "Force Rebuild" : "Rebuild"))) return;
        }
        var dictBuilt = await _fdictRunStagedBuild(
            sName, bNoCache, bBeside, function () {
                _fnRebuild(sName, bNoCache);
            });
        if (!dictBuilt) return;
        await _fnSwitchToRebuiltImage(sName, dictBuilt.listDriftLines || []);
    }

    async function _fdictRunStagedBuild(sName, bNoCache, bBeside, fnRetry) {
        /* Returns the build's answer when it succeeded, null otherwise;
           a failure has already been reported on the failure card. */
        VaibifyApp.fnShowToast(
            bBeside ? _S_BUILDING_BESIDE : _S_BUILDING_AFTER_STOP, "info");
        _fnShowBuildProgressPanel(
            sName, bBeside ? _S_BUILDING_BESIDE : _S_BUILDING_AFTER_STOP);
        try {
            return await VaibifyApi.fdictPostRaw(_fsContainerUrl(
                sName, "/build?bStaged=true" +
                (bNoCache ? "&bNoCache=true" : "")));
        } catch (error) {
            return await _fdictRecoverFromBuildError(sName, error, fnRetry);
        } finally {
            _fnHideBuildProgressPanel();
            fnLoadContainers();
        }
    }

    async function _fdictRecoverFromBuildError(sName, error, fnRetry) {
        if (_fbRefusalIsNotABuild(error) || _fbRefusalNamesTheSwitch(error)) {
            VaibifyApp.fnShowToast(
                VaibifyDiagnosis.fsExplainError(error), "error");
            return null;
        }
        if (error.iStatus === 409) {
            return await _fdictAwaitAttachedBuild(
                sName, _S_BUILD_ALREADY_RUNNING, fnRetry);
        }
        if (error.sKind === "network") {
            return await _fdictAwaitAttachedBuild(
                sName, _S_BUILD_LOST_THE_REQUEST, fnRetry);
        }
        _fnReportBuildFailure(error, fnRetry);
        return null;
    }

    async function _fdictAwaitAttachedBuild(sName, sReason, fnRetry) {
        VaibifyApp.fnShowToast(sReason, "info");
        var dictProgress = await _fdictAwaitBuildEnd(sName);
        if (!dictProgress) return null;
        if (dictProgress.sOutcome === "succeeded") return dictProgress;
        _fnShowBuildFailureFromProgress(sName, dictProgress, false, fnRetry);
        return null;
    }

    async function _fnSwitchToRebuiltImage(sName, listDriftLines) {
        /* The switch never stops the container itself: the server
           answers stop-first while it exists, and the ordinary stop
           does that. A live run is never ended by a switch -- the
           server refuses, naming the run, and this page waits for it. */
        var dictAttempt = await _fdictAttemptSwitch(sName);
        if (dictAttempt.sState === "run-in-progress") {
            _fnWaitForRunThenSwitch(sName, dictAttempt.sMessage);
            return;
        }
        _fnAnnounceSwitch(listDriftLines);
        if (dictAttempt.sState === "needs-stop") {
            VaibifyTerminal.fnCloseAll();
            if (!(await _fbStoppedBefore(
                sName, "The switch to the rebuilt image"))) return;
            dictAttempt = await _fdictAttemptSwitch(sName);
        }
        if (dictAttempt.sState !== "switched") {
            VaibifyDiagnosis.fnReportFailureFromError(dictAttempt.error);
            fnLoadContainers();
            return;
        }
        if (await fbStartContainer(sName)) {
            VaibifyApp.fnShowToast(_S_SWITCHED, "success");
        }
    }

    function _fnAnnounceSwitch(listDriftLines) {
        /* The rebuild's drift warning -- a rebuild that moved the
           environment the envelope pins -- rides in this message, and
           keeps it on screen until it is closed. */
        var listLines = (listDriftLines || []).filter(Boolean);
        VaibifyApp.fnShowToast(
            [_S_SWITCHING].concat(listLines).join("\n"), "info",
            null, null, null, listLines.length > 0);
    }

    async function _fdictAttemptSwitch(sName) {
        try {
            await VaibifyApi.fdictPostRaw(
                _fsContainerUrl(sName, "/switch-to-rebuilt-image"));
            return {sState: "switched"};
        } catch (error) {
            var dictDetail = error.dictDetail || {};
            if (dictDetail.sAction === "stop-first") {
                return {sState: "needs-stop"};
            }
            if (dictDetail.sRefusal === "run-in-progress") {
                return {sState: "run-in-progress",
                        sMessage: dictDetail.sMessage || ""};
            }
            return {sState: "failed", error: error};
        }
    }

    function _fnWaitForRunThenSwitch(sName, sRunSentence) {
        /* The plan's promise, kept literally: vaibify switches when the
           run finishes. One quiet retry per interval asks the switch
           route, which answers as cheaply as it refuses; Switch now
           asks at once. Nothing is stopped while the run is live,
           because the server refuses first. */
        _fnCancelPendingSwitch(sName);
        VaibifyApp.fnShowToast(
            _S_SWITCH_WAITS_FOR_RUN + (sRunSentence ? " " + sRunSentence : ""),
            "info", function () {
                _fnCancelPendingSwitch(sName);
                _fnSwitchToRebuiltImage(sName, []);
            }, "Switch now", null, true);
        _fnWaitQuietlyThenSwitch(sName);
    }

    function _fnWaitQuietlyThenSwitch(sName) {
        _dictPendingSwitchTimers[sName] = setTimeout(async function () {
            delete _dictPendingSwitchTimers[sName];
            var dictAttempt = await _fdictAttemptSwitch(sName);
            if (dictAttempt.sState === "run-in-progress") {
                _fnWaitQuietlyThenSwitch(sName);
                return;
            }
            await _fnSwitchToRebuiltImage(sName, []);
        }, _I_SWITCH_RETRY_MILLISECONDS);
    }

    function _fnCancelPendingSwitch(sName) {
        if (_dictPendingSwitchTimers[sName] === undefined) return;
        clearTimeout(_dictPendingSwitchTimers[sName]);
        delete _dictPendingSwitchTimers[sName];
    }

    var _S_UPDATE_TOOLS_MESSAGE =
        "Updates vaibify's tools in this container. Your environment and " +
        "Level 3 are kept. Open terminals will close.";
    var _S_UPDATING_TOOLS =
        "Updating vaibify's tools beside your running container. The " +
        "environment is not rebuilt; vaibify will switch when the update " +
        "finishes.";

    function _fnConfirmUpdateTools(sName) {
        /* One confirmation and no level warnings (ruling D2): the
           environment a Level 3 envelope pins is the one the container
           already runs, and it is not rebuilt. */
        _fnCancelPendingSwitch(sName);
        VaibifyApp.fnShowConfirmModal(
            "Update vaibify tools", _S_UPDATE_TOOLS_MESSAGE,
            function () { _fnUpdateTools(sName); }, {
                sConfirmLabel: "Update tools",
                sCommand: "vaibify update-tools && vaibify stop && " +
                    "vaibify start",
            });
    }

    async function _fnUpdateTools(sName) {
        VaibifyApp.fnShowToast(_S_UPDATING_TOOLS, "info");
        _fnShowBuildProgressPanel(sName, _S_UPDATING_TOOLS);
        var dictUpdated = null;
        try {
            dictUpdated = await VaibifyApi.fdictPostRaw(
                _fsContainerUrl(sName, "/update-tools"));
        } catch (error) {
            dictUpdated = await _fdictRecoverFromBuildError(
                sName, error, function () { _fnConfirmUpdateTools(sName); });
        } finally {
            _fnHideBuildProgressPanel();
            fnLoadContainers();
        }
        if (dictUpdated) await _fnSwitchToRebuiltImage(sName, []);
    }

    function _fnConfirmSwitchToLeftover(sName) {
        VaibifyApp.fnShowConfirmModal(
            "Switch to the rebuilt image?",
            "The container stops and starts again on the image an " +
            "earlier Rebuild made. Open terminal sessions will close. " +
            _S_REBUILD_LEAD,
            function () { _fnSwitchToRebuiltImage(sName, []); }, {
                sPendingText: _S_CONSEQUENCES_PENDING,
                sPendingFailureText:
                    "The consequences could not be determined.",
                fpromisePendingSentence: function () {
                    return _fpromiseRebuildConsequences(sName);
                },
                sConfirmLabel: "Switch",
            });
    }

    async function fnRemoveContainer(sName) {
        VaibifyApp.fnShowConfirmModal(
            "Remove from List",
            "Remove '" + sName + "' from the dashboard. The " +
            "Docker image and workspace files are not deleted " +
            "and can be re-registered later.",
            async function () {
                try {
                    await VaibifyOverleafMirror.fnForgetContainer(sName);
                } catch (error) {
                    /* mirror deletion is best-effort */
                }
                try {
                    await VaibifyApi.fnDelete(
                        "/api/registry/"
                        + encodeURIComponent(sName)
                    );
                    VaibifyApp.fnShowToast(
                        "Environment removed", "success");
                } catch (error) {
                    VaibifyApp.fnShowToast(
                        VaibifyUtilities.fsSanitizeErrorForUser(
                            error.message), "error");
                }
                fnLoadContainers();
            },
            {
                sDetails:
                    "This removes the container from vaibify's " +
                    "dashboard list only. It does not run `docker " +
                    "rm`, does not delete the image, and does not " +
                    "touch any files in your workspace. To delete the " +
                    "environment for good, cancel this and choose " +
                    "“Delete environment…” from the same " +
                    "menu.",
                bNoCommand: true,
            }
        );
    }

    function fnDeleteEnvironment(sName) {
        /* The irreversible sibling of "Remove from list", behind a
           phrase the researcher has to write out. The phrase carries
           the NAME so a modal opened on the wrong tile cannot be
           confirmed by muscle memory, and the backend validates the
           same sentence -- this dialog is the courtesy, not the gate.

           The consequences are listed rather than summarised because
           the set is wider than a researcher expects: a project's
           image is several tags, and its state is two volumes, not
           one. */
        VaibifyModals.fnShowTypedConfirmModal({
            sTitle: "Delete environment",
            sMessage:
                "This permanently deletes the environment '" + sName +
                "'. It cannot be undone.",
            saConsequences: [
                "The container and everything inside it",
                "The workspace volume — every file the container " +
                    "holds that you have not pulled out to the host",
                "The credentials volume — any tokens stored in the " +
                    "container's keyring",
                "Every Docker image built or obtained for it",
                "Its entry in the Environments hub",
                "Your project directory on this machine is NOT " +
                    "touched, and neither is anything you have already " +
                    "pushed or published",
            ],
            sPhrase: _fsDeletionPhraseFor(sName),
            sConfirmLabel: "Delete permanently",
            fnOnConfirm: function () {
                _fnRequestEnvironmentDeletion(sName);
            },
        });
    }

    function _fnShowNameDisagreement(sName, elTile) {
        /* The two remedies for a vaibify.yml that names this environment
           otherwise. Renaming goes straight to the server's dry run for
           the file's name, the confirmation every rename shows. */
        var sFileName = elTile.dataset.fileName || "";
        VaibifyModals.fnShowChoiceModal(
            "vaibify.yml names '" + sName + "' differently",
            (elTile.dataset.nameMessage || "") + "\n\n" +
            "If it was renamed on another computer (a pull brought the " +
            "new name in), rename it here to match. If the name in the " +
            "file was changed here by mistake (a checkout or a reset), " +
            "put '" + sName + "' back; that change is not committed.",
            [
                {sLabel: "Rename to '" + sFileName + "'",
                 sStyleClass: "btn-primary",
                 fnCallback: function () {
                     _fnPreviewRename(sName, sFileName);
                 }},
                {sLabel: "Put '" + sName + "' back in vaibify.yml",
                 fnCallback: function () {
                     _fnRestoreEnvironmentName(sName);
                 }},
                {sLabel: "Cancel"},
            ]);
    }

    async function _fnRestoreEnvironmentName(sName) {
        try {
            await VaibifyApi.fdictPost(
                "/api/registry/" + encodeURIComponent(sName) +
                "/restore-environment-name", {});
        } catch (error) {
            VaibifyDiagnosis.fnReportFailureFromError(error);
            return;
        }
        VaibifyApp.fnShowToast(
            "vaibify.yml names '" + sName + "' again. The change is not " +
            "committed.", "success");
        await fnRefreshContainerHub();
    }

    function fnRenameEnvironment(sOldName) {
        VaibifyModals.fnShowInputModal(
            "Rename '" + sOldName + "' to", sOldName,
            function (sNewName) {
                _fnPreviewRename(sOldName, sNewName);
            }, "Next");
    }

    function _fsRenameUrl(sOldName) {
        return "/api/registry/" + encodeURIComponent(sOldName) + "/rename";
    }

    async function _fnPreviewRename(sOldName, sNewName) {
        /* The dry run is the server's account of what will move; the
           confirmation lists it rather than a summary written here. */
        var dictPlan;
        try {
            dictPlan = await VaibifyApi.fdictPost(
                _fsRenameUrl(sOldName), {sNewName: sNewName, bDryRun: true});
        } catch (error) {
            VaibifyDiagnosis.fnReportFailureFromError(error);
            return;
        }
        VaibifyModals.fnShowConfirmModal(
            "Rename '" + sOldName + "' to '" + sNewName + "'",
            _fsDescribeRenamePlan(dictPlan),
            function () { _fnApplyRename(sOldName, sNewName); },
            {sConfirmLabel: "Rename"});
    }

    function _fsDescribeRenamePlan(dictPlan) {
        var listLines = (dictPlan.listMoves || []).map(function (dictMove) {
            var sSize = (dictPlan.dictVolumeSizes || {})[dictMove.sFrom];
            return "• " + dictMove.sKind + ": " + dictMove.sFrom + " → " +
                dictMove.sTo + (sSize ? " (" + sSize + ")" : "");
        });
        return listLines.join("\n") + "\n\n" + (dictPlan.sTimeNote || "") +
            " The tile takes the new name when the rename finishes; the " +
            "container starts under it next time, with no rebuild.";
    }

    async function _fnApplyRename(sOldName, sNewName) {
        try {
            await VaibifyApi.fdictPost(
                _fsRenameUrl(sOldName), {sNewName: sNewName, bDryRun: false});
        } catch (error) {
            VaibifyDiagnosis.fnReportFailureFromError(error);
            return;
        }
        _setNamesAwaitingRenameOutcome.add(sNewName);
        _fnForgetStoredStateUnder(sOldName);
        await fnRefreshContainerHub();
    }

    function _fnForgetStoredStateUnder(sOldName) {
        /* The server released this tab's own session on the old name;
           a lease or a followed start kept under it would name an
           environment that no longer exists once the rename lands. */
        if (VaibifyApp.fsGetLeaseForContainer(sOldName)) {
            VaibifyApp.fnForgetLease();
        }
        try {
            if (window.sessionStorage.getItem(S_PENDING_START_KEY) ===
                    sOldName) {
                _fnForgetPendingStart();
            }
        } catch (error) {
            /* Storage unavailable: nothing was kept to forget. */
        }
    }

    function _fsDeletionPhraseFor(sName) {
        /* Display-only mirror of environmentDeletion's
           fsConfirmationPhraseFor. The backend is the authority: it
           composes the same sentence and refuses the request when what
           arrives does not match, so a drift here costs a confusing
           400, never an unconfirmed deletion. */
        return "permanently delete " + sName;
    }

    async function _fnRequestEnvironmentDeletion(sName) {
        /* The server answers only once every container, volume and
           image is gone -- tens of seconds -- so the tile says
           "Deleting…" until then. A toast alone vanished after four
           seconds and left a tile that looked untouched. */
        _setNamesBeingDeleted.add(sName);
        fnLoadContainers();
        VaibifyApp.fnShowToast("Deleting '" + sName + "'…", "info");
        try {
            await VaibifyApi.fdictPost(
                "/api/registry/" + encodeURIComponent(sName) +
                "/delete-environment",
                {sConfirmation: _fsDeletionPhraseFor(sName)}
            );
            /* AFTER the server agreed, never before. This route
               refuses routinely -- a busy container, another session,
               an unsettled journal -- and forgetting the mirror first
               would destroy the researcher's Overleaf association for
               an environment that is still there. "Remove from list"
               can forget first because un-registering effectively
               cannot fail; this cannot. Best-effort even here: a lost
               mirror record is not worth reporting a completed
               deletion as a failure. */
            try {
                await VaibifyOverleafMirror.fnForgetContainer(sName);
            } catch (errorMirror) {
                /* mirror deletion is best-effort */
            }
            VaibifyApp.fnShowToast(
                "'" + sName + "' was deleted", "success");
        } catch (error) {
            /* A part-completed delete answers 500 with the server's own
               account of what did and did not go, and leaves the tile
               listed. Show that sentence rather than a generic
               failure: it is the difference between "nothing happened"
               and "the container is gone but the image is not". */
            VaibifyDiagnosis.fnReportFailureFromError(error);
        }
        _setNamesBeingDeleted.delete(sName);
        fnLoadContainers();
    }

    function _fsRegistryUrl() {
        /* The caller's lease rides the X-Vaibify-Lease header the
           authenticated-fetch wrapper attaches; the registry endpoint reads
           it only to grey tiles another session holds. */
        return "/api/registry";
    }

    async function fsResolveContainerId(sName) {
        try {
            var dictResult = await VaibifyApi.fdictGet(_fsRegistryUrl());
            var listAll = dictResult.listContainers || [];
            var dictMatch = listAll.find(function (c) {
                return c.sName === sName && c.sContainerId;
            });
            return dictMatch ? dictMatch.sContainerId : "";
        } catch (error) {
            return "";
        }
    }

    async function _fdictWaitForContainerReady(sContainerId) {
        var iMaxAttempts = 60;
        var iIntervalMs = 2000;
        var dictLast = null;
        for (var iAttempt = 0; iAttempt < iMaxAttempts; iAttempt++) {
            try {
                var dictResult = await VaibifyApi.fdictGet(
                    "/api/containers/"
                    + encodeURIComponent(sContainerId) + "/ready"
                );
                dictLast = dictResult;
                var sStatus = dictResult.sStatus || "";
                if (sStatus === "stalled") return dictResult;
                if (sStatus === "failed") return dictResult;
                if (dictResult.bReady) return dictResult;
            } catch (error) {
                /* container may not be fully started yet */
            }
            await new Promise(function (fnResolve) {
                setTimeout(fnResolve, iIntervalMs);
            });
        }
        return dictLast || {
            bReady: false, sStatus: "timeout",
            sReason: "Container did not become ready in time.",
            saWarnings: [], iWarningCount: 0,
        };
    }

    function _fnSurfaceReadinessOutcome(
        dictReadiness, sContainerId, sContainerName
    ) {
        _sReadinessBannersContainerId = sContainerId || "";
        var sResolvedName = sContainerName
            || (dictReadiness && dictReadiness.dictNetwork
                && dictReadiness.dictNetwork.sName)
            || "";
        _fnRenderBuildWarningsBanner(
            (dictReadiness && dictReadiness.saWarnings) || [],
            (dictReadiness && dictReadiness.listParsedWarnings) || [],
            sResolvedName
        );
        _fnRenderConfigurationDriftBanner(
            (dictReadiness && dictReadiness.listConfigurationDrift) || []
        );
        _fnRenderPinnedEnvironmentDriftBanner(
            (dictReadiness && dictReadiness.listPinnedEnvironmentDrift) || []
        );
        _fnRenderResourceLimitDriftBanner(
            (dictReadiness && dictReadiness.listResourceLimitDrift) || []
        );
        _fnRenderResourceAdvisoryBanner(
            (dictReadiness && dictReadiness.listResourceAdvisories) || []
        );
        _fnRenderNetworkBanner(
            (dictReadiness && dictReadiness.dictNetwork) || null
        );
        if (!dictReadiness) return;
        var sStatus = dictReadiness.sStatus || "";
        if (sStatus === "failed") {
            _fnShowReadinessFailureBanner(dictReadiness);
            return;
        }
        if (sStatus === "stalled") {
            _fnShowReadinessStalledBanner();
            return;
        }
        if (sStatus === "stale-image"
                || sStatus === "stale-version") {
            _fnShowStaleImageBanner(dictReadiness);
            return;
        }
        var listWarnings = dictReadiness.saWarnings || [];
        if (listWarnings.length > 0) {
            _fnShowReadinessWarningBanner(listWarnings);
        }
    }

    function _fnRenderConfigurationDriftBanner(listLines) {
        /* Rendered from the server's verdict, never re-derived here.
           The server compares the fingerprint stamped on the running
           container with one computed from vaibify.yml as it is now,
           and answers with NO lines for anything it could not
           establish -- so an empty list means "no drift or nothing
           determined", and the banner is simply absent. The x hides it
           for THIS visit only, as it does for the build warnings
           beside it: the condition does not go away by being
           acknowledged, so it renders again the next time the
           container is opened while it is still true, and it goes
           away of its own accord once the rebuild it asks for lands.
           A researcher who has read it must not have to stare at it
           (researcher-reported, 2026-09-28). */
        var elBanner = document.getElementById(
            "configurationDriftBanner");
        if (!elBanner) return;
        if (!listLines || listLines.length === 0) {
            elBanner.style.display = "none";
            elBanner.innerHTML = "";
            return;
        }
        elBanner.innerHTML =
            '<div class="build-warnings-banner-header">' +
            '<span>This container is running an older version of ' +
            'your environment</span>' +
            '<button type="button" ' +
            'class="build-warnings-banner-dismiss" ' +
            'id="btnDismissConfigurationDrift" ' +
            'aria-label="Hide this notice until the container is ' +
            'next opened">×</button>' +
            '</div>' +
            '<ul class="build-warnings-banner-list">' +
            listLines.map(function (sLine) {
                return "<li>"
                    + VaibifyUtilities.fnEscapeHtml(sLine)
                    + "</li>";
            }).join("") +
            '</ul>';
        elBanner.style.display = "block";
        var elDismiss = document.getElementById(
            "btnDismissConfigurationDrift");
        if (elDismiss) {
            elDismiss.addEventListener("click", function () {
                elBanner.style.display = "none";
                elBanner.innerHTML = "";
            });
        }
        VaibifyNoticeBanners.fnAttachHelpButton(
            elBanner, "configurationDriftBanner");
    }

    function _fsNetworkBannerSentence(dictNetwork) {
        /* What the container IS, from the server's assessment, beside
           what the file asks for; the row never re-derives either. */
        var sMode = dictNetwork.sMode || "unknown";
        var sState = dictNetwork.sContainerState || "unknown";
        if (sState === "unknown") {
            return sMode === "unstated"
                ? "vaibify.yml names no network mode; add one line " +
                  "(networkMode: web, allowlist, isolated or open) " +
                  "before the container is created again."
                : "Network mode: " + sMode + " (network state could " +
                  "not be read).";
        }
        if (dictNetwork.bFileAgrees === false) {
            return "This container was created " + sState + "; " +
                (sMode === "unstated"
                    ? "vaibify.yml now names no network mode; add one and " +
                      "recreate the container to apply it."
                    : "vaibify.yml now asks for " + sMode + "; recreate " +
                      "the container to apply it.") +
                (sState === "open"
                    ? " Until then anything in this container may reach " +
                      "services on this computer and your network."
                    : "");
        }
        if (sState === "open") {
            return "Network mode: open. Anything in this container may " +
                "reach services on this computer and your network.";
        }
        return "Network mode: " + sMode + " (" + sState + ").";
    }

    function _fbNetworkNeedsAttention(dictNetwork) {
        /* The row is for something the researcher can act on or must
           know, never for a normal state: a sealed project whose proxy
           is running with nothing refused, an isolated project, and a
           container whose state could not be read under a stated mode
           show nothing (a web-mode project walking the quickstart used
           to see "Network mode: web (network proxy running) Nothing
           refused recently" above its steps, researcher-reported,
           2026-11-05). What remains: an open container (what it can
           reach), a container that disagrees with its file, a file that
           names no mode, a proxy that is down or unreadable, and hosts
           the proxy refused, which carry the Allow host action. */
        if (!dictNetwork) return false;
        if (dictNetwork.bFileAgrees === false &&
                dictNetwork.sContainerState !== "unknown") return true;
        if (dictNetwork.sContainerState === "open") return true;
        if (dictNetwork.sMode === "unstated") return true;
        if (dictNetwork.bSealed !== true) return false;
        if (dictNetwork.sHubPinMismatch) return true;
        return dictNetwork.sProxyState !== "running" ||
            (dictNetwork.listRefused || []).length > 0;
    }

    function _fnRenderNetworkBanner(dictNetwork, bAskedFor) {
        /* The server's facts about the network: the file's mode, the
           container's assessed state (ruling D1 revised: an open
           container is said to be open, whatever the file says now),
           and for a sealed project whether the proxy sidecar is up and
           what it refused (ruling D8). A proxy that is down is said in
           so many words; nothing here is re-derived, and a normal state
           renders nothing unless the researcher asked for it through
           View > Network Status. The x hides exactly the payload it was
           shown, in this view: a different answer from the server, or
           the next open, shows the row again. */
        var elBanner = document.getElementById("networkBanner");
        if (!elBanner) return;
        var sContentKey = VaibifyNoticeBanners.fsBuildContentKey(dictNetwork);
        if (bAskedFor) {
            VaibifyNoticeBanners.fnForgetDismissal(_S_NETWORK_BANNER_KEY);
        } else if (!_fbNetworkNeedsAttention(dictNetwork) ||
                VaibifyNoticeBanners.fbIsDismissed(
                    _S_NETWORK_BANNER_KEY, sContentKey)) {
            elBanner.style.display = "none";
            elBanner.innerHTML = "";
            return;
        }
        elBanner.innerHTML = _fsBuildNetworkBannerMarkup(dictNetwork, bAskedFor);
        _fnAttachNetworkBannerControls(elBanner, dictNetwork, sContentKey);
        elBanner.style.display = "block";
    }

    function _fsNetworkBannerHeader(sText) {
        return '<div class="build-warnings-banner-header"><span>' +
            VaibifyUtilities.fnEscapeHtml(sText) + '</span></div>';
    }

    function _fsBuildNetworkBannerMarkup(dictNetwork, bAskedFor) {
        if (!dictNetwork) {
            return _fsNetworkBannerHeader(
                "This container's network state could not be read just now.");
        }
        if (dictNetwork.bSealed !== true) {
            return _fsNetworkBannerHeader(_fsNetworkBannerSentence(dictNetwork));
        }
        var listRefused = dictNetwork.listRefused || [];
        var sState = dictNetwork.sProxyState || "unknown";
        var sStateText = sState === "running"
            ? "network proxy running"
            : (sState === "unknown" ? "network proxy state could not be read"
                : "network proxy down: nothing in the container reaches " +
                  "the network until the container is started again");
        var sDisagreement = dictNetwork.bFileAgrees === false &&
            dictNetwork.sContainerState !== "unknown"
            ? '<p class="build-warnings-banner-list">' +
              VaibifyUtilities.fnEscapeHtml(
                  _fsNetworkBannerSentence(dictNetwork)) + '</p>'
            : "";
        /* The server's sentence, naming the port the proxy serves and
           this dashboard's port, when they differ: every call the
           container's agent makes is refused until they agree. */
        var sHubPinMismatch = dictNetwork.sHubPinMismatch
            ? '<p class="build-warnings-banner-list network-hub-pin-mismatch">' +
              VaibifyUtilities.fnEscapeHtml(dictNetwork.sHubPinMismatch) +
              '</p>'
            : "";
        /* "Nothing refused" is a claim about the proxy's recent log, so
           it is made only when the proxy is running and the log could
           be read: an empty list from a proxy that is down proves
           nothing. */
        var sNothingRefused = bAskedFor && sState === "running"
            ? '<p class="build-warnings-banner-list">Nothing refused ' +
              'recently.</p>'
            : "";
        return _fsNetworkBannerHeader(
                "Network mode: " + dictNetwork.sMode + " (" + sStateText + ")") +
            sDisagreement + sHubPinMismatch +
            (listRefused.length
                ? '<ul class="build-warnings-banner-list">' +
                  listRefused.map(function (dictEntry) {
                      var sHost = dictEntry.sHost + ":" + dictEntry.iPort;
                      /* The hub's host is never judged by the allowlist,
                         so the server marks its refusals not allowable
                         and no button offers a remedy that changes
                         nothing. */
                      var sAllowButton = dictEntry.bAllowable === false
                          ? ""
                          : ' <button type="button" class="btn ' +
                            'btn-allow-network-host" data-host="' +
                            VaibifyUtilities.fnEscapeHtml(sHost) +
                            '">Allow host</button>';
                      return "<li>Refused " + dictEntry.iCount + "\u00d7: " +
                          VaibifyUtilities.fnEscapeHtml(sHost) + " (" +
                          VaibifyUtilities.fnEscapeHtml(dictEntry.sReason || "") +
                          ')' + sAllowButton + '</li>';
                  }).join("") + '</ul>'
                : sNothingRefused);
    }

    function _fnAttachNetworkBannerControls(elBanner, dictNetwork, sContentKey) {
        var elDismiss = VaibifyNoticeBanners.felementBuildDismissButton(
            _S_NETWORK_BANNER_KEY, sContentKey, function () {
                elBanner.style.display = "none";
                elBanner.innerHTML = "";
            });
        elDismiss.id = "btnDismissNetwork";
        elBanner.querySelector(".build-warnings-banner-header")
            .appendChild(elDismiss);
        VaibifyNoticeBanners.fnAttachHelpButton(elBanner, _S_NETWORK_BANNER_KEY);
        elBanner.querySelectorAll(".btn-allow-network-host").forEach(
            function (elButton) {
                elButton.addEventListener("click", function () {
                    _fnAllowNetworkHost(dictNetwork.sName, elButton.dataset.host);
                });
            });
    }

    async function fnShowNetworkStatusOnDemand() {
        /* Asked of the server now, never replayed from the answer the
           container gave when it was opened: what the proxy refused
           since then is exactly what the researcher is asking about. */
        var sContainerId = _sReadinessBannersContainerId;
        if (!sContainerId) return;
        var dictReadiness;
        try {
            dictReadiness = await VaibifyApi.fdictGet(
                "/api/containers/" + encodeURIComponent(sContainerId) +
                "/ready");
        } catch (error) {
            VaibifyDiagnosis.fnReportFailureFromError(error);
            return;
        }
        if (sContainerId !== _sReadinessBannersContainerId) return;
        var dictNetwork = (dictReadiness && dictReadiness.dictNetwork) || null;
        _fnRenderNetworkBanner(dictNetwork, true);
    }

    async function _fnAllowNetworkHost(sName, sHost) {
        try {
            var dictAnswer = await VaibifyApi.fdictPost(
                "/api/containers/" + encodeURIComponent(sName)
                + "/network/allow-host", {sHost: sHost});
            VaibifyApp.fnShowToast(
                "Allowed " + sHost + "; it takes effect when the container " +
                "is started again. Allowed hosts: " +
                ((dictAnswer || {}).listAllowedHosts || []).join(", "),
                "success");
        } catch (error) {
            VaibifyDiagnosis.fnReportFailureFromError(error);
        }
    }

    function _fnRenderPinnedEnvironmentDriftBanner(listSentences) {
        /* The server's sentences for a container running the author's
           pinned image whose settings differ from the ones that image
           was built from, never a comparison of its own. Its own
           banner: the image is not out of date, and the rebuild the
           drift banner offers would replace the author's environment. */
        _fnRenderSentenceBanner(
            "pinnedEnvironmentDriftBanner",
            "btnDismissPinnedEnvironmentDrift",
            "This environment's settings differ from the author's " +
            "pinned image", listSentences);
    }

    function _fnRenderResourceLimitDriftBanner(listSentences) {
        /* The server's sentences about running CPU and memory limits
           that differ from the project's settings, never a comparison
           of its own. No sentences means "no difference, or nothing
           determined", and the banner is absent. Its own banner: a
           limit takes effect at the next start, so it is neither a
           start warning nor an image older than its file. */
        _fnRenderSentenceBanner(
            "resourceLimitDriftBanner", "btnDismissResourceLimitDrift",
            "This container's CPU or memory limits differ from its " +
            "settings", listSentences);
    }

    function _fnRenderResourceAdvisoryBanner(listSentences) {
        /* The server's advice that an AI agent may need more memory
           than the project's limit gives it. Advice, not a refusal,
           and recomputed on every readiness answer, so raising the
           limit clears it. */
        _fnRenderSentenceBanner(
            "resourceAdvisoryBanner", "btnDismissResourceAdvisory",
            "This project's memory limit may be small for an AI agent",
            listSentences);
    }

    function _fnRenderSentenceBanner(
        sBannerId, sDismissId, sHeading, listSentences,
    ) {
        /* A banner of the server's own sentences, one per line. No
           sentences, no banner. The x hides it for this visit only,
           like the banners beside it. */
        var elBanner = document.getElementById(sBannerId);
        if (!elBanner) return;
        elBanner.textContent = "";
        if (!listSentences || !listSentences.length) {
            elBanner.style.display = "none";
            return;
        }
        var elHeader = document.createElement("div");
        elHeader.className = "build-warnings-banner-header";
        var elHeading = document.createElement("span");
        elHeading.textContent = sHeading;
        var elDismiss = document.createElement("button");
        elDismiss.type = "button";
        elDismiss.className = "build-warnings-banner-dismiss";
        elDismiss.id = sDismissId;
        elDismiss.setAttribute("aria-label",
            "Hide this notice until the container is next opened");
        elDismiss.textContent = "×";
        elDismiss.addEventListener("click", function () {
            elBanner.style.display = "none";
            elBanner.textContent = "";
        });
        elHeader.appendChild(elHeading);
        elHeader.appendChild(
            VaibifyNoticeBanners.felementBuildHelpButton(sBannerId));
        elHeader.appendChild(elDismiss);
        var elList = document.createElement("ul");
        elList.className = "build-warnings-banner-list";
        listSentences.forEach(function (sSentence) {
            var elItem = document.createElement("li");
            elItem.textContent = sSentence;
            elList.appendChild(elItem);
        });
        elBanner.appendChild(elHeader);
        elBanner.appendChild(elList);
        elBanner.style.display = "block";
    }

    function _fnRenderBuildWarningsBanner(
        listWarnings, listParsedWarnings, sContainerName
    ) {
        var elBanner = document.getElementById("buildWarningsBanner");
        if (!elBanner) return;
        VaibifyHostAgent.fnRememberBuildWarnings(
            listWarnings && listWarnings.length ? listParsedWarnings : []);
        if (!listWarnings || listWarnings.length === 0) {
            elBanner.style.display = "none";
            elBanner.innerHTML = "";
            return;
        }
        var sLabel = listWarnings.length === 1
            ? "1 build warning"
            : listWarnings.length + " build warnings";
        elBanner.innerHTML =
            '<div class="build-warnings-banner-header">' +
            '<span>' + VaibifyUtilities.fnEscapeHtml(sLabel)
            + ' from the most recent container start</span>' +
            '<button type="button" '
            + 'class="build-warnings-banner-dismiss" '
            + 'id="btnDismissBuildWarnings" '
            + 'aria-label="Dismiss build warnings">×</button>' +
            '</div>' +
            '<ul class="build-warnings-banner-list"></ul>';
        var elList = elBanner.querySelector(".build-warnings-banner-list");
        VaibifyConfigPatch.fnRenderWarningItems(
            elList, listWarnings, listParsedWarnings,
            sContainerName || "", fnRebuildContainer
        );
        elBanner.style.display = "block";
        var elDismiss = document.getElementById(
            "btnDismissBuildWarnings"
        );
        if (elDismiss) {
            elDismiss.addEventListener("click", function () {
                elBanner.style.display = "none";
                elBanner.innerHTML = "";
            });
        }
        VaibifyNoticeBanners.fnAttachHelpButton(
            elBanner, "buildWarningsBanner");
    }

    function _fnShowStaleImageBanner(dictReadiness) {
        var sReason = dictReadiness.sReason
            || "Container image is out of date. Rebuild via kebab menu.";
        VaibifyApp.fnShowToast(sReason, "warning");
    }

    function _fnShowReadinessFailureBanner(dictReadiness) {
        var sReason = dictReadiness.sReason || "Unknown failure.";
        var sMessage =
            "Container start failed: " + sReason +
            " Run `vaibify stop && vaibify build && vaibify start`.";
        VaibifyApp.fnShowToast(sMessage, "error");
    }

    function _fnShowReadinessStalledBanner() {
        VaibifyApp.fnShowToast(
            "Container is running but not responding to exec. " +
            "Try `vaibify stop && vaibify start`.",
            "error",
        );
    }

    function _fnShowReadinessWarningBanner(listWarnings) {
        var iCount = listWarnings.length;
        var sLabel = iCount === 1 ? "1 warning" : iCount + " warnings";
        var sJoined = listWarnings.map(function (sLine) {
            return "- " + sLine;
        }).join("\n");
        VaibifyApp.fnShowToast(
            "Container started with " + sLabel + ":\n" + sJoined,
            "warning",
        );
    }

    function _fnShowInitializingOverlay() {
        var elOverlay = document.getElementById("modalInitializing");
        if (elOverlay) elOverlay.style.display = "flex";
    }

    function _fnHideInitializingOverlay() {
        var elOverlay = document.getElementById("modalInitializing");
        if (elOverlay) elOverlay.style.display = "none";
    }

    async function fnConnectToContainerByName(sName) {
        var sContainerId = await fsResolveContainerId(sName);
        if (!sContainerId) {
            VaibifyApp.fnShowToast(
                "Container not found for " + sName, "error");
            return;
        }
        fnConnectToContainer(sContainerId);
    }

    function _fsContainerNameById(sId) {
        var el = document.querySelector(
            '.container-tile[data-container-id="' + sId + '"]' +
            ' .container-tile-name'
        );
        return el ? el.textContent : sId.substring(0, 12);
    }

    function _fsContainerModeById(sId) {
        /* Read back off the tile the registry listing rendered, so the
           project-list screen shows the mode the SERVER reported.
           Unknown ids (an unrecognized container) read as container,
           which is what they are. */
        var el = document.querySelector(
            '.container-tile[data-container-id="' + sId + '"]'
        );
        return (el && el.dataset.mode) || "container";
    }

    function _fsContainerDirectoryById(sId) {
        /* The host tile carries its directory in data-directory; the
           toolbar shows it because a host sandbox IS its directory. A
           container tile has none, and the empty string is correct
           there -- its toolbar shows the container name instead. */
        var el = document.querySelector(
            '.container-tile[data-container-id="' + sId + '"]'
        );
        return (el && el.dataset.directory) || "";
    }

    function _fbIsProjectById(sId) {
        /* The tile carries data-is-project from the registry truth. It
           gates the Files-panel "Convert to Project" affordance: a
           project that IS one already must not be offered the
           conversion. A container tile has no such attribute and reads
           false, which is harmless -- the Files button is host-only. */
        var el = document.querySelector(
            '.container-tile[data-container-id="' + sId + '"]'
        );
        return Boolean(el && el.dataset.isProject === "true");
    }

    async function fnConnectToContainer(sId) {
        /* The project list screen appears at once and the search of
           the container fills it in; waiting for the search first left
           the researcher on the previous screen with no sign that the
           click had registered. */
        if (sId !== _sReadinessBannersContainerId) {
            _fnSurfaceReadinessOutcome(null, "");
        }
        _sSelectedContainerId = sId;
        _sSelectedContainerName = _fsContainerNameById(sId);
        _sSelectedContainerDirectory = _fsContainerDirectoryById(sId);
        _bSelectedContainerIsProject = _fbIsProjectById(sId);
        VaibifyApp.fnApplyProjectMode(_fsContainerModeById(sId));
        VaibifyApp.fnShowWorkflowPicker(_sSelectedContainerName);
        VaibifyWorkflowManager.fnShowWorkflowListStatus(
            "Finding projects\u2026", true);
        try {
            var listWorkflows = await VaibifyApi.fdictGet(
                "/api/workflows/" + sId);
            fnRenderWorkflowList(listWorkflows, sId);
        } catch (error) {
            /* The screen's own refresh may have drawn the list while
               this search was in flight; its answer is newer, and a
               failure that arrives after it describes nothing on
               screen. Overwriting the cards with it left a researcher's
               click landing on nothing (Firefox lane, 2026-10-05). */
            if (!VaibifyWorkflowManager.fbWorkflowListAwaitsAnswer()) {
                return;
            }
            VaibifyWorkflowManager.fnShowWorkflowListStatus(
                "The project list could not be loaded.", false);
            VaibifyDiagnosis.fnReportFailureFromError(error);
        }
    }

    function fnRenderWorkflowList(listWorkflows, sId) {
        VaibifyWorkflowManager.fnRenderWorkflowList(
            listWorkflows, sId);
    }

    function fnCreateNewWorkflow() {
        VaibifyWorkflowManager.fnCreateNewWorkflow(
            _sSelectedContainerId);
    }

    function fnBindContainerLandingEvents() {
        document.getElementById("btnRefreshContainers").addEventListener(
            "click", function () {
                fnLoadContainers();
            }
        );
        document.getElementById("btnAddContainer").addEventListener(
            "click", fnOpenAddChoice
        );
        var elNewWindow = document.getElementById("btnNewVaibifyWindow");
        if (elNewWindow) {
            elNewWindow.addEventListener(
                "click", VaibifyUtilities.fnSpawnNewSession,
            );
        }
        document.getElementById("btnShowUnrecognized").addEventListener(
            "click", function () {
                var elList = document.getElementById("listUnrecognized");
                var bVisible = elList.style.display !== "none";
                elList.style.display = bVisible ? "none" : "";
                this.textContent = bVisible
                    ? "Show unrecognized containers"
                    : "Hide unrecognized containers";
            }
        );
        document.getElementById("btnHubHelp").addEventListener(
            "click", function () {
                VaibifyAbout.fnShowHubHelp(
                    "Environment hub \u2014 Help", _S_HUB_HELP);
            }
        );
        VaibifyRemnants.fnBindRemnantsGlyph();
        document.addEventListener("click", function () {
            document.querySelectorAll(".container-tile-menu").forEach(
                function (el) { el.style.display = "none"; }
            );
        });
        document.getElementById("btnBrowserBack").addEventListener(
            "click", VaibifyDirectoryBrowser.fnBrowserNavigateBack
        );
        document.getElementById("btnBrowserForward").addEventListener(
            "click", VaibifyDirectoryBrowser.fnBrowserNavigateForward
        );
    }

    function fnBindAddContainerModal() {
        document.getElementById("btnAddContainerCancel").addEventListener(
            "click", VaibifyDirectoryBrowser.fnHandleModalClose
        );
        document.getElementById("btnAddContainerConfirm").addEventListener(
            "click", VaibifyDirectoryBrowser.fnSelectDirectory
        );
        var elNewFolder = document.getElementById("btnDirectoryNewFolder");
        if (elNewFolder) {
            elNewFolder.addEventListener(
                "click", VaibifyDirectoryBrowser.fnPromptCreateFolder
            );
        }
        fnBindAddChoiceModal();
        VaibifyWorkflowManager.fnBindCreateWizardModal();
        VaibifyNewWorkflowWizard.fnBindEventHandlers();
    }

    /* The environment kind chosen on stage 1, carried into stage 2.
       "" means stage 1 is still on screen. */
    var _sChosenEnvironmentKind = "";

    function fnOpenAddChoice() {
        _fnShowAddChoiceStage("");
        document.getElementById("modalAddChoice").style.display = "flex";
    }

    function _fnShowAddChoiceStage(sKind) {
        /* One dialog, two stages: stage 1 asks WHERE the work runs,
           stage 2 asks how the project gets here. The host tier used to
           be a third card on stage 1, which put "Add Container" over a
           choice between a container and not-a-container. Both kinds
           now take the same second stage, and the disclosure appears
           with the host kind -- before any directory is chosen. */
        _sChosenEnvironmentKind = sKind;
        document.getElementById("addChoiceCards").style.display =
            sKind ? "none" : "";
        document.getElementById("addChoiceHowStage").style.display =
            sKind ? "" : "none";
        document.getElementById("addChoiceHostNote").style.display =
            sKind === "host" ? "" : "none";
        _fnSetAddChoiceTitle(sKind);
    }

    function _fnSetAddChoiceTitle(sKind) {
        /* The title carries the chosen kind, so the second stage never
           asks a researcher to remember which branch they took. */
        var elTitle = document.getElementById("addChoiceTitle");
        if (!elTitle) return;
        if (!sKind) {
            elTitle.textContent = "Add Environment";
            return;
        }
        elTitle.textContent = "Add Environment — " + (
            sKind === "host" ? "This machine" : "Container"
        );
    }

    function _fnCloseAddChoice() {
        document.getElementById("modalAddChoice").style.display = "none";
        _fnShowAddChoiceStage("");
    }

    function fnBindAddChoiceModal() {
        document.getElementById("btnAddChoiceCancel").addEventListener(
            "click", _fnCloseAddChoice
        );
        _fnBindAddChoiceCard("btnChoiceAddExisting", "existing");
        _fnBindAddChoiceCard("btnChoiceCreateNew", "create");
        _fnBindEnvironmentKindCard("btnChoiceKindContainer", "container");
        _fnBindEnvironmentKindCard("btnChoiceKindHost", "host");
        /* The third kind is a stranger's result, not a place work runs,
           so it takes no second stage: it closes this dialog and opens
           its own, which asks for the source first. */
        document.getElementById("btnChoiceKindReproduce").addEventListener(
            "click", function () {
                _fnCloseAddChoice();
                VaibifyReproducePublished.fnOpen();
            }
        );
        VaibifyReproducePublished.fnBind();
        var elHelp = document.getElementById("btnAddChoiceHelp");
        if (elHelp) {
            elHelp.addEventListener("click", _fnShowAddChoiceHelp);
        }
    }

    function _fnBindEnvironmentKindCard(sElementId, sKind) {
        document.getElementById(sElementId).addEventListener(
            "click", function () { _fnShowAddChoiceStage(sKind); }
        );
    }

    function _fnBindAddChoiceCard(sElementId, sPath) {
        /* The kind is read at CLICK time, not bound at wiring time:
           one pair of cards now serves both kinds, so the mode is
           whatever stage 1 last chose. */
        document.getElementById(sElementId).addEventListener(
            "click", function () {
                var sMode = _sChosenEnvironmentKind || "container";
                _fnCloseAddChoice();
                if (sPath === "existing") {
                    VaibifyDirectoryBrowser.fnOpenDirectoryBrowser(sMode);
                    return;
                }
                VaibifyWorkflowManager.fnOpenCreateWizard(sMode);
            }
        );
    }

    function _fnShowAddChoiceHelp() {
        VaibifyModals.fnShowInfoModal(
            "Add Environment — Help", _S_ADD_CHOICE_HELP);
        var elInfo = document.getElementById("modalInfo");
        if (elInfo) elInfo.style.zIndex = "1200";
    }

    var _S_HUB_HELP =
        '<details class="hub-help-section">' +
        '<summary>Creating an environment</summary>' +
        '<p>Press <strong>+</strong> and choose where the work runs: a ' +
        '<strong>Container</strong> (Docker; reproducible and attestable) ' +
        'or <strong>This machine</strong> (no container; immediate, but ' +
        'with your full user authority). Then <strong>Add Existing</strong> ' +
        'points at a directory that already has a <code>vaibify.yml</code>, ' +
        'and <strong>Create New</strong> writes one. The <strong>?</strong> ' +
        'in that dialog explains each choice in full.</p>' +
        '<p>A new container environment appears as a tile that is ' +
        '<em>not built</em>. Click the tile to build its image and open ' +
        'it; the first build takes minutes to hours. Afterwards, the ' +
        'tile\'s \u22ee menu offers Start, Stop, Restart and Rebuild, ' +
        'and \u2699 holds its resource limits.</p>' +
        '</details><details class="hub-help-section">' +
        '<summary>Legend</summary>' +
        '<div class="hub-help-legend">' +
        '<p><span class="status-dot status-running"></span> running ' +
        '&nbsp; <span class="status-dot status-stopped"></span> stopped ' +
        '&nbsp; <span class="status-dot status-not-built"></span> not built ' +
        '&nbsp; <span class="status-dot status-host-ready"></span> ready ' +
        '(this machine) &nbsp; <span class="status-dot status-missing">' +
        '</span> directory missing. Hover a tile to see what clicking ' +
        'it does.</p>' +
        '<p><span class="containment-chip containment-chip--contained">' +
        'contained</span> runs in a container &nbsp; ' +
        '<span class="containment-chip containment-chip--direct">' +
        'uncontained</span> runs on this machine &nbsp; ' +
        '<span class="containment-chip containment-chip--held">held by ' +
        'this tab</span> this tab holds it (open it, or Release from ' +
        '\u22ee) &nbsp; <span class="containment-chip ' +
        'containment-chip--quarantined">quarantined</span> blocked until ' +
        'reconciled; click the chip to see why &nbsp; <span ' +
        'class="containment-chip containment-chip--unproven">outside ' +
        'command</span> something Vaibify did not start ran inside; ' +
        'click the chip to see what</p>' +
        '<p>A greyed tile is open in another tab or another vaibify ' +
        'window; hover it to read which. \u21bb refreshes the list, ' +
        '\u29C9 opens a second vaibify window for working in two ' +
        'environments at once.</p></div>' +
        '</details><details class="hub-help-section">' +
        '<summary>Troubleshooting</summary>' +
        '<p><strong>Docker is unavailable.</strong> The banner names the ' +
        'command that usually fixes it; run it, then click Retry. If that ' +
        'does not work, run <code>vaibify doctor</code> in a terminal, ' +
        'which reads the failed attempt\'s log.</p>' +
        '<p><strong>vaibify\'s server is not answering.</strong> This ' +
        'page could not reach vaibify itself, so Docker was not checked. ' +
        'Start <code>vaibify</code> again; it opens a fresh dashboard.</p>' +
        '<p><strong>One environment per browser tab.</strong> Starting ' +
        'or opening an environment claims it for this tab, so starting a ' +
        'second one is refused until the first is released. Accept the ' +
        'offer to release it, choose Release from the held tile\'s ' +
        '\u22ee menu, or open a second vaibify window.</p>' +
        '<p><strong>A tile says not built.</strong> Click it to build; ' +
        'Start alone cannot create a container from an image that does ' +
        'not exist.</p>' +
        '<p><strong>Something failed.</strong> Every failure toast ends ' +
        'with <em>Click to run a diagnosis</em>: it runs the checks of ' +
        '<code>vaibify doctor</code> on this machine and shows each ' +
        'finding with its remedy.</p>' +
        '</details><details class="hub-help-section">' +
        '<summary>Needs your attention</summary>' +
        '<p>An orange <strong>\u26A0</strong> in this header means vaibify ' +
        'found something left over on this machine that it could not ' +
        'clean up by itself: a shell in a container that no window ' +
        'opened, a keep-alive no window holds, a container the test ' +
        'suite made, or a container running without an init process. ' +
        'Click it to read the evidence for each item. <em>Proven</em> ' +
        'items are ones vaibify itself launched; <em>possibly</em> ' +
        'items may be yours, so read before removing. A red ' +
        '<strong>\u26A0</strong> means something is blocked: Docker ' +
        'work this machine cannot do until its setup changes (its ' +
        '<em>Set up Docker</em> button shows the step), or one of the ' +
        'automatic cleanups could not run; the panel says which and ' +
        'what to do.</p>' +
        '</details>';

    var _S_ADD_CHOICE_HELP =
        '<p>An <strong>environment</strong> is a place your projects ' +
        'run. Adding one takes two steps: first where it runs, then ' +
        'whether the project already exists.</p>' +
        '<p><strong>Container</strong> &mdash; vaibify builds a Docker ' +
        'image from your <code>vaibify.yml</code> and runs every step ' +
        'inside it. The environment is pinned and rebuildable, which ' +
        'is what lets a result reach reproducibility Level 3 and what ' +
        'lets vaibify attest that an AI agent changed only what it ' +
        'says it changed. Requires Docker, and the first build takes ' +
        'minutes to hours.</p>' +
        '<p><strong>This machine</strong> &mdash; vaibify runs your ' +
        'steps directly, with no container. There is nothing to build, ' +
        'so you can start immediately, and it is the right choice for ' +
        'experimentation. In exchange the commands run with your full ' +
        'user authority &mdash; your files, your network, your stored ' +
        'credentials &mdash; and vaibify cannot reach Level 3 or ' +
        'provide Supervised attribution for that project. You are ' +
        'shown this again, in full, before you open one.</p>' +
        '<p><strong>Add Existing</strong> &mdash; point vaibify at a ' +
        'directory that already contains a <code>vaibify.yml</code>: ' +
        'one a collaborator shared, one you cloned from GitHub, or one ' +
        'you registered before and removed. The existing config is ' +
        'read, never overwritten.</p>' +
        '<p><strong>Create New</strong> &mdash; the wizard writes a ' +
        'fresh <code>vaibify.yml</code>. You pick a directory, a ' +
        'starter template and a name; a container environment also ' +
        'asks about features and packages, which a host one has no ' +
        'use for.</p>' +
        '<p><strong>Reproduce a published project</strong> &mdash; not ' +
        'a place work runs but somebody else\'s finished result. Give ' +
        'its clone URL, or a clean clone under your home directory; ' +
        'vaibify stages one commit, checks it is reproduction-ready, ' +
        'obtains the container image the author pinned, re-runs every ' +
        'step in a shadow container with no network and no credentials, ' +
        'compares the bytes inside it, and writes a reproduction report ' +
        'under your home. Nothing is written into the project, no tile ' +
        'is added, and the shadow is destroyed when the comparison is ' +
        'made. Requires Docker.</p>' +
        '<p>The choice is not permanent in the sense that matters: ' +
        'the same directory can be registered as a container ' +
        'environment later, and starting on this machine is a ' +
        'reasonable way to begin.</p>';

    function fsGetSelectedContainerId() {
        return _sSelectedContainerId;
    }

    function fsGetSelectedContainerName() {
        return _sSelectedContainerName;
    }

    function fsGetSelectedContainerDirectory() {
        return _sSelectedContainerDirectory;
    }

    function fbGetSelectedContainerIsProject() {
        return _bSelectedContainerIsProject;
    }

    return {
        fnShowNetworkStatusOnDemand: fnShowNetworkStatusOnDemand,
        fnLoadContainers: fnLoadContainers,
        fnRefreshContainerHub: fnRefreshContainerHub,
        fnConnectToContainer: fnConnectToContainer,
        fbClaimContainer: fbClaimContainer,
        fdictClaimContainer: fdictClaimContainer,
        fsResolveContainerId: fsResolveContainerId,
        fnBindContainerLandingEvents: fnBindContainerLandingEvents,
        fnBindAddContainerModal: fnBindAddContainerModal,
        fnOpenAddChoice: fnOpenAddChoice,
        fnBindAddChoiceModal: fnBindAddChoiceModal,
        fnCreateNewWorkflow: fnCreateNewWorkflow,
        fsGetSelectedContainerId: fsGetSelectedContainerId,
        fsGetSelectedContainerName: fsGetSelectedContainerName,
        fsGetSelectedContainerDirectory: fsGetSelectedContainerDirectory,
        fbGetSelectedContainerIsProject: fbGetSelectedContainerIsProject,
        fnReleaseClaim: fnReleaseClaim,
        fdictReleaseClaimOutcome: fdictReleaseClaimOutcome,
        fbStartContainer: fbStartContainer,
        fnCancelStartContainer: fnCancelStartContainer,
        fnResumeInterruptedStart: fnResumeInterruptedStart,
        fnBuildContainer: fnBuildContainer,
        fnAcquireImage: fnAcquireImage,
        fnSurfaceReadinessOutcome: _fnSurfaceReadinessOutcome,
        fnShowContainerSettings: fnShowContainerSettings,
        fnRetryDockerStatus: _fnRetryDockerStatus,
    };
})();
