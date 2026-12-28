/* Vaibify — Modal/dialog utilities */

var VaibifyModals = (function () {
    "use strict";

    var fnEscapeHtml = VaibifyUtilities.fnEscapeHtml;
    var fsSanitizeErrorForUser = VaibifyUtilities.fsSanitizeErrorForUser;

    function fnShowConfirmModal(sTitle, sMessage, fnOnConfirm, dictDetails) {
        var elExisting = document.getElementById("modalConfirm");
        if (elExisting) elExisting.remove();
        var elModal = document.createElement("div");
        elModal.id = "modalConfirm";
        elModal.className = "modal-overlay";
        elModal.style.display = "flex";
        elModal.innerHTML =
            '<div class="modal">' +
            '<h2>' + fnEscapeHtml(sTitle) + '</h2>' +
            '<p style="white-space:pre-wrap;margin-bottom:16px">' +
            fnEscapeHtml(sMessage) + '</p>' +
            _fsBuildPendingSentence(dictDetails) +
            _fsBuildConfirmDetails(dictDetails) +
            _fsBuildConfirmCheckbox(dictDetails) +
            '<div class="modal-actions">' +
            '<button class="btn" id="btnConfirmCancel">' +
            fnEscapeHtml(
                (dictDetails && dictDetails.sCancelLabel) || "Cancel") +
            '</button>' +
            '<button class="btn btn-primary" ' +
            'id="btnConfirmOk">' +
            fnEscapeHtml(
                (dictDetails && dictDetails.sConfirmLabel) || "Confirm") +
            '</button>' +
            '</div></div>';
        document.body.appendChild(elModal);
        if (dictDetails && typeof dictDetails.fnOnMount === "function") {
            dictDetails.fnOnMount(elModal);
        }
        _fnResolvePendingSentence(elModal, dictDetails);
        document.getElementById("btnConfirmCancel").addEventListener(
            "click", function () {
                // Declining can have consequences of its own -- the
                // host warning's "Go back" must release the lease the
                // claim just took, or the project stays held by a tab
                // that never opened it. Callers without an
                // fnOnCancel are unaffected.
                elModal.remove();
                if (dictDetails && dictDetails.fnOnCancel) {
                    dictDetails.fnOnCancel();
                }
            }
        );
        document.getElementById("btnConfirmOk").addEventListener(
            "click", function () {
                // Read the optional checkbox BEFORE the modal leaves
                // the DOM. Callers without sCheckboxLabel receive
                // false and existing ones ignore the argument, so
                // every current call site behaves identically.
                var elCheckbox = document.getElementById(
                    "checkboxConfirmModal");
                var bCheckboxChecked =
                    !!(elCheckbox && elCheckbox.checked);
                elModal.remove();
                fnOnConfirm(bCheckboxChecked);
            }
        );
    }

    /* A sentence the server must supply before the researcher may
       confirm (dictDetails.fpromisePendingSentence, a function that
       returns a promise of it). The dialog opens on sPendingText with
       Confirm disabled and enables it only once the sentence is on
       screen, so nobody acts on an interim text. A request that fails
       shows sPendingFailureText and still enables Confirm: the answer
       informs the action, it never blocks it. */
    function _fsBuildPendingSentence(dictDetails) {
        if (!dictDetails || !dictDetails.fpromisePendingSentence) return "";
        return '<p id="confirmModalPendingSentence" ' +
            'style="white-space:pre-wrap;margin-bottom:16px">' +
            fnEscapeHtml(dictDetails.sPendingText || "") + '</p>';
    }

    function _fnResolvePendingSentence(elModal, dictDetails) {
        if (!dictDetails || !dictDetails.fpromisePendingSentence) return;
        var elOk = elModal.querySelector("#btnConfirmOk");
        var elSentence = elModal.querySelector(
            "#confirmModalPendingSentence");
        elOk.disabled = true;
        function fnShow(sSentence) {
            elSentence.textContent = sSentence;
            elOk.disabled = false;
        }
        dictDetails.fpromisePendingSentence().then(function (sSentence) {
            fnShow(sSentence || dictDetails.sPendingFailureText || "");
        }, function () {
            fnShow(dictDetails.sPendingFailureText || "");
        });
    }

    function fnShowTypedConfirmModal(dictOptions) {
        /* A confirmation the researcher has to WRITE, for the actions
           whose blast radius a stray Return cannot be allowed to reach.
           dictOptions: sTitle, sMessage, saConsequences (bullet lines),
           sPhrase (typed exactly), sConfirmLabel, fnOnConfirm.

           The phrase is shown, never prefilled, and the button stays
           disabled until the field matches it character for character
           after trimming. Enter does NOT submit: on a dialog whose
           whole purpose is to interrupt a reflex, a keyboard shortcut
           to finish is the reflex. */
        var elExisting = document.getElementById("modalTypedConfirm");
        if (elExisting) elExisting.remove();
        var elModal = document.createElement("div");
        elModal.id = "modalTypedConfirm";
        elModal.className = "modal-overlay";
        elModal.style.display = "flex";
        elModal.innerHTML =
            '<div class="modal">' +
            '<h2>' + fnEscapeHtml(dictOptions.sTitle) + '</h2>' +
            '<p style="white-space:pre-wrap;margin-bottom:12px">' +
            fnEscapeHtml(dictOptions.sMessage) + '</p>' +
            _fsBuildConsequenceList(dictOptions.saConsequences) +
            '<p class="confirm-details-label">To confirm, type ' +
            '<code>' + fnEscapeHtml(dictOptions.sPhrase) + '</code></p>' +
            '<input type="text" class="input-modal-field" ' +
            'id="typedConfirmField" autocomplete="off" ' +
            'spellcheck="false" placeholder="' +
            fnEscapeHtml(dictOptions.sPhrase) + '">' +
            '<div class="modal-actions">' +
            '<button class="btn" id="btnTypedConfirmCancel">Cancel' +
            '</button>' +
            '<button class="btn btn-danger" id="btnTypedConfirmOk" ' +
            'disabled>' +
            fnEscapeHtml(dictOptions.sConfirmLabel || "Delete") +
            '</button>' +
            '</div></div>';
        document.body.appendChild(elModal);
        _fnBindTypedConfirm(elModal, dictOptions);
    }

    function _fsBuildConsequenceList(saConsequences) {
        if (!saConsequences || !saConsequences.length) return "";
        return '<ul class="confirm-consequences">' +
            saConsequences.map(function (sLine) {
                return "<li>" + fnEscapeHtml(sLine) + "</li>";
            }).join("") + "</ul>";
    }

    function _fnBindTypedConfirm(elModal, dictOptions) {
        var elField = document.getElementById("typedConfirmField");
        var elOk = document.getElementById("btnTypedConfirmOk");
        elField.focus();
        elField.addEventListener("input", function () {
            elOk.disabled = elField.value.trim() !== dictOptions.sPhrase;
        });
        elField.addEventListener("keydown", function (eventKey) {
            if (eventKey.key === "Escape") elModal.remove();
        });
        document.getElementById("btnTypedConfirmCancel").addEventListener(
            "click", function () { elModal.remove(); }
        );
        elOk.addEventListener("click", function () {
            /* Re-read the field at click time rather than trusting the
               disabled flag: the button is the only gate a caller sees,
               so it must not be possible to fire it from a stale
               match. */
            if (elField.value.trim() !== dictOptions.sPhrase) return;
            elModal.remove();
            dictOptions.fnOnConfirm();
        });
    }

    function _fsBuildConfirmCheckbox(dictDetails) {
        // Optional opt-in checkbox (dictDetails.sCheckboxLabel), e.g.
        // "Don't warn me again". Its checked state is passed to the
        // confirm callback; rendering is skipped entirely when the
        // caller does not request it.
        if (!dictDetails || !dictDetails.sCheckboxLabel) return "";
        return (
            '<label class="confirm-checkbox-row">' +
            '<input type="checkbox" id="checkboxConfirmModal"> ' +
            fnEscapeHtml(dictDetails.sCheckboxLabel) +
            '</label>'
        );
    }

    function _fsBuildConfirmDetails(dictDetails) {
        if (!dictDetails) return "";
        var sBody = "";
        if (dictDetails.sDetails) {
            sBody += '<p class="confirm-details-text">' +
                fnEscapeHtml(dictDetails.sDetails) + '</p>';
        }
        if (dictDetails.sCommand) {
            sBody += '<p class="confirm-details-label">' +
                'Equivalent command:</p>' +
                '<pre class="confirm-details-command">' +
                fnEscapeHtml(dictDetails.sCommand) + '</pre>';
        } else if (dictDetails.bNoCommand) {
            sBody += '<p class="confirm-details-label">' +
                'Equivalent command:</p>' +
                '<p class="confirm-details-text">' +
                'No direct command &mdash; this action only ' +
                'affects the dashboard.</p>';
        }
        if (!sBody) return "";
        return (
            '<details class="confirm-details">' +
            '<summary>Learn more</summary>' +
            sBody +
            '</details>'
        );
    }

    function fnShowInputModal(sLabel, sPlaceholder, fnCallback,
        sConfirmLabel) {
        var elExisting = document.getElementById("modalInput");
        if (elExisting) elExisting.remove();
        var elModal = document.createElement("div");
        elModal.id = "modalInput";
        elModal.className = "modal-overlay";
        elModal.style.display = "flex";
        elModal.innerHTML =
            '<div class="modal">' +
            '<h2>' + fnEscapeHtml(sLabel) + '</h2>' +
            '<input type="text" class="input-modal-field" ' +
            'placeholder="' + fnEscapeHtml(sPlaceholder) + '">' +
            '<div class="modal-actions">' +
            '<button class="btn" id="btnInputCancel">Cancel</button>' +
            '<button class="btn btn-primary" ' +
            'id="btnInputConfirm">' +
            fnEscapeHtml(sConfirmLabel || "Add") + '</button>' +
            '</div></div>';
        document.body.appendChild(elModal);
        var elInput = elModal.querySelector(".input-modal-field");
        elInput.focus();
        elInput.addEventListener("keydown", function (e) {
            if (e.key === "Enter") fnConfirmInput();
            if (e.key === "Escape") elModal.remove();
        });
        document.getElementById("btnInputCancel").addEventListener(
            "click", function () { elModal.remove(); }
        );
        document.getElementById("btnInputConfirm").addEventListener(
            "click", fnConfirmInput
        );
        function fnConfirmInput() {
            var sValue = elInput.value.trim();
            elModal.remove();
            if (sValue) fnCallback(sValue);
        }
    }

    function fnShowReasonModal(dictOptions, fnCallback) {
        /* One paragraph of the researcher's own words, with a sentence
           above the field saying what becomes of them. dictOptions:
           sTitle, sExplanation, sValue (the reason on record, for a
           change), iMaxLength, sConfirmLabel. Everything is set as
           text, never markup. */
        var elExisting = document.getElementById("modalReason");
        if (elExisting) elExisting.remove();
        var elModal = document.createElement("div");
        elModal.id = "modalReason";
        elModal.className = "modal-overlay";
        elModal.style.display = "flex";
        elModal.innerHTML =
            '<div class="modal" role="dialog" aria-modal="true">' +
            '<h2>' + fnEscapeHtml(dictOptions.sTitle) + '</h2>' +
            '<p class="modal-explanation">' +
            fnEscapeHtml(dictOptions.sExplanation) + '</p>' +
            '<input type="text" class="input-modal-field" ' +
            'id="inputReason" maxlength="' +
            (dictOptions.iMaxLength || 500) + '" aria-label="' +
            fnEscapeHtml(dictOptions.sTitle) + '">' +
            '<div class="modal-actions">' +
            '<button type="button" class="btn" id="btnReasonCancel">' +
            'Cancel</button>' +
            '<button type="button" class="btn btn-primary" ' +
            'id="btnReasonConfirm">' +
            fnEscapeHtml(dictOptions.sConfirmLabel || "Save") +
            '</button></div></div>';
        document.body.appendChild(elModal);
        var elInput = elModal.querySelector("#inputReason");
        elInput.value = dictOptions.sValue || "";
        elInput.focus();
        function fnConfirmReason() {
            var sValue = elInput.value.trim();
            if (!sValue) return;
            elModal.remove();
            fnCallback(sValue);
        }
        elInput.addEventListener("keydown", function (event) {
            if (event.key === "Enter") fnConfirmReason();
            if (event.key === "Escape") elModal.remove();
        });
        elModal.querySelector("#btnReasonCancel").addEventListener(
            "click", function () { elModal.remove(); });
        elModal.querySelector("#btnReasonConfirm").addEventListener(
            "click", fnConfirmReason);
    }

    function _felBuildChoiceButton(dictChoice, elModal) {
        var elButton = document.createElement("button");
        elButton.className = "btn " + (dictChoice.sStyleClass || "");
        elButton.textContent = dictChoice.sLabel;
        elButton.addEventListener("click", function () {
            elModal.remove();
            if (dictChoice.fnCallback) dictChoice.fnCallback();
        });
        return elButton;
    }

    function _fsRuntimeLimitExplanation(dictOptions) {
        var sText = "The number of seconds this step is expected " +
            "to run. A run that exceeds it is flagged as possibly " +
            "hung on the dashboard — the run is never stopped. " +
            "Blank or 0 inherits the project default";
        var fDefault = dictOptions.fProjectDefault || 0;
        sText += fDefault > 0
            ? " (currently " + fDefault + " s, adjustable under " +
                "Settings)."
            : " (currently no limit, adjustable under Settings).";
        if (dictOptions.fLastSuccessfulWallClock) {
            sText += " The last successful run took " +
                dictOptions.fLastSuccessfulWallClock +
                " s; the prefilled suggestion is twice that.";
        }
        return sText;
    }

    function fnShowRuntimeLimitModal(dictOptions) {
        // dictOptions: sStepTitle, fCurrentBudget (0 = inherit),
        // fProjectDefault, fLastSuccessfulWallClock (0/absent when
        // unknown), fnOnSave(fSeconds).
        var elExisting = document.getElementById("modalRuntimeLimit");
        if (elExisting) elExisting.remove();
        var fSuggestion = dictOptions.fLastSuccessfulWallClock
            ? Math.ceil(dictOptions.fLastSuccessfulWallClock * 2)
            : 0;
        var sPrefill = VaibifyUtilities.fsFiniteNumberText(
            dictOptions.fCurrentBudget || fSuggestion, "");
        var elModal = document.createElement("div");
        elModal.id = "modalRuntimeLimit";
        elModal.className = "modal-overlay";
        elModal.style.display = "flex";
        elModal.innerHTML =
            '<div class="modal">' +
            '<h2>Runtime limit — ' +
            fnEscapeHtml(dictOptions.sStepTitle || "") + '</h2>' +
            '<p class="modal-explanation">' +
            fnEscapeHtml(_fsRuntimeLimitExplanation(dictOptions)) +
            '</p>' +
            '<label class="plot-only-toggle">Runtime limit (s) ' +
            '<input type="number" min="0" step="1" ' +
            'class="step-budget-input" id="runtimeLimitInput" ' +
            'value="' + fnEscapeHtml(sPrefill) + '"></label>' +
            '<div class="modal-actions">' +
            '<button class="btn" id="btnRuntimeCancel">Cancel</button>' +
            '<button class="btn btn-primary" ' +
            'id="btnRuntimeSave">Save</button>' +
            '</div></div>';
        document.body.appendChild(elModal);
        var elInput = document.getElementById("runtimeLimitInput");
        elInput.focus();
        function fnSave() {
            var fSeconds = parseFloat(elInput.value);
            if (isNaN(fSeconds) || fSeconds < 0) fSeconds = 0;
            elModal.remove();
            dictOptions.fnOnSave(fSeconds);
        }
        elInput.addEventListener("keydown", function (e) {
            if (e.key === "Enter") fnSave();
            if (e.key === "Escape") elModal.remove();
        });
        document.getElementById("btnRuntimeCancel").addEventListener(
            "click", function () { elModal.remove(); }
        );
        document.getElementById("btnRuntimeSave").addEventListener(
            "click", fnSave
        );
    }

    function fnShowChoiceModal(sTitle, sMessage, listChoices) {
        var elExisting = document.getElementById("modalChoice");
        if (elExisting) elExisting.remove();
        var elModal = document.createElement("div");
        elModal.id = "modalChoice";
        elModal.className = "modal-overlay";
        elModal.style.display = "flex";
        elModal.innerHTML =
            '<div class="modal">' +
            '<h2>' + fnEscapeHtml(sTitle) + '</h2>' +
            '<p style="white-space:pre-wrap;margin-bottom:16px">' +
            fnEscapeHtml(sMessage) + '</p>' +
            '<div class="modal-actions" id="choiceModalActions"></div>' +
            '</div>';
        document.body.appendChild(elModal);
        var elActions = document.getElementById("choiceModalActions");
        listChoices.forEach(function (dictChoice) {
            elActions.appendChild(_felBuildChoiceButton(dictChoice, elModal));
        });
    }

    function fnShowFileChoiceModal(sTitle, sMessage, listChoices) {
        // Variant of fnShowChoiceModal for many file-path options: the
        // single actions row overflows past a handful of buttons, so
        // choices render in a wrapping, scrollable grid with a
        // separate Cancel row.
        var elExisting = document.getElementById("modalFileChoice");
        if (elExisting) elExisting.remove();
        var elModal = document.createElement("div");
        elModal.id = "modalFileChoice";
        elModal.className = "modal-overlay";
        elModal.style.display = "flex";
        elModal.innerHTML =
            '<div class="modal">' +
            '<h2>' + fnEscapeHtml(sTitle) + '</h2>' +
            '<p style="white-space:pre-wrap;margin-bottom:16px">' +
            fnEscapeHtml(sMessage) + '</p>' +
            '<div class="file-choice-grid" id="fileChoiceGrid"></div>' +
            '<div class="modal-actions">' +
            '<button class="btn" id="btnFileChoiceCancel">' +
            'Cancel</button></div></div>';
        document.body.appendChild(elModal);
        var elGrid = document.getElementById("fileChoiceGrid");
        listChoices.forEach(function (dictChoice) {
            elGrid.appendChild(
                _felBuildChoiceButton(dictChoice, elModal));
        });
        document.getElementById("btnFileChoiceCancel")
            .addEventListener(
                "click", function () { elModal.remove(); });
    }

    function fnShowErrorModal(sMessage) {
        var elModal = document.getElementById("modalError");
        var elContent = document.getElementById("modalErrorContent");
        // The modal is shared with the sync flows, which retitle it
        // "Sync Error"; every opener sets the title explicitly so a
        // previous open cannot leak its heading into this one.
        var elTitle = document.getElementById("modalErrorTitle");
        if (elTitle) elTitle.textContent = "Pipeline Error";
        elContent.textContent = fsSanitizeErrorForUser(sMessage);
        elModal.style.display = "flex";
    }

    function fnShowInfoModal(sTitle, sMessageHtml) {
        var elExisting = document.getElementById("modalInfo");
        if (elExisting) elExisting.remove();
        var elModal = document.createElement("div");
        elModal.id = "modalInfo";
        elModal.className = "modal-overlay";
        elModal.style.display = "flex";
        elModal.innerHTML =
            '<div class="modal modal-info">' +
            '<h2>' + fnEscapeHtml(sTitle) + '</h2>' +
            '<div class="modal-info-body">' + sMessageHtml + '</div>' +
            '<div class="modal-actions">' +
            '<button class="btn btn-primary" id="btnInfoClose">' +
            'Got it</button></div></div>';
        document.body.appendChild(elModal);
        document.getElementById("btnInfoClose").addEventListener(
            "click", function () { elModal.remove(); });
    }

    function fnShowInlineInput(iStep, sArrayKey, sPlaceholder) {
        var elSection = document.querySelector(
            '.section-add[data-step="' + iStep +
            '"][data-array="' + sArrayKey + '"]'
        );
        if (!elSection) return;
        var elLabel = elSection.parentElement;
        var elExisting = elLabel.nextElementSibling;
        if (elExisting &&
            elExisting.classList.contains("inline-add-row")) {
            return;
        }

        var elRow = document.createElement("div");
        elRow.className = "inline-add-row";
        elRow.innerHTML =
            '<input class="detail-edit-input" type="text" ' +
            'placeholder="' + sPlaceholder + '">' +
            '<button class="inline-add-confirm" title="Add">' +
            '&#10003;</button>' +
            '<button class="inline-add-cancel" title="Cancel">' +
            '&#10005;</button>';
        elLabel.parentElement.insertBefore(
            elRow, elLabel.nextSibling);

        var elInput = elRow.querySelector("input");
        elInput.focus();

        function fnConfirm() {
            var sValue = elInput.value.trim();
            if (sValue) {
                VaibifyApp.fnCommitNewItem(iStep, sArrayKey, sValue);
            }
            elRow.remove();
        }
        function fnCancel() {
            elRow.remove();
        }

        elRow.querySelector(".inline-add-confirm").addEventListener(
            "click", fnConfirm
        );
        elRow.querySelector(".inline-add-cancel").addEventListener(
            "click", fnCancel
        );
        elInput.addEventListener("keydown", function (event) {
            if (event.key === "Enter") fnConfirm();
            if (event.key === "Escape") fnCancel();
        });
    }

    /* --- Tree picker (Overleaf mirror target-directory) --- */

    function _fbIsValidOverleafPath(sPath) {
        if (!sPath) return false;
        var sFirst = sPath.charAt(0);
        if (sFirst === "/" || sFirst === "\\") return false;
        for (var iChar = 0; iChar < sPath.length; iChar += 1) {
            var iCode = sPath.charCodeAt(iChar);
            if (iCode < 32 || iCode === 127) return false;
        }
        var sTrimmed = sPath;
        while (
            sTrimmed.length > 0 &&
            sTrimmed.charAt(sTrimmed.length - 1) === "/"
        ) {
            sTrimmed = sTrimmed.substring(0, sTrimmed.length - 1);
        }
        if (sTrimmed.length === 0) return false;
        var listSegments = sTrimmed.split("/");
        for (var iIndex = 0; iIndex < listSegments.length; iIndex += 1) {
            if (listSegments[iIndex] === "..") return false;
            if (listSegments[iIndex] === "") return false;
        }
        return true;
    }

    function _fsBuildTreePickerShell(sTitle, sCurrentPath) {
        return (
            '<div class="modal">' +
            '<h2>' + fnEscapeHtml(sTitle) + '</h2>' +
            '<label class="tree-picker-label" ' +
            'for="inputTreePickerPath">Target directory</label>' +
            '<input type="text" id="inputTreePickerPath" ' +
            'class="tree-picker-input" ' +
            'value="' + fnEscapeHtml(sCurrentPath) + '" ' +
            'placeholder="figures">' +
            '<p class="tree-picker-error" ' +
            'id="treePickerError" aria-live="polite"></p>' +
            '<div class="tree-picker-body" ' +
            'id="treePickerBody" tabindex="0"></div>' +
            '<div class="modal-actions">' +
            '<button class="btn" id="btnTreePickerCancel">' +
            'Cancel</button>' +
            '<button class="btn btn-primary" ' +
            'id="btnTreePickerSelect">Select</button>' +
            '</div></div>'
        );
    }

    function _felBuildTreeRow(sDirPath, setExpandedDirs, dictTreeIndex) {
        var sLabel = sDirPath.split("/").pop() || sDirPath;
        var bExpanded = setExpandedDirs.has(sDirPath);
        var listChildren = dictTreeIndex[sDirPath] || [];
        var bHasChildren = listChildren.length > 0;
        var sTriangle = bHasChildren
            ? (bExpanded ? "&#9660;" : "&#9654;") : "&nbsp;";
        var elRow = document.createElement("button");
        elRow.type = "button";
        elRow.className = "tree-picker-row";
        if (bExpanded) elRow.classList.add("expanded");
        elRow.dataset.path = sDirPath;
        elRow.dataset.hasChildren = bHasChildren ? "1" : "0";
        var iDepth = sDirPath.split("/").length - 1;
        elRow.style.paddingLeft = (8 + iDepth * 16) + "px";
        elRow.innerHTML =
            '<span class="tree-picker-toggle" data-toggle="' +
            (bHasChildren ? "1" : "0") + '">' + sTriangle + '</span>' +
            '<span class="tree-picker-name">' +
            fnEscapeHtml(sLabel) + '</span>';
        return elRow;
    }

    function _fnAppendChildren(
        elContainer, sDirPath, setExpandedDirs,
        dictTreeIndex, fnOnRowClick
    ) {
        if (!setExpandedDirs.has(sDirPath)) return;
        var listChildren = dictTreeIndex[sDirPath] || [];
        listChildren.forEach(function (sChild) {
            var elChildRow = _felBuildTreeRow(
                sChild, setExpandedDirs, dictTreeIndex);
            elChildRow.addEventListener("click", fnOnRowClick);
            elContainer.appendChild(elChildRow);
            _fnAppendChildren(
                elContainer, sChild, setExpandedDirs,
                dictTreeIndex, fnOnRowClick);
        });
    }

    function _fnRenderTreeBody(
        elBody, dictTreeIndex, setExpandedDirs, fnOnRowClick
    ) {
        elBody.innerHTML = "";
        var listRoots = dictTreeIndex[""] || [];
        if (listRoots.length === 0) {
            elBody.innerHTML =
                '<p class="tree-picker-empty">' +
                'No directories in the mirror yet. ' +
                'Type a path above to create one on push.</p>';
            return;
        }
        listRoots.forEach(function (sRoot) {
            var elRow = _felBuildTreeRow(
                sRoot, setExpandedDirs, dictTreeIndex);
            elRow.addEventListener("click", fnOnRowClick);
            elBody.appendChild(elRow);
            _fnAppendChildren(
                elBody, sRoot, setExpandedDirs,
                dictTreeIndex, fnOnRowClick);
        });
    }

    function _fnBindTreePickerToggle(event, dictPicker) {
        event.stopPropagation();
        var elRow = event.currentTarget;
        var sPath = elRow.dataset.path;
        if (elRow.dataset.hasChildren !== "1") {
            dictPicker.elInput.value = sPath;
            return;
        }
        if (dictPicker.setExpandedDirs.has(sPath)) {
            dictPicker.setExpandedDirs.delete(sPath);
        } else {
            dictPicker.setExpandedDirs.add(sPath);
        }
        dictPicker.elInput.value = sPath;
        _fnRenderTreeBody(
            dictPicker.elBody, dictPicker.dictTreeIndex,
            dictPicker.setExpandedDirs, dictPicker.fnRowClick);
    }

    function _fnHandleTreeRowClick(event, dictPicker) {
        var elToggle = event.target.closest(".tree-picker-toggle");
        if (elToggle) {
            _fnBindTreePickerToggle(event, dictPicker);
            return;
        }
        var elRow = event.currentTarget;
        dictPicker.elInput.value = elRow.dataset.path;
        if (elRow.dataset.hasChildren === "1") {
            _fnBindTreePickerToggle(event, dictPicker);
        }
    }

    function _fnCommitTreePickerSelection(dictPicker, dictOptions) {
        var sValue = dictPicker.elInput.value.trim();
        if (sValue.length === 0) {
            dictPicker.elError.textContent =
                "Target directory cannot be empty.";
            return;
        }
        if (!_fbIsValidOverleafPath(sValue)) {
            dictPicker.elError.textContent =
                "Path must not start with '/' or contain '..' " +
                "or empty segments.";
            return;
        }
        dictPicker.elError.textContent = "";
        dictPicker.elModal.remove();
        if (dictOptions.fnOnSelect) dictOptions.fnOnSelect(sValue);
    }

    function fnShowTreePicker(dictOptions) {
        var elExisting = document.getElementById("modalTreePicker");
        if (elExisting) elExisting.remove();
        var elModal = document.createElement("div");
        elModal.id = "modalTreePicker";
        elModal.className = "modal-overlay";
        elModal.style.display = "flex";
        elModal.innerHTML = _fsBuildTreePickerShell(
            dictOptions.sTitle || "Select directory",
            dictOptions.sCurrentPath || "");
        document.body.appendChild(elModal);
        var dictPicker = {
            elModal: elModal,
            elInput: document.getElementById("inputTreePickerPath"),
            elError: document.getElementById("treePickerError"),
            elBody: document.getElementById("treePickerBody"),
            dictTreeIndex: dictOptions.dictTreeIndex || {},
            setExpandedDirs: dictOptions.setExpandedDirs || new Set(),
            fnRowClick: null,
        };
        dictPicker.fnRowClick = function (event) {
            _fnHandleTreeRowClick(event, dictPicker);
        };
        _fnRenderTreeBody(
            dictPicker.elBody, dictPicker.dictTreeIndex,
            dictPicker.setExpandedDirs, dictPicker.fnRowClick);
        _fnWireTreePickerButtons(elModal, dictPicker, dictOptions);
        dictPicker.elInput.focus();
    }

    function _fnWireTreePickerButtons(elModal, dictPicker, dictOptions) {
        document.getElementById("btnTreePickerCancel")
            .addEventListener("click", function () {
                elModal.remove();
                if (dictOptions.fnOnCancel) dictOptions.fnOnCancel();
            });
        document.getElementById("btnTreePickerSelect")
            .addEventListener("click", function () {
                _fnCommitTreePickerSelection(dictPicker, dictOptions);
            });
        dictPicker.elInput.addEventListener("keydown", function (e) {
            if (e.key === "Enter") {
                e.preventDefault();
                _fnCommitTreePickerSelection(dictPicker, dictOptions);
            } else if (e.key === "Escape") {
                elModal.remove();
                if (dictOptions.fnOnCancel) dictOptions.fnOnCancel();
            }
        });
    }

    /* Live container file picker: browses the project repo through
       GET /api/files/{id}/<absPath> (fnShowTreePicker is unsuitable —
       it selects directories from a pre-built index). Selection is
       returned REPO-RELATIVE; navigation is confined to the project
       repo so a pick can never produce an out-of-repo path. */
    function fnShowFilePickerModal(sTitle, sMessage, fnOnSelect) {
        var elExisting = document.getElementById("modalFilePicker");
        if (elExisting) elExisting.remove();
        var sRepoRoot = ((VaibifyApp.fdictGetWorkflow() || {})
            .sProjectRepoPath || "").replace(/\/+$/, "");
        var elModal = document.createElement("div");
        elModal.id = "modalFilePicker";
        elModal.className = "modal-overlay";
        elModal.style.display = "flex";
        elModal.innerHTML =
            '<div class="modal modal-directory-browser">' +
            '<h2>' + fnEscapeHtml(sTitle) + '</h2>' +
            '<p style="font-size:13px;margin-bottom:8px">' +
            fnEscapeHtml(sMessage) + '</p>' +
            '<div class="breadcrumb-bar" id="filePickerBreadcrumb">' +
            '</div>' +
            '<div class="directory-browser" id="filePickerEntries">' +
            '</div>' +
            '<input type="text" class="input-modal-field" ' +
            'id="inputFilePickerPath" ' +
            'placeholder="repo-relative/path/to/file">' +
            '<div class="modal-actions">' +
            '<button class="btn" id="btnFilePickerCancel">' +
            'Cancel</button>' +
            '<button class="btn btn-primary" id="btnFilePickerAdd">' +
            'Add</button>' +
            '</div></div>';
        document.body.appendChild(elModal);
        _fnWireFilePicker(elModal, sRepoRoot, fnOnSelect);
        _fnLoadPickerDirectory(sRepoRoot, sRepoRoot);
    }

    function _fnWireFilePicker(elModal, sRepoRoot, fnOnSelect) {
        var elInput = document.getElementById("inputFilePickerPath");
        function fnCommit() {
            var sValue = elInput.value.trim().replace(/^\/+/, "");
            elModal.remove();
            if (sValue) fnOnSelect(sValue);
        }
        document.getElementById("btnFilePickerCancel")
            .addEventListener("click", function () {
                elModal.remove();
            });
        document.getElementById("btnFilePickerAdd")
            .addEventListener("click", fnCommit);
        elInput.addEventListener("keydown", function (e) {
            if (e.key === "Enter") fnCommit();
            if (e.key === "Escape") elModal.remove();
        });
        document.getElementById("filePickerEntries")
            .addEventListener("click", function (event) {
                var elItem = event.target.closest(".file-item");
                if (!elItem) return;
                if (elItem.dataset.isDir === "true") {
                    _fnLoadPickerDirectory(
                        elItem.dataset.path, sRepoRoot);
                } else {
                    elInput.value = _fsRepoRelative(
                        elItem.dataset.path, sRepoRoot);
                }
            });
        document.getElementById("filePickerBreadcrumb")
            .addEventListener("click", function (event) {
                var elCrumb = event.target.closest(".crumb");
                if (!elCrumb) return;
                _fnLoadPickerDirectory(
                    elCrumb.dataset.path, sRepoRoot);
            });
    }

    function _fsRepoRelative(sAbsPath, sRepoRoot) {
        if (sRepoRoot && sAbsPath.indexOf(sRepoRoot + "/") === 0) {
            return sAbsPath.slice(sRepoRoot.length + 1);
        }
        return sAbsPath;
    }

    async function _fnLoadPickerDirectory(sPath, sRepoRoot) {
        var elEntries = document.getElementById("filePickerEntries");
        if (!elEntries) return;
        // Confine navigation to the project repo. The prefix test
        // needs the trailing slash (or an exact match) so a sibling
        // like "/workspace/repo-other" cannot pass as inside
        // "/workspace/repo". The backend independently enforces the
        // workspace root; this is the tighter in-repo confinement.
        var bInsideRepo = sPath && (
            sPath === sRepoRoot ||
            sPath.indexOf(sRepoRoot + "/") === 0
        );
        if (!bInsideRepo) sPath = sRepoRoot;
        _fnRenderPickerBreadcrumb(sPath, sRepoRoot);
        try {
            var listEntries = await VaibifyApi.fdictGet(
                "/api/files/" + VaibifyApp.fsGetContainerId() +
                VaibifyUtilities.fsEncodeUrlPath(sPath)
            );
            elEntries.innerHTML = _fsRenderPickerEntries(listEntries);
        } catch (error) {
            elEntries.innerHTML =
                '<p class="muted-text">Error loading directory</p>';
        }
    }

    function _fsRenderPickerEntries(listEntries) {
        if (!listEntries || listEntries.length === 0) {
            return '<p class="muted-text">Empty directory</p>';
        }
        listEntries.sort(function (a, b) {
            if (a.bIsDirectory !== b.bIsDirectory) {
                return a.bIsDirectory ? -1 : 1;
            }
            return a.sName.localeCompare(b.sName);
        });
        return listEntries.map(function (entry) {
            return '<div class="file-item" data-path="' +
                fnEscapeHtml(entry.sPath) +
                '" data-is-dir="' + entry.bIsDirectory + '">' +
                '<span class="file-icon' +
                (entry.bIsDirectory ? " dir" : "") + '">' +
                (entry.bIsDirectory ? "&#128193;" : "&#128196;") +
                '</span>' +
                '<span class="file-name">' +
                fnEscapeHtml(entry.sName) + '</span></div>';
        }).join("");
    }

    function _fnRenderPickerBreadcrumb(sPath, sRepoRoot) {
        var elBreadcrumb =
            document.getElementById("filePickerBreadcrumb");
        if (!elBreadcrumb) return;
        var sRelative = _fsRepoRelative(sPath, sRepoRoot);
        var listParts = sRelative === sPath
            ? [] : sRelative.split("/").filter(Boolean);
        var sHtml = '<span class="crumb" data-path="' +
            fnEscapeHtml(sRepoRoot) + '">repo</span>';
        var sBuiltPath = sRepoRoot;
        listParts.forEach(function (sPart) {
            sBuiltPath += "/" + sPart;
            sHtml += ' / <span class="crumb" data-path="' +
                fnEscapeHtml(sBuiltPath) + '">' +
                fnEscapeHtml(sPart) + '</span>';
        });
        elBreadcrumb.innerHTML = sHtml;
    }

    /* Shown before open network mode is chosen, in the creation wizard
       and in the settings dialog alike, so the warning has one home.
       Cancel is the default button: the researcher must reach for
       "Use open mode". The save that follows records the approval
       (ruling D2), so no second prompt follows this one. */
    var S_OPEN_MODE_TITLE = "Use open mode?";
    var S_OPEN_MODE_BODY =
        "Open mode removes the network boundary around this container. " +
        "Anything running in it, including an AI agent or code the agent " +
        "runs, may be able to reach services on this computer and on " +
        "your network, and the public internet. Any such service that is " +
        "unauthenticated or vulnerable could be used. Web mode reaches " +
        "the public internet without exposing this computer. Choose open " +
        "only if the container must talk to a service running here. The " +
        "change applies when the container is created again.";

    function fnConfirmOpenNetworkMode(fnOnConfirm, fnOnCancel) {
        fnShowConfirmModal(S_OPEN_MODE_TITLE, S_OPEN_MODE_BODY, fnOnConfirm, {
            sConfirmLabel: "Use open mode",
            sCancelLabel: "Cancel",
            fnOnCancel: fnOnCancel,
        });
        var elCancel = document.getElementById("btnConfirmCancel");
        if (elCancel) elCancel.focus();
    }

    return {
        fnShowConfirmModal: fnShowConfirmModal,
        fnConfirmOpenNetworkMode: fnConfirmOpenNetworkMode,
        fnShowTypedConfirmModal: fnShowTypedConfirmModal,
        fnShowInputModal: fnShowInputModal,
        fnShowReasonModal: fnShowReasonModal,
        fnShowRuntimeLimitModal: fnShowRuntimeLimitModal,
        fnShowChoiceModal: fnShowChoiceModal,
        fnShowFileChoiceModal: fnShowFileChoiceModal,
        fnShowErrorModal: fnShowErrorModal,
        fnShowInfoModal: fnShowInfoModal,
        fnShowInlineInput: fnShowInlineInput,
        fnShowTreePicker: fnShowTreePicker,
        fnShowFilePickerModal: fnShowFilePickerModal,
    };
})();
