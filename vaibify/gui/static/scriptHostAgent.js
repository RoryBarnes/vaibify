/* Vaibify — "Ask an agent": a coding agent on the researcher's own
   computer, opened from either Hub.

   The agent runs on the HOST, in the environment's folder, started in
   its ask-before-acting mode by `vaibify agent`, which is also the one
   place its opening message is written. This page never composes that
   message: it sends only names the hub checks against its own records
   (the agent, the environment, a banner key, and each build warning's
   catalog code and repository), never text a container wrote.

   One floating panel, outside every view, so it stays open as the
   researcher moves between the Environment Hub, the Project Hub and a
   dashboard; it closes only on an explicit close that says it ends the
   agent. Its terminal is the strip's own tab machinery
   (VaibifyTerminal.fdictOpenDetachedTab), never a second xterm setup. */

var VaibifyHostAgent = (function () {
    "use strict";

    var S_AGENTS_URL = "/api/host-agents";
    var S_SOCKET_PATH = "/ws/host-agent";
    var S_BUILD_WARNINGS_KEY = "buildWarningsBanner";

    /* The latest build-warnings banner's rows, reduced to the two
       fields the hub validates. Mutated in place (the IIFE state
       trap): never reassigned. */
    var _listBuildWarnings = [];
    var _dictSession = null;

    function fnRememberBuildWarnings(listParsedWarnings) {
        _listBuildWarnings.length = 0;
        (listParsedWarnings || []).forEach(function (dictRow) {
            if (dictRow && dictRow.sCode && dictRow.sSubject) {
                _listBuildWarnings.push(
                    {sCode: dictRow.sCode, sSubject: dictRow.sSubject});
            }
        });
    }

    function fdictBuildRequest(sAbout) {
        var sEnvironment = "";
        if (typeof VaibifyContainerManager !== "undefined") {
            sEnvironment =
                VaibifyContainerManager.fsGetSelectedContainerName() || "";
        }
        return {
            sHub: fsCurrentHubName(),
            sEnvironment: sEnvironment,
            sAbout: sAbout || "",
            listWarnings: sAbout === S_BUILD_WARNINGS_KEY
                ? _listBuildWarnings.slice() : [],
        };
    }

    function fsCurrentHubName() {
        /* The Environment Hub is the landing view; the Project Hub and
           a project's dashboard both answer for one environment's
           projects, so the hub is told "project" from either. */
        var elLanding = document.getElementById("containerLanding");
        var bOnEnvironmentHub = Boolean(elLanding) &&
            window.getComputedStyle(elLanding).display !== "none";
        return bOnEnvironmentHub ? "environment" : "project";
    }

    function felementBuildAskButton(sAbout) {
        var elButton = document.createElement("button");
        elButton.type = "button";
        elButton.className = "btn btn-small host-agent-ask";
        elButton.textContent = "Ask an agent";
        elButton.title = "Open a coding agent on this computer, in this " +
            "environment's folder. It asks before it acts.";
        elButton.addEventListener("click", function (event) {
            event.preventDefault();
            event.stopPropagation();
            /* The banner's help popup sits above every modal; left
               open, it would cover the chooser this click opens. */
            var elHelpPopup = document.getElementById("popupHelp");
            if (elHelpPopup) elHelpPopup.remove();
            fnOpenChooser(sAbout);
        });
        return elButton;
    }

    async function fnOpenChooser(sAbout) {
        var dictRequest = fdictBuildRequest(sAbout);
        var dictDetection;
        try {
            dictDetection = await VaibifyApi.fdictGet(S_AGENTS_URL);
        } catch (error) {
            VaibifyDiagnosis.fnReportFailure(
                "The agents on this computer could not be listed: " +
                VaibifyDiagnosis.fsExplainError(error));
            return;
        }
        fnRenderChooser(dictDetection || {}, dictRequest);
    }

    function fnRenderChooser(dictDetection, dictRequest) {
        var listAgents = dictDetection.listAgents || [];
        var elBody = document.createElement("div");
        elBody.className = "host-agent-chooser";
        elBody.appendChild(felementBuildParagraph(
            "The agent runs on this computer with your permissions, in " +
            (dictRequest.sEnvironment
                ? "the folder of " + dictRequest.sEnvironment
                : "your home folder") +
            ". It starts in the mode that asks before every action, and " +
            "nothing inside a container can start or steer it."));
        if (listAgents.length === 0) {
            elBody.appendChild(felementBuildInstallGuide(dictDetection));
        } else {
            listAgents.forEach(function (dictAgent) {
                elBody.appendChild(
                    felementBuildAgentChoice(dictAgent, dictRequest));
            });
        }
        VaibifyModals.fnShowInfoModal("Ask an agent", "");
        var elModalBody = document.querySelector(
            "#modalInfo .modal-info-body");
        if (elModalBody) elModalBody.appendChild(elBody);
    }

    function felementBuildAgentChoice(dictAgent, dictRequest) {
        var elRow = document.createElement("div");
        elRow.className = "host-agent-choice";
        var elButton = document.createElement("button");
        elButton.type = "button";
        elButton.className = "btn btn-primary";
        elButton.textContent = dictAgent.sDisplayName || dictAgent.sAgent;
        elButton.disabled = !dictAgent.bEnabled;
        elRow.appendChild(elButton);
        var elNote = document.createElement("span");
        elNote.className = "host-agent-choice-note muted-text";
        elNote.textContent = dictAgent.bEnabled
            ? [dictAgent.sAskModeDescription, fsDescribeFence(dictAgent)]
                .filter(Boolean).join(" ")
            : (dictAgent.sDisabledReason || "Not available.");
        elRow.appendChild(elNote);
        elButton.addEventListener("click", function () {
            var elModal = document.getElementById("modalInfo");
            if (elModal) elModal.remove();
            fnStartAgent(dictAgent, dictRequest);
        });
        return elRow;
    }

    function fsDescribeFence(dictAgent) {
        return dictAgent.bFenceAvailable
            ? "Refuses commands that enter a container."
            : "Cannot be told to refuse commands that enter a container; " +
              "vaibify still notices any it runs.";
    }

    function felementBuildInstallGuide(dictDetection) {
        var elGuide = document.createElement("div");
        elGuide.className = "host-agent-install";
        elGuide.appendChild(felementBuildParagraph(
            "No coding agent was found on this computer. Vaibify does " +
            "not install one; each vendor's own instructions are below."));
        var elList = document.createElement("ul");
        (dictDetection.listInstallGuides || []).forEach(function (dictGuide) {
            elList.appendChild(felementBuildGuideItem(dictGuide));
        });
        elGuide.appendChild(elList);
        if (dictDetection.sContainerLoginNote) {
            elGuide.appendChild(
                felementBuildParagraph(dictDetection.sContainerLoginNote));
        }
        return elGuide;
    }

    function felementBuildGuideItem(dictGuide) {
        var elItem = document.createElement("li");
        var sName = dictGuide.sDisplayName || dictGuide.sAgent;
        if (!fbIsHttpsUrl(dictGuide.sInstallUrl)) {
            elItem.textContent = sName;
            return elItem;
        }
        var elLink = document.createElement("a");
        elLink.href = dictGuide.sInstallUrl;
        elLink.target = "_blank";
        elLink.rel = "noopener noreferrer";
        elLink.textContent = sName;
        elItem.appendChild(elLink);
        elItem.appendChild(document.createTextNode(
            ": installation and sign-in"));
        return elItem;
    }

    function fbIsHttpsUrl(sUrl) {
        return typeof sUrl === "string" && sUrl.indexOf("https://") === 0;
    }

    function felementBuildParagraph(sText) {
        var elParagraph = document.createElement("p");
        elParagraph.textContent = sText;
        return elParagraph;
    }

    function fnStartAgent(dictAgent, dictRequest) {
        if (_dictSession && !_dictSession.bEnded) {
            VaibifyModals.fnShowConfirmModal(
                "End the open agent?",
                "An agent is already open. Starting another ends it, and " +
                "the shell it runs in.",
                function () {
                    fnEndSession();
                    fnOpenPanel(dictAgent, dictRequest);
                },
                {sConfirmLabel: "End it and start"});
            return;
        }
        fnEndSession();
        fnOpenPanel(dictAgent, dictRequest);
    }

    function fnOpenPanel(dictAgent, dictRequest) {
        var elPanel = document.getElementById("hostAgentPanel");
        var elPane = document.getElementById("hostAgentPane");
        if (!elPanel || !elPane) return;
        elPanel.classList.remove("host-agent-minimized");
        elPanel.style.display = "";
        document.body.classList.add("host-agent-open");
        fnReservePanelHeight(elPanel);
        document.getElementById("hostAgentPanelTitle").textContent =
            (dictAgent.sDisplayName || dictAgent.sAgent) + " on this computer";
        _dictSession = {bEnded: false, handle: null};
        var dictSession = _dictSession;
        dictSession.handle = VaibifyTerminal.fdictOpenDetachedTab(elPane, {
            sLabel: dictAgent.sAgent,
            fsBuildSocketUrl: function () {
                return fsBuildSocketUrl(dictAgent.sAgent, dictRequest);
            },
            fnOnSocketClosed: function () { dictSession.bEnded = true; },
        });
    }

    function fsBuildSocketUrl(sAgent, dictRequest) {
        var sProtocol =
            window.location.protocol === "https:" ? "wss:" : "ws:";
        var listParameters = [
            ["sToken", VaibifyApp.fsGetSessionToken()],
            ["sAgent", sAgent],
            ["sHub", dictRequest.sHub],
            ["sEnvironment", dictRequest.sEnvironment],
            ["sAbout", dictRequest.sAbout],
        ];
        dictRequest.listWarnings.forEach(function (dictWarning) {
            listParameters.push(
                ["sWarning", dictWarning.sCode + ":" + dictWarning.sSubject]);
        });
        return sProtocol + "//" + window.location.host + S_SOCKET_PATH + "?" +
            listParameters.filter(function (listPair) {
                return listPair[1];
            }).map(function (listPair) {
                return listPair[0] + "=" + encodeURIComponent(listPair[1]);
            }).join("&");
    }

    function fnRequestClose() {
        if (!_dictSession || _dictSession.bEnded) {
            fnClosePanel();
            return;
        }
        VaibifyModals.fnShowConfirmModal(
            "Close the agent?",
            "Closing this panel ends the agent and the shell it runs in. " +
            "Anything it started in the background on this computer may " +
            "keep running.",
            fnClosePanel,
            {sConfirmLabel: "End the agent"});
    }

    function fnEndSession() {
        if (_dictSession && _dictSession.handle) _dictSession.handle.fnClose();
        _dictSession = null;
    }

    function fnClosePanel() {
        fnEndSession();
        var elPanel = document.getElementById("hostAgentPanel");
        if (elPanel) elPanel.style.display = "none";
        document.body.classList.remove("host-agent-open");
    }

    var _resizeObserverPanel = null;

    function fnReservePanelHeight(elPanel) {
        /* Every view reserves the band's LIVE height, so hiding the
           terminal gives the room back at once. Observed once; the
           observer outlives a close, which costs nothing while the
           panel is not displayed. */
        if (_resizeObserverPanel) return;
        _resizeObserverPanel = new ResizeObserver(function () {
            document.documentElement.style.setProperty(
                "--host-agent-height", elPanel.offsetHeight + "px");
        });
        _resizeObserverPanel.observe(elPanel);
    }

    function fnToggleMinimized() {
        var elPanel = document.getElementById("hostAgentPanel");
        if (!elPanel) return;
        var bMinimized = elPanel.classList.toggle("host-agent-minimized");
        var elToggle = document.getElementById("btnHostAgentMinimize");
        if (elToggle) elToggle.textContent = bMinimized ? "Show" : "Hide";
    }

    function fnBindPanelControls() {
        var elClose = document.getElementById("btnHostAgentClose");
        if (elClose) elClose.addEventListener("click", fnRequestClose);
        var elMinimize = document.getElementById("btnHostAgentMinimize");
        if (elMinimize) elMinimize.addEventListener("click", fnToggleMinimized);
    }

    document.addEventListener("DOMContentLoaded", fnBindPanelControls);

    return {
        fnRememberBuildWarnings: fnRememberBuildWarnings,
        felementBuildAskButton: felementBuildAskButton,
        fnOpenChooser: fnOpenChooser,
    };
})();
