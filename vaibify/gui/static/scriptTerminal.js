/* Vaibify — Multi-pane terminal management with xterm.js */

const VaibifyTerminal = (function () {
    "use strict";

    var I_MAX_PANES = 5;
    var iTabCounter = 0;

    /* Scrollback (retained lines) is a client display preference, not
       workflow data: the default is generous, the floor protects
       against a useless terminal, and "unlimited" is capped at a value
       that is effectively unbounded for any real session while keeping
       xterm.js's pre-allocated line buffer from exhausting browser
       memory. Persisted in localStorage; applied live to open tabs. */
    var I_DEFAULT_SCROLLBACK = 10000;
    var I_MINIMUM_SCROLLBACK = 100;
    var I_UNLIMITED_SCROLLBACK = 1000000;
    var S_SCROLLBACK_STORAGE_KEY = "vaibifyTerminalScrollback";
    var iCurrentScrollback = I_DEFAULT_SCROLLBACK;

    /*
     * listPanes: array of pane objects, each with:
     *   iId, listTabs, iActiveTabIndex, elPane
     */
    var listPanes = [];

    /* --- Terminal Theme --- */

    var sCurrentCursorColor = "#13aed5";

    var DICT_TERMINAL_THEME = {
        background: "#0d0d1a",
        foreground: "#e0e0e8",
        cursor: "#13aed5",
        /* Selection contrast is measured, not eyeballed. At 0.3
           the highlight sits at 1.66:1 against this background --
           below WCAG 1.4.11's 3:1 for non-text UI -- and a
           researcher reported being unable to tell whether
           anything was selected. It is pixel math, identical on
           every machine; displays with more generous gamma merely
           flatter it, which is why it read as fine on two boxes
           and not a third.

           Naming the selection FOREGROUND is what makes the fix
           modest. While the selected text inherited the pane's
           own colour, no alpha satisfied both limits at once:
           anything visible enough to clear 3:1 pushed the text
           below 4.5:1. Pinning it to white decouples them --
           3.71:1 and 5.19:1, both with margin, and no inversion.
           tests/testTerminalSelectionContrast.py recomputes both
           rather than trusting these numbers. */
        selectionBackground: "rgba(19, 174, 213, 0.65)",
        selectionForeground: "#ffffff",
        black: "#1e1e2e",
        /* Text-grade on the terminal background (4.9:1) — programs
           print error prose in ANSI red, so it must read as text,
           not just signal. Matches the app palette --color-red. */
        red: "#e5484d",
        green: "#2ecc71",
        yellow: "#e09401",
        blue: "#1321d8",
        magenta: "#9b59b6",
        cyan: "#13aed5",
        white: "#e0e0e8",
        brightBlack: "#6a6a88",
        brightRed: "#e04040",
        brightGreen: "#4edc91",
        brightYellow: "#f0b030",
        brightBlue: "#4050f0",
        brightMagenta: "#8040c0",
        brightCyan: "#40c8e8",
        brightWhite: "#ffffff",
    };

    /* --- Pane Management --- */

    function fnCreatePane() {
        if (listPanes.length >= I_MAX_PANES) return;

        var elStrip = document.getElementById("terminalStrip");
        var iPaneId = listPanes.length;

        /* Insert resize handle if not first pane */
        if (listPanes.length > 0) {
            var elHandle = document.createElement("div");
            elHandle.className = "resize-handle-terminal";
            elHandle.dataset.pane = String(iPaneId);
            elStrip.appendChild(elHandle);
            fnBindTerminalResizeHandle(elHandle, iPaneId);
        }

        var elPane = document.createElement("div");
        elPane.className = "terminal-pane";
        elPane.id = "terminalPane" + iPaneId;
        elPane.innerHTML =
            '<div class="terminal-pane-tabs">' +
            '<button class="terminal-pane-add" data-pane="' +
            iPaneId + '" title="New tab">+</button>' +
            '<button class="terminal-pane-copy" data-pane="' +
            iPaneId + '" title="Copy this terminal\'s full scrollback ' +
            'to the clipboard">Copy all</button>' +
            '<button class="terminal-pane-select" data-pane="' +
            iPaneId + '" title="Give the mouse to this pane instead of ' +
            'to the program running in it, so dragging selects text ' +
            'and the wheel scrolls the scrollback. A program that ' +
            'draws on the whole screen, such as vim or htop, keeps no ' +
            'scrollback here, so only what is on screen can be ' +
            'selected. Holding the mouse just above or below the text ' +
            'keeps scrolling; move back over the text to stop.">' +
            'Select text</button>' +
            '<button class="terminal-pane-reset" data-pane="' +
            iPaneId + '" title="Switch off mouse reporting and the other ' +
            'input modes a program that died left on, keeping the ' +
            'scrollback">Reset</button>' +
            '</div>' +
            '<div class="terminal-pane-container"></div>';
        elStrip.appendChild(elPane);

        var dictPane = {
            iId: iPaneId,
            listTabs: [],
            iActiveTabIndex: -1,
            elPane: elPane,
            bSelectTextMode: false,
        };
        listPanes.push(dictPane);

        fnBindPaneToolbarButtons(dictPane, iPaneId);

        fnCreateTab(iPaneId);
        fnUpdateAddPaneButton();
    }

    function fnRemovePane(iPaneId) {
        var dictPane = listPanes[iPaneId];
        if (!dictPane) return;

        /* Close all tabs in this pane without confirmation */
        while (dictPane.listTabs.length > 0) {
            fnForceCloseTabInPane(iPaneId, 0);
        }

        /* Remove DOM elements */
        var elStrip = document.getElementById("terminalStrip");
        dictPane.elPane.remove();

        /* Remove preceding resize handle */
        var elHandle = elStrip.querySelector(
            '.resize-handle-terminal[data-pane="' + iPaneId + '"]'
        );
        if (elHandle) elHandle.remove();

        listPanes.splice(iPaneId, 1);

        /* Reindex remaining panes */
        fnReindexPanes();
        fnUpdateAddPaneButton();
    }

    function fnReindexPanes() {
        var elStrip = document.getElementById("terminalStrip");
        elStrip.innerHTML = "";

        listPanes.forEach(function (dictPane, iNewId) {
            dictPane.iId = iNewId;
            dictPane.elPane.id = "terminalPane" + iNewId;

            if (iNewId > 0) {
                var elHandle = document.createElement("div");
                elHandle.className = "resize-handle-terminal";
                elHandle.dataset.pane = String(iNewId);
                elStrip.appendChild(elHandle);
                fnBindTerminalResizeHandle(elHandle, iNewId);
            }
            elStrip.appendChild(dictPane.elPane);
            fnBindPaneToolbarButtons(dictPane, iNewId);
        });
    }

    /* The pane's own buttons are rebound on every reindex, because the
       pane id they act on is its position in listPanes and that moves
       when a pane is removed. */
    function fnBindPaneToolbarButtons(dictPane, iPaneId) {
        var elAdd = dictPane.elPane.querySelector(".terminal-pane-add");
        if (elAdd) {
            elAdd.dataset.pane = String(iPaneId);
            elAdd.onclick = function () {
                fnCreateTab(iPaneId);
            };
        }
        var elCopy = dictPane.elPane.querySelector(".terminal-pane-copy");
        if (elCopy) {
            elCopy.dataset.pane = String(iPaneId);
            elCopy.onclick = function () {
                fnCopyPaneScrollback(iPaneId);
            };
        }
        var elSelect = dictPane.elPane.querySelector(".terminal-pane-select");
        if (elSelect) {
            elSelect.dataset.pane = String(iPaneId);
            elSelect.onclick = function () {
                dictPane.bSelectTextMode = !dictPane.bSelectTextMode;
                fnRenderSelectTextButton(dictPane);
            };
            fnRenderSelectTextButton(dictPane);
        }
        var elReset = dictPane.elPane.querySelector(".terminal-pane-reset");
        if (elReset) {
            elReset.dataset.pane = String(iPaneId);
            elReset.onclick = function () {
                fnResetPaneInputModes(iPaneId);
            };
        }
    }

    /* The modes a full-screen program switches on and a SIGKILLed one
       never switches off: X10, button-event and any-event mouse
       tracking, the UTF-8, SGR and urxvt mouse encodings, focus
       reporting, and a hidden cursor. The container shell's prompt
       hook prints the same sequence (terminalContainment's
       S_PROMPT_RESET_RCFILE); this is the by-hand fallback for a shell
       that never got it. Written as program output so xterm parses it,
       never terminal.reset(), which would also throw away the
       scrollback the researcher may be about to copy. */
    var S_INPUT_MODE_RESET_SEQUENCE =
        "\u001b[?1000l\u001b[?1002l\u001b[?1003l\u001b[?1005l" +
        "\u001b[?1006l\u001b[?1015l\u001b[?1004l\u001b[?25h";

    function fnResetPaneInputModes(iPaneId) {
        var dictPane = listPanes[iPaneId];
        if (!dictPane) return;
        var dictTab = dictPane.listTabs[dictPane.iActiveTabIndex];
        if (!dictTab || !dictTab.terminal) return;
        dictTab.terminal.write(S_INPUT_MODE_RESET_SEQUENCE);
    }

    /* The mode has to be visible, because while it is on the mouse
       stops reaching the program in the pane. A button that looked
       the same either way would leave the researcher guessing which
       of two behaviours they are about to get. */
    function fnRenderSelectTextButton(dictPane) {
        var elButton = dictPane.elPane.querySelector(".terminal-pane-select");
        if (!elButton) return;
        var bActive = dictPane.bSelectTextMode === true;
        elButton.classList.toggle("active", bActive);
        elButton.setAttribute("aria-pressed", bActive ? "true" : "false");
    }

    function fnUpdateAddPaneButton() {
        var elBtn = document.getElementById("btnAddTerminalPane");
        if (elBtn) {
            elBtn.disabled = listPanes.length >= I_MAX_PANES;
        }
    }

    /* --- Tab Management --- */

    function fnCreateTab(iPaneId) {
        if (iPaneId === undefined) iPaneId = 0;
        var dictPane = listPanes[iPaneId];
        if (!dictPane) return;

        var sContainerId = VaibifyApp.fsGetContainerId();
        if (!sContainerId) return;

        iTabCounter++;
        var dictTab = {
            iId: iTabCounter,
            /* Names this tab's shell to the hub, which hands it to the
               shell as the place its agent-chat lifecycle is recorded
               (the saved layout reads it back). A new id per tab, so
               two tabs can never share a record. */
            sTerminalId: _fsMintTerminalId(),
            /* A command to type once this tab's shell opens: a saved
               chat being resumed. Empty for an ordinary tab. */
            sPendingCommand: "",
            sLabel: "Term " + iTabCounter,
            terminal: null,
            fitAddon: null,
            websocket: null,
            resizeObserver: null,
            bFitDeferred: false,
            iRefitTimer: null,
            iFollowingRestoreFrame: null,
            /* A reflow waits for the hub to confirm the ioctl; these
               hold that in-flight request. */
            iResizeSequence: 0,
            dictPendingResize: null,
            iResizeAckTimer: null,
            iCopyOnSelectTimer: null,
            sPendingSelection: "",
            /* A program's clipboard request on screen, and the one
               newer request held behind it. */
            dictClipboardRequest: null,
            dictHeldClipboardRequest: null,
        };
        dictPane.listTabs.push(dictTab);
        fnRenderPaneTabs(iPaneId);
        fnActivateTabInPane(iPaneId, dictPane.listTabs.length - 1);
    }

    function _fsMintTerminalId() {
        var aBytes = new Uint8Array(16);
        window.crypto.getRandomValues(aBytes);
        return Array.from(aBytes, function (iByte) {
            return ("0" + iByte.toString(16)).slice(-2);
        }).join("");
    }

    function fnRenderPaneTabs(iPaneId) {
        var dictPane = listPanes[iPaneId];
        if (!dictPane) return;

        var elTabBar = dictPane.elPane.querySelector(".terminal-pane-tabs");
        var elAdd = elTabBar.querySelector(".terminal-pane-add");

        /* Remove old tab elements (keep add button) */
        var listExisting = elTabBar.querySelectorAll(".terminal-tab");
        listExisting.forEach(function (el) { el.remove(); });

        dictPane.listTabs.forEach(function (dictTab, iTabIndex) {
            var elTab = document.createElement("div");
            elTab.className = "terminal-tab" +
                (iTabIndex === dictPane.iActiveTabIndex ? " active" : "");
            elTab.innerHTML =
                "<span>" + dictTab.sLabel + "</span>" +
                '<span class="close-tab">&times;</span>';
            if (dictTab.dictClipboardRequest &&
                    iTabIndex !== dictPane.iActiveTabIndex) {
                elTab.insertBefore(
                    felBuildClipboardRequestMarker(),
                    elTab.querySelector(".close-tab"));
            }
            var iCapturedPane = iPaneId;
            var iCapturedTab = iTabIndex;
            elTab.querySelector(".close-tab").addEventListener(
                "click", function (event) {
                    event.preventDefault();
                    event.stopPropagation();
                    fnCloseTabInPane(iCapturedPane, iCapturedTab);
                }
            );
            elTab.addEventListener("click", function (event) {
                if (!event.target.closest(".close-tab")) {
                    fnActivateTabInPane(iCapturedPane, iCapturedTab);
                }
            });
            elTabBar.insertBefore(elTab, elAdd);
        });
        fnRenderClipboardRequestBar(dictPane);
    }

    /* A background tab's request cannot show its bar, so the tab says
       it is waiting rather than letting it go unseen. */
    function felBuildClipboardRequestMarker() {
        var elMarker = document.createElement("span");
        elMarker.className = "terminal-tab-clipboard-marker";
        elMarker.title = "The program in this tab wants to copy text. " +
            "Open the tab to see it.";
        elMarker.textContent = "\u25cf";
        return elMarker;
    }

    function fnActivateTabInPane(iPaneId, iTabIndex) {
        var dictPane = listPanes[iPaneId];
        if (!dictPane) return;
        if (iTabIndex < 0 || iTabIndex >= dictPane.listTabs.length) return;

        /* Hide current terminal */
        if (dictPane.iActiveTabIndex >= 0 &&
            dictPane.iActiveTabIndex < dictPane.listTabs.length) {
            var dictOldTab = dictPane.listTabs[dictPane.iActiveTabIndex];
            if (dictOldTab.terminal && dictOldTab.terminal.element) {
                dictOldTab.terminal.element.style.display = "none";
            }
        }

        dictPane.iActiveTabIndex = iTabIndex;
        var dictTab = dictPane.listTabs[iTabIndex];

        if (!dictTab.terminal) {
            fnInitializeTerminal(dictPane, dictTab);
        } else {
            dictTab.terminal.element.style.display = "";
            fnRefitTabPreservingSelection(dictTab, dictTab.fitAddon);
            dictTab.terminal.focus();
        }
        /* A restored chat waits on its tab's first focus, and coming
           to the front is that focus. */
        if (dictTab.sPendingCommand && !dictTab.websocket) {
            fnDialTabShell(dictTab);
        }
        fnRenderPaneTabs(iPaneId);
    }

    /* xterm's built-in width tables render some emoji (✅ ❌) as a
       single cell, so the font paints the glyph wider than its cell
       and the right edge is clipped. The Unicode 11 addon supplies the
       width data that marks these as double-width, matching how the
       producing program laid out the table. Guarded so a blocked CDN
       degrades to the built-in widths rather than breaking the tab. */
    function fnActivateWideCharWidths(terminal) {
        if (typeof Unicode11Addon === "undefined") return;
        try {
            terminal.loadAddon(new Unicode11Addon.Unicode11Addon());
            terminal.unicode.activeVersion = "11";
        } catch (error) {
            console.warn(
                "[terminal] wide-char width activation failed; "
                + "falling back to built-in widths:", error);
        }
    }

    function fnInitializeTerminal(dictPane, dictTab) {
        if (typeof Terminal === "undefined") {
            // The vendored xterm library failed to load. Degrade to a
            // clear message instead of throwing — an exception here
            // used to propagate out of workflow activation and abort
            // the PROOF/repos/badge initialization that follows it.
            VaibifyApp.fnShowToast(
                "The terminal library failed to load — reload the " +
                "page to restore terminal access.", "error");
            return;
        }
        var elContainer = dictPane.elPane.querySelector(
            ".terminal-pane-container"
        );

        var dictTheme = Object.assign({}, DICT_TERMINAL_THEME,
            { cursor: sCurrentCursorColor });
        var terminal = new Terminal({
            cursorBlink: true,
            fontSize: 14,
            fontFamily:
                '"SF Mono", "Fira Code", "Cascadia Code", monospace',
            theme: dictTheme,
            scrollback: iCurrentScrollback,
            allowProposedApi: true,
            /* When a full-screen program (agent, vim, htop) turns on
               mouse reporting, xterm forwards drags to the program and
               plain drag-select stops working. Shift+drag overrides
               this on Linux unconditionally, but the macOS override
               (Option+drag) is opt-in — without it there is no way to
               select text on a Mac while such a program is running. */
            macOptionClickForcesSelection: true,
            /* Option is this pane's selection modifier, by the line
               above and by the "Select text" mode that injects it.
               Leaving xterm's Option+click-moves-the-cursor on would
               make a short click in that mode emit cursor-movement
               keys into the running program -- the same gesture
               meaning two things, one of them invisible. */
            altClickMovesCursor: false,
        });

        var fitAddon = new FitAddon.FitAddon();
        terminal.loadAddon(fitAddon);
        fnActivateWideCharWidths(terminal);
        terminal.open(elContainer);

        /* The kill overlay exists for the same reason the terminal
           does: a foreground process a researcher started needs a way
           to be stopped from the pane it is running in. It is created
           only where a shell can exist, so a host pane showing the
           notice does not offer a button that would signal nothing. */
        if (fbTerminalIsAvailableHere()) {
            var elKillButton = document.createElement("button");
            elKillButton.className = "terminal-kill-overlay";
            elKillButton.title = "Kill foreground process";
            elKillButton.textContent = "Kill";
            elContainer.style.position = "relative";
            elContainer.appendChild(elKillButton);
            elKillButton.addEventListener("click", function () {
                fnKillTabDirect(dictTab);
            });
            dictTab.elKillButton = elKillButton;
        }

        dictTab.terminal = terminal;
        dictTab.fitAddon = fitAddon;

        fnTrackFollowingOutput(dictPane, dictTab, terminal);
        fnBindCopyAndSelectionHandlers(dictTab, terminal);
        fnBindClipboardRequestHandler(dictPane, dictTab, terminal);
        fnBindScrollbackWheelHandler(dictPane, terminal);
        fnBindSelectionInterception();
        if (fbTerminalIsAvailableHere()) {
            fnArmLazyShellDial(dictPane, dictTab, terminal, elContainer);
        } else {
            fnRenderTerminalUnavailableNotice(terminal);
        }
        fnBindTerminalResize(dictPane, dictTab, elContainer, fitAddon);

        /* Fit once the container is laid out, not before: an early fit
           lands at the wrong width and the corrective fit then reflows
           the buffer, duplicating wrapped scrollback lines. */
        fnRefitTabPreservingSelection(dictTab, fitAddon);
        fnScheduleRefit(dictTab, fitAddon);

        terminal.focus();
    }

    /* Ctrl+Insert is the copy shortcut that cannot be taken away.

       Ctrl+Shift+C is the conventional terminal copy on Linux and is
       ALSO Firefox's Inspector shortcut. Whether the page ever
       receives it was measured to differ between two Firefox installs
       on two Linux distributions -- same browser, same page, same
       version of this file: on one it copies, on the other the
       developer tools open over the researcher's work and the
       keystroke never reaches this handler at all. A copy shortcut
       whose arrival depends on which machine you sat down at is not a
       copy shortcut, so the pane also accepts Ctrl+Insert, which no
       browser reserves.

       Ctrl+Shift+C is kept because where it does arrive it is what a
       Linux researcher will reach for first. */
    function fbHandleCopyKeyEvent(event, terminal) {
        if (event.type !== "keydown") return true;
        var sKey = String(event.key).toLowerCase();
        var bMacintoshCopy = sKey === "c" && event.metaKey
            && !event.ctrlKey;
        var bLinuxCopy = sKey === "c" && event.ctrlKey && event.shiftKey;
        var bInsertCopy = sKey === "insert" && event.ctrlKey;
        if (!bMacintoshCopy && !bLinuxCopy && !bInsertCopy) return true;
        /* Swallowed whether or not anything is selected. Returning
           early on an empty selection let the keystroke fall through
           to the browser, so the SAME key copied or opened a
           developer tool depending on state the researcher cannot
           see. Doing nothing is the right answer to "copy with
           nothing selected". */
        event.preventDefault();
        if (!terminal.hasSelection()) return false;
        VaibifyFileOps.fnCopyToClipboard(terminal.getSelection());
        return false;
    }

    function fnFlushDeferredFit(dictTab) {
        if (!dictTab.bFitDeferred) return;
        if (dictTab.terminal && dictTab.terminal.hasSelection()) return;
        /* Through the same road as every other refit, so a fit
           released here is ordered against the PTY exactly like one
           the observer raised -- and is logged. A raw fitAddon.fit()
           here would reflow the buffer immediately and hand the copy
           path its own private copy of the repaint race. */
        fnRefitTabPreservingSelection(dictTab, dictTab.fitAddon);
    }

    /* Copy-on-select: onSelectionChange fires repeatedly during a
       drag, so the copy is debounced until the selection has been
       stable briefly — intermediate copies are harmless (the final
       selection overwrites them) but pointless. The quiet clipboard
       path never shows toasts and never uses the focus-stealing
       textarea fallback: a missed background copy is recoverable via
       Cmd+C or right-click, a focus theft on every selection is not. */
    var I_COPY_ON_SELECT_DELAY_MS = 200;

    /* The debounce delays the WRITE, never the READ. A program that
       reads the mouse-release byte can clear the selection before the
       delay elapses -- measured at 48ms against this 200ms delay, on
       a real agent in a real pane -- and reading at flush time lost
       the researcher's copy twice over: the clearing selection event
       cancelled the pending timer on its way through, and the flush
       that did survive found nothing left to read. So the text is
       captured while it is still the researcher's, and an empty
       selection no longer cancels a copy already scheduled. */
    function fnScheduleCopyOnSelect(dictTab, terminal) {
        if (!terminal.hasSelection()) return;
        if (dictTab.iCopyOnSelectTimer) {
            window.clearTimeout(dictTab.iCopyOnSelectTimer);
        }
        dictTab.sPendingSelection = terminal.getSelection();
        dictTab.iCopyOnSelectTimer = window.setTimeout(function () {
            dictTab.iCopyOnSelectTimer = null;
            var sSelection = dictTab.sPendingSelection;
            dictTab.sPendingSelection = "";
            if (sSelection) {
                VaibifyFileOps.fnCopyToClipboardWithoutStealingFocus(
                    sSelection, S_COPY_ON_SELECT_REFUSAL_MESSAGE);
            }
        }, I_COPY_ON_SELECT_DELAY_MS);
    }

    /* A browser lets a page write the clipboard only for a few seconds
       after the researcher's last press, and this copy is written
       after the RELEASE, so a long drag can outlast that permission
       (measured in Firefox; see docs/developers.md). The sentence
       names that as a possibility, never as the cause: one refusal
       after one long drag does not establish why that write failed.
       Right-clicking the highlight is a fresh press, so it retries. */
    var S_COPY_ON_SELECT_REFUSAL_MESSAGE =
        "The browser refused the copy. Long selections can outlast its " +
        "clipboard permission. Right-click the highlighted text to try " +
        "again.";

    function fnCopySelectionOnRightClick(event, terminal) {
        if (!terminal.hasSelection()) return;
        event.preventDefault();
        event.stopPropagation();
        VaibifyFileOps.fnCopyToClipboard(terminal.getSelection());
    }

    function fnBindCopyAndSelectionHandlers(dictTab, terminal) {
        terminal.attachCustomKeyEventHandler(function (event) {
            return fbHandleCopyKeyEvent(event, terminal);
        });
        dictTab.disposableOnSelectionChange =
            terminal.onSelectionChange(function () {
                fnFlushDeferredFit(dictTab);
                fnScheduleCopyOnSelect(dictTab, terminal);
            });
        terminal.element.addEventListener("contextmenu",
            function (event) {
                fnCopySelectionOnRightClick(event, terminal);
            });
    }

    /* --- A program asking to set the clipboard (OSC 52) ---

       Inside a container there is no clipboard program, so Claude Code
       copies -- /copy, its login URL -- by printing OSC 52, an escape
       sequence asking the TERMINAL to set the clipboard. The vendored
       xterm has no handler for it, so every such copy was dropped and
       the researcher's paste came up with whatever was there before.

       A program in the pane is not the researcher, so nothing reaches
       the clipboard on its word alone: the request is shown with a
       preview, and only the researcher's click on Copy writes it. A
       READ ("?") is never answered, because answering would hand
       whatever the researcher last copied to any program that asks.

       A request belongs to the TAB whose program sent it, not to the
       pane, so a background tab's request waits on that tab. Each bar
       is built for one request and its Copy closes over that
       request's own text: a request arriving while a bar shows never
       changes it, and is held as the single next one instead. Copy
       stays disabled for its first second, so a bar a program times
       to appear under the pointer cannot take a click meant for
       something else. */
    var I_CLIPBOARD_REQUEST_MAX_ENCODED_CHARACTERS = 1400000;
    var I_CLIPBOARD_REQUEST_MAX_DECODED_BYTES = 1000000;
    var I_CLIPBOARD_PREVIEW_CHARACTERS = 120;
    var I_CLIPBOARD_COPY_ARMING_DELAY_MS = 1000;

    function fbaDecodeBase64OrNull(sEncoded) {
        var sBinary;
        try {
            sBinary = window.atob(sEncoded);
        } catch (error) {
            return null;
        }
        var baBytes = new Uint8Array(sBinary.length);
        for (var iIndex = 0; iIndex < sBinary.length; iIndex++) {
            baBytes[iIndex] = sBinary.charCodeAt(iIndex);
        }
        return baBytes;
    }

    function fsDecodeUtf8OrNull(baBytes) {
        try {
            return new TextDecoder("utf-8", {fatal: true}).decode(baBytes);
        } catch (error) {
            return null;
        }
    }

    /* The payload after "52;" is "Pc;Pd": the selection names, then
       the base64 text. Returns null for anything that is not a write
       of real text -- a read, a clear, a malformed or undecodable
       payload -- and a refusal for one too large to accept, which is
       judged on the encoded length BEFORE anything is decoded. */
    function fdictParseClipboardRequest(sData) {
        var iSeparator = sData.indexOf(";");
        if (iSeparator < 0) return null;
        var sEncoded = sData.slice(iSeparator + 1);
        if (sEncoded === "" || sEncoded === "?") return null;
        if (sEncoded.length > I_CLIPBOARD_REQUEST_MAX_ENCODED_CHARACTERS) {
            return {sKind: "refused"};
        }
        var baBytes = fbaDecodeBase64OrNull(sEncoded);
        if (!baBytes || baBytes.length === 0) return null;
        if (baBytes.length > I_CLIPBOARD_REQUEST_MAX_DECODED_BYTES) {
            return {sKind: "refused"};
        }
        var sText = fsDecodeUtf8OrNull(baBytes);
        if (!sText) return null;
        return {sKind: "copy", sText: sText};
    }

    function fiCountCharacters(sText) {
        return sText.replace(/[\ud800-\udbff][\udc00-\udfff]/g, "_").length;
    }

    /* A preview that let a program's control or reordering characters
       act would show the researcher something other than what Copy
       writes, so each is drawn as a visible stand-in. */
    var REGEX_INVISIBLE_CHARACTERS =
        /[\u0000-\u001f\u007f-\u009f\u200b-\u200f\u202a-\u202e\u2066-\u2069]/g;

    function fsMakeInvisibleCharactersVisible(sText) {
        return sText.replace(REGEX_INVISIBLE_CHARACTERS, function (sChar) {
            var iCode = sChar.charCodeAt(0);
            if (sChar === "\n") return "\u21b5";
            if (sChar === "\t") return "\u2192";
            if (iCode < 0x20) return String.fromCharCode(0x2400 + iCode);
            if (iCode === 0x7f) return "\u2421";
            return "<U+" + ("000" + iCode.toString(16).toUpperCase())
                .slice(-4) + ">";
        });
    }

    function fsBuildClipboardPreview(sText) {
        var listCharacters = Array.from(
            sText.slice(0, 2 * I_CLIPBOARD_PREVIEW_CHARACTERS));
        var sPreview = listCharacters.slice(
            0, I_CLIPBOARD_PREVIEW_CHARACTERS).join("");
        var bTruncated = sPreview.length < sText.length;
        return fsMakeInvisibleCharactersVisible(sPreview)
            + (bTruncated ? "\u2026" : "");
    }

    function fbTabIsActiveInPane(dictPane, dictTab) {
        return dictPane.listTabs[dictPane.iActiveTabIndex] === dictTab;
    }

    function fnBindClipboardRequestHandler(dictPane, dictTab, terminal) {
        dictTab.disposableClipboardHandler =
            terminal.parser.registerOscHandler(52, function (sData) {
                var dictRequest = fdictParseClipboardRequest(sData);
                if (dictRequest) {
                    fnReceiveClipboardRequest(dictPane, dictTab, dictRequest);
                }
                return true;
            });
    }

    function fnReceiveClipboardRequest(dictPane, dictTab, dictRequest) {
        if (!dictTab.dictClipboardRequest) {
            dictTab.dictClipboardRequest = dictRequest;
        } else {
            dictTab.dictHeldClipboardRequest = dictRequest;
        }
        fnRenderPaneTabs(dictPane.iId);
    }

    function fnResolveClipboardRequest(dictPane, dictTab, dictRequest) {
        if (dictTab.dictClipboardRequest !== dictRequest) return;
        dictTab.dictClipboardRequest = dictTab.dictHeldClipboardRequest;
        dictTab.dictHeldClipboardRequest = null;
        fnRenderPaneTabs(dictPane.iId);
        if (dictTab.terminal && fbTabIsActiveInPane(dictPane, dictTab)) {
            dictTab.terminal.focus();
        }
    }

    /* Rendered for the ACTIVE tab only. The bar shown for the same
       request is kept rather than rebuilt, so the held-request note
       can change without the preview or the Copy behind it changing;
       any other request gets a bar of its own. */
    function fnRenderClipboardRequestBar(dictPane) {
        var dictTab = dictPane.listTabs[dictPane.iActiveTabIndex];
        var dictRequest = dictTab ? dictTab.dictClipboardRequest : null;
        var elBar = dictPane.elClipboardBar;
        if (elBar && elBar.isConnected && dictRequest
                && dictPane.dictClipboardRequestShown === dictRequest) {
            fnRenderHeldClipboardRequestNote(elBar, dictTab);
            return;
        }
        if (elBar) elBar.remove();
        dictPane.elClipboardBar = null;
        dictPane.dictClipboardRequestShown = null;
        if (!dictRequest) return;
        elBar = felBuildClipboardRequestBar(dictPane, dictTab, dictRequest);
        dictPane.elPane.querySelector(".terminal-pane-container")
            .appendChild(elBar);
        dictPane.elClipboardBar = elBar;
        dictPane.dictClipboardRequestShown = dictRequest;
        fnRenderHeldClipboardRequestNote(elBar, dictTab);
    }

    function fnRenderHeldClipboardRequestNote(elBar, dictTab) {
        var elNote = elBar.querySelector(".terminal-clipboard-request-held");
        elNote.textContent = dictTab.dictHeldClipboardRequest
            ? "1 newer request is waiting." : "";
    }

    function felBuildClipboardRequestBar(dictPane, dictTab, dictRequest) {
        var elBar = document.createElement("div");
        elBar.className = "terminal-clipboard-request";
        elBar.setAttribute("role", "status");
        var elLine = document.createElement("div");
        elLine.className = "terminal-clipboard-request-line";
        elBar.appendChild(elLine);
        if (dictRequest.sKind === "copy") {
            fnFillClipboardCopyLine(elLine, dictPane, dictTab, dictRequest);
        } else {
            elLine.appendChild(document.createTextNode(
                "The program in this terminal asked to copy more than " +
                "1 MB of text. vaibify refused it, and nothing was " +
                "copied. "));
        }
        var elDismiss = felBuildClipboardBarButton("Dismiss");
        elDismiss.addEventListener("click", function () {
            fnResolveClipboardRequest(dictPane, dictTab, dictRequest);
        });
        elLine.appendChild(elDismiss);
        fnAppendClipboardBarLine(elBar, "terminal-clipboard-request-hint",
            "To select text yourself instead, hold " +
            VaibifyUtilities.fsNameSelectionModifierKey() +
            " while dragging.");
        fnAppendClipboardBarLine(
            elBar, "terminal-clipboard-request-status", "");
        fnAppendClipboardBarLine(
            elBar, "terminal-clipboard-request-held", "");
        return elBar;
    }

    function fnFillClipboardCopyLine(elLine, dictPane, dictTab, dictRequest) {
        elLine.appendChild(document.createTextNode(
            "The program in this terminal wants to copy " +
            fiCountCharacters(dictRequest.sText).toLocaleString("en-US") +
            " characters: "));
        var elPreview = document.createElement("code");
        elPreview.className = "terminal-clipboard-request-preview";
        elPreview.textContent = fsBuildClipboardPreview(dictRequest.sText);
        elLine.appendChild(elPreview);
        elLine.appendChild(document.createTextNode(" "));
        var elCopy = felBuildClipboardBarButton("Copy");
        elCopy.classList.add("btn-primary", "terminal-clipboard-request-copy");
        fnArmClipboardCopyAfterDelay(elCopy);
        elCopy.addEventListener("click", function () {
            fnCopyClipboardRequest(elCopy, dictPane, dictTab, dictRequest);
        });
        elLine.appendChild(elCopy);
    }

    function fnArmClipboardCopyAfterDelay(elCopy) {
        elCopy.disabled = true;
        window.setTimeout(function () {
            elCopy.disabled = false;
        }, I_CLIPBOARD_COPY_ARMING_DELAY_MS);
    }

    /* The write starts inside the click itself, which is what Firefox
       and Safari require of a clipboard write. The bar stays up after
       a refusal, so the researcher can try again from it. */
    function fnCopyClipboardRequest(elCopy, dictPane, dictTab, dictRequest) {
        elCopy.disabled = true;
        VaibifyFileOps.fpromiseCopyText(dictRequest.sText).then(
            function (bCopied) {
                if (bCopied) {
                    VaibifyApp.fnShowToast("Copied to clipboard", "success");
                    fnResolveClipboardRequest(dictPane, dictTab, dictRequest);
                    return;
                }
                var elStatus = elCopy.closest(".terminal-clipboard-request")
                    .querySelector(".terminal-clipboard-request-status");
                elStatus.textContent = "Copy failed: the browser refused " +
                    "the clipboard write. Click Copy to try again.";
                elCopy.disabled = false;
            });
    }

    function felBuildClipboardBarButton(sLabel) {
        var elButton = document.createElement("button");
        elButton.type = "button";
        elButton.className = "btn terminal-clipboard-request-button";
        elButton.textContent = sLabel;
        return elButton;
    }

    function fnAppendClipboardBarLine(elBar, sClassName, sText) {
        var elLine = document.createElement("div");
        elLine.className = sClassName;
        elLine.textContent = sText;
        elBar.appendChild(elLine);
    }

    /* --- Reaching the scrollback ---

       A full-screen program (an agent, vim, htop) turns on mouse
       reporting, and xterm then forwards the WHEEL to it — so the
       researcher's own scrollback becomes unreachable for as long as
       that program runs. Option+drag overrides the same capture for
       selection, but there is no built-in override for the wheel, and
       xterm's drag-scroll only engages once the pointer leaves the
       pane. The measured consequence was a hard ceiling of one
       screenful on anything that could be selected or copied.

       Shift+wheel therefore scrolls the viewport UNCONDITIONALLY,
       rather than detecting capture and reacting to it. The state it
       would detect is not stable: the container's agent self-updates,
       so whether the wheel is captured can change under a researcher
       who changed nothing. A single behaviour in both states is the
       only one that stays true across that.

       The pane's "Select text" mode takes the wheel on the same
       terms: while it is on, the mouse belongs to the pane, and a
       wheel that still went to the program would make the mode a
       half-promise. */

    var _I_FALLBACK_CELL_HEIGHT_PIXELS = 17;

    /* The browser remaps a shifted wheel onto the HORIZONTAL axis, so
       the very gesture this handler exists for arrives with deltaY 0
       and its magnitude in deltaX. Reading deltaY alone measured zero
       lines on every real Shift+scroll — and since the handler still
       claimed the event, it SUPPRESSED the scroll rather than
       performing it, which is worse than not having been written.
       (The browser-lane test did not catch it: Playwright's
       mouse.wheel writes deltaY directly and does not reproduce the
       remap, so the suite drove a shape no browser sends.) */
    function ffMeasureWheelDelta(event) {
        return event.deltaY || event.deltaX;
    }

    function fiMeasureWheelScrollLines(event, terminal) {
        var fDelta = ffMeasureWheelDelta(event);
        if (event.deltaMode === 1) return Math.round(fDelta);
        if (event.deltaMode === 2) {
            return Math.round(fDelta) * terminal.rows;
        }
        var fCellHeight = _I_FALLBACK_CELL_HEIGHT_PIXELS;
        if (terminal.element && terminal.rows > 0) {
            fCellHeight = terminal.element.clientHeight / terminal.rows;
        }
        var iLines = Math.round(fDelta / Math.max(fCellHeight, 1));
        if (iLines !== 0 || fDelta === 0) return iLines;
        /* A trackpad emits many sub-cell deltas; rounding each to zero
           would make Shift+wheel do nothing at all on a trackpad. */
        return fDelta > 0 ? 1 : -1;
    }

    function fbHandleScrollbackWheelEvent(dictPane, event, terminal) {
        if (!event.shiftKey && !dictPane.bSelectTextMode) return true;
        var iLines = fiMeasureWheelScrollLines(event, terminal);
        /* Never swallow a wheel this handler did not act on: claiming
           the event while scrolling nothing is how the remap above
           turned a fix into a regression. */
        if (iLines === 0) return true;
        event.preventDefault();
        terminal.scrollLines(iLines);
        return false;
    }

    function fnBindScrollbackWheelHandler(dictPane, terminal) {
        terminal.attachCustomWheelEventHandler(function (event) {
            return fbHandleScrollbackWheelEvent(dictPane, event, terminal);
        });
    }

    /* --- Selecting text a program is holding the mouse against ---

       The same capture that takes the wheel takes the DRAG, and the
       measured consequence is worse than an unreachable scrollback.
       With an agent running, a plain drag in this pane selects
       nothing at all, and the forwarded press counts as input, so
       the pane jumps to its newest line -- measured on a real pane,
       a researcher parked 1700 rows back was thrown to the bottom by
       the very gesture they began in order to copy.

       xterm has one override for this and it is a modifier the
       researcher has to already know: Option on macOS, Shift
       everywhere else. A modifier that differs by platform and
       appears nowhere in the interface is not an override anybody
       finds. The pane therefore carries a VISIBLE mode instead:
       while "Select text" is on, every mouse event is handed to
       xterm wearing that platform's own force-selection modifier, so
       selection engages and the forwarding is skipped for exactly as
       long as the button says it is.

       The modifier is injected rather than detected-and-branched.
       Whether a program holds the mouse changes under a researcher
       who changed nothing -- the container's agent self-updates --
       and the one question asked of that state is asked per event,
       at the instant the event happens, never remembered. */

    function fbProgramHoldsTheMouse(terminal) {
        return !!terminal.modes
            && terminal.modes.mouseTrackingMode !== "none";
    }

    function fbSelectTextModeApplies(dictPane, terminal) {
        return dictPane.bSelectTextMode === true
            && fbProgramHoldsTheMouse(terminal);
    }

    /* How far the pointer must travel past the pane's edge to reach
       xterm's top autoscroll speed.

       xterm ramps from 1 to 15 lines per 50ms over 50 pixels of
       overshoot, and this pane leaves roughly 30 pixels between its
       last row and the bottom of the browser window. Crossing the
       edge at all therefore measured ~300 lines a second, running
       the length of the scrollback in under a second: there is no
       speed in that at which a researcher can stop on the line they
       want.

       Presenting the overshoot COMPRESSED stretches that ramp over
       300 pixels instead -- about 40 lines a second thirty pixels
       past the edge, with full speed still available by shoving the
       pointer well away. It is applied to the coordinate xterm
       reads rather than by a scroll loop of our own, so xterm's
       selection still extends exactly as it always has and there is
       no second implementation of selection geometry to drift. */
    var F_AUTOSCROLL_OVERSHOOT_COMPRESSION = 6;

    function ffCompressAutoscrollOvershoot(fClientY, terminal) {
        var elScreen = terminal.element
            && terminal.element.querySelector(".xterm-screen");
        if (!elScreen) return fClientY;
        var dictRect = elScreen.getBoundingClientRect();
        if (fClientY >= dictRect.top && fClientY <= dictRect.bottom) {
            return fClientY;
        }
        var fEdge = fClientY < dictRect.top ? dictRect.top : dictRect.bottom;
        return fEdge
            + (fClientY - fEdge) / F_AUTOSCROLL_OVERSHOOT_COMPRESSION;
    }

    /* Re-dispatched on the ORIGINAL target, so everything else bound
       along that path -- the lazy shell dial among them -- still sees
       the gesture. */
    var S_REDISPATCHED_MARK = "bVaibifyRedispatched";

    function fnDispatchTransformedMouseEvent(
        event, sType, fClientY, bForceSelection
    ) {
        /* The same answer the help text gives the researcher, from
           the same place: a modifier injected here that the help
           does not name is a gesture nobody can be told about. */
        var bMacintosh = VaibifyUtilities.fbPlatformIsMacintosh();
        var eventCopy = new MouseEvent(sType, {
            bubbles: true,
            cancelable: true,
            view: window,
            detail: event.detail,
            clientX: event.clientX,
            clientY: fClientY,
            screenX: event.screenX,
            screenY: event.screenY,
            button: event.button,
            buttons: event.buttons,
            ctrlKey: event.ctrlKey,
            metaKey: event.metaKey,
            altKey: event.altKey || (bForceSelection && bMacintosh),
            shiftKey: event.shiftKey || (bForceSelection && !bMacintosh),
        });
        eventCopy[S_REDISPATCHED_MARK] = true;
        event.target.dispatchEvent(eventCopy);
    }

    function fnRedispatchMouseEvent(event, fClientY, bForceSelection) {
        event.stopPropagation();
        event.preventDefault();
        fnDispatchTransformedMouseEvent(
            event, event.type, fClientY, bForceSelection);
    }

    function fdictLocateActiveTabUnderEvent(event) {
        if (!event.target || !event.target.closest) return null;
        /* The clipboard notice sits inside the pane, over the text,
           and a press on its buttons is not a press in the terminal. */
        if (event.target.closest(".terminal-clipboard-request")) return null;
        var elContainer = event.target.closest(".terminal-pane-container");
        if (!elContainer) return null;
        var dictLocated = null;
        listPanes.forEach(function (dictPane) {
            if (!dictPane.elPane.contains(elContainer)) return;
            if (dictPane.iActiveTabIndex < 0) return;
            dictLocated = {
                dictPane: dictPane,
                dictTab: dictPane.listTabs[dictPane.iActiveTabIndex],
            };
        });
        if (!dictLocated || !dictLocated.dictTab
            || !dictLocated.dictTab.terminal) {
            return null;
        }
        return dictLocated;
    }

    /* The drag is remembered because the pointer leaves the pane --
       reaching text off the bottom is the whole point -- so from the
       first move onward the event's target says nothing about which
       terminal is being selected in. */
    var dictActiveSelectionDrag = null;

    function fnHandleSelectionMouseDown(event) {
        if (event[S_REDISPATCHED_MARK] || event.button !== 0) return;
        var dictLocated = fdictLocateActiveTabUnderEvent(event);
        if (!dictLocated) return;
        dictLocated.fLastClientY = event.clientY;
        dictLocated.fTravel = 0;
        dictActiveSelectionDrag = dictLocated;
        var terminal = dictLocated.dictTab.terminal;
        if (!fbSelectTextModeApplies(dictLocated.dictPane, terminal)) return;
        fnRedispatchMouseEvent(event, event.clientY, true);
        /* Suppressing the press's default action suppresses the focus
           that came with it, and a pane that stops taking keystrokes
           the moment you select in it is not a pane. */
        terminal.focus();
    }

    function fnHandleSelectionMouseMove(event) {
        if (event[S_REDISPATCHED_MARK] || !dictActiveSelectionDrag) return;
        var terminal = dictActiveSelectionDrag.dictTab.terminal;
        if (!terminal) return;
        var bForceSelection = fbSelectTextModeApplies(
            dictActiveSelectionDrag.dictPane, terminal);
        var fClientY = ffResolveDragCoordinate(
            dictActiveSelectionDrag, terminal, event.clientY);
        if (!bForceSelection && fClientY === event.clientY) return;
        fnRedispatchMouseEvent(event, fClientY, bForceSelection);
    }

    function fnHandleSelectionMouseUp(event) {
        if (event[S_REDISPATCHED_MARK] || !dictActiveSelectionDrag) return;
        var dictPane = dictActiveSelectionDrag.dictPane;
        var terminal = dictActiveSelectionDrag.dictTab.terminal;
        dictActiveSelectionDrag = null;
        if (!terminal) return;
        if (!fbSelectTextModeApplies(dictPane, terminal)) return;
        /* The release is held back too. Forwarding a release the
           program never saw the press for would hand it a phantom
           click, and it counts as input, which scrolls the pane to
           its newest line -- discarding the view the researcher just
           dragged to reach. */
        fnRedispatchMouseEvent(event, event.clientY, true);
    }

    /* Leaving the window is where this gesture goes to die.

       xterm recomputes its autoscroll speed ONLY when a mousemove
       arrives, and it keeps applying the last speed it computed. So
       the speed is zero -- permanently, however long the researcher
       holds the mouse out there -- unless some mousemove actually
       landed below the pane's last row. Two things conspire to make
       sure none does. Browsers disagree about whether a pointer
       outside the window reports at all (Chromium keeps sending,
       Firefox was reported not to), and there are only about thirty
       pixels between the pane's last row and the window's edge --
       narrower than one frame of a brisk drag at 60Hz, so the strip
       can be crossed with no sample inside it. Reported from a real
       Firefox: press Option, drag below the window, nothing moves.

       The exit is itself the missing event. A pointer leaving the
       window fires mouseout with a NULL relatedTarget, carrying the
       coordinate it left by, and handing xterm that one coordinate
       sets a speed its own timer then keeps applying until the
       pointer returns or the button comes up.

       NOT MEASURED IN FIREFOX. This machine could not launch one
       (both cached Playwright builds fail), and no automation
       framework will move a pointer outside the viewport, which is
       the gesture in question. What IS measured is the mechanism:
       with the speed left at zero, a pane scrolls nowhere, and this
       path sets it. If Firefox also withholds the boundary event,
       this does not reach far enough -- and that is a statement
       about what was verified, not a hedge about whether it works. */

    /* The rate a pane scrolls at while the pointer is parked outside
       the window. It cannot be modulated -- a browser that has
       stopped reporting the pointer cannot say how far out it has
       gone -- so it is chosen to be readable rather than quick: five
       pixels past the edge is two lines per 50ms, about forty lines
       a second. */
    var F_WINDOW_EXIT_OVERSHOOT_PIXELS = 5;

    /* WHICH EDGE the pointer left by is read from the drag's own
       travel, never from the boundary event's coordinates. Firefox
       reports that event at clientY 0, so reading it concluded "left
       via the top" for a drag heading straight down and scrolled the
       pane backwards -- measured in CI, 3791 pixels the wrong way.
       The drag itself is not ambiguous: it was going somewhere, and
       the direction it was going is the edge it left by.

       Travel rather than position, because position alone cannot
       answer the case this exists for. A flick that skips the strip
       between the pane's last row and the window edge leaves its
       last sample INSIDE the pane, where the position says nothing
       and the direction says everything. */
    function fnRememberDragTravel(dictDrag, fClientY) {
        if (dictDrag.fLastClientY !== undefined) {
            var fStep = fClientY - dictDrag.fLastClientY;
            /* The last NONZERO step, because a drag that pauses has
               not changed its mind about where it was going. */
            if (fStep !== 0) dictDrag.fTravel = fStep;
        }
        dictDrag.fLastClientY = fClientY;
    }

    /* A COORDINATE THAT CONTRADICTS THE DRAG IS NOT BELIEVED.

       Measured in CI, with the pointer dragged 80 pixels below a
       window 720 tall and a pane ending at 690, Firefox reports the
       move at clientY -86 -- above the top of the page. Chromium
       reports the same gesture as 800. Firefox's exit event arrives
       correctly first, so the recovery fires and is then overridden
       by a stream of coordinates claiming the pointer teleported 768
       pixels upward between two frames. The pane ran to the top of
       its buffer: 3791 pixels the wrong way.

       A pointer cannot cross the pane without being seen crossing
       it. So a coordinate landing beyond the edge OPPOSITE to the
       way the drag was travelling is not a position, and it is not
       believed: the drag continues off the edge it was actually
       heading for. Travel is not updated from such an event either,
       or two of them would agree the drag had reversed.

       This is deliberately not a Firefox branch. Which engine
       mangles which coordinate is exactly the sort of fact that goes
       stale, and a rule that reads "believe the drag over a
       contradiction" is true on an engine nobody has tested yet. */
    function ffResolveDragCoordinate(dictDrag, terminal, fClientY) {
        var elScreen = terminal.element
            && terminal.element.querySelector(".xterm-screen");
        if (!elScreen) return fClientY;
        var dictRect = elScreen.getBoundingClientRect();
        if (fClientY < dictRect.top && dictDrag.fTravel > 0) {
            return dictRect.bottom + F_WINDOW_EXIT_OVERSHOOT_PIXELS;
        }
        if (fClientY > dictRect.bottom && dictDrag.fTravel < 0) {
            return dictRect.top - F_WINDOW_EXIT_OVERSHOOT_PIXELS;
        }
        fnRememberDragTravel(dictDrag, fClientY);
        return ffCompressAutoscrollOvershoot(fClientY, terminal);
    }

    function ffPlaceExitJustOutsideThePane(dictDrag, terminal) {
        var elScreen = terminal.element
            && terminal.element.querySelector(".xterm-screen");
        if (!elScreen) return null;
        var dictRect = elScreen.getBoundingClientRect();
        var fLastClientY = dictDrag.fLastClientY;
        var bLeftBelow = dictDrag.fTravel > 0
            || fLastClientY >= dictRect.bottom;
        var bLeftAbove = dictDrag.fTravel < 0
            || fLastClientY <= dictRect.top;
        if (bLeftBelow) {
            return dictRect.bottom + F_WINDOW_EXIT_OVERSHOOT_PIXELS;
        }
        if (bLeftAbove) {
            return dictRect.top - F_WINDOW_EXIT_OVERSHOOT_PIXELS;
        }
        /* A drag that was going nowhere, still inside the pane. There
           is no evidence of an edge, and guessing one would scroll a
           researcher away from what they were reading. */
        return null;
    }

    function fnHandleSelectionPointerLeftWindow(event) {
        if (event[S_REDISPATCHED_MARK] || !dictActiveSelectionDrag) return;
        /* A null relatedTarget is what distinguishes leaving the
           WINDOW from crossing between two elements inside it, and
           only the first one strands the drag. */
        if (event.relatedTarget) return;
        var terminal = dictActiveSelectionDrag.dictTab.terminal;
        if (!terminal) return;
        var fClientY = ffPlaceExitJustOutsideThePane(
            dictActiveSelectionDrag, terminal);
        if (fClientY === null) return;
        fnDispatchTransformedMouseEvent(
            event, "mousemove", fClientY,
            fbSelectTextModeApplies(dictActiveSelectionDrag.dictPane,
                                    terminal));
    }

    var bSelectionInterceptionBound = false;

    function fnBindSelectionInterception() {
        if (bSelectionInterceptionBound) return;
        bSelectionInterceptionBound = true;
        /* Capture phase on the window: xterm listens for the press on
           its own element and for the drag on the document, and both
           have to receive the transformed event rather than the
           original. */
        window.addEventListener(
            "mousedown", fnHandleSelectionMouseDown, true);
        window.addEventListener(
            "mousemove", fnHandleSelectionMouseMove, true);
        window.addEventListener("mouseup", fnHandleSelectionMouseUp, true);
        /* Both names, because which one an engine sends for a
           window exit is exactly the kind of difference this machine
           cannot measure, and a duplicate costs nothing: the second
           hands xterm the same coordinate as the first. */
        window.addEventListener(
            "mouseout", fnHandleSelectionPointerLeftWindow, true);
        window.addEventListener(
            "mouseleave", fnHandleSelectionPointerLeftWindow, true);
    }

    /* The whole buffer, with wrapped rows rejoined into the line the
       program actually wrote. This is the path that needs no gesture
       at all: it cannot be defeated by a program holding the mouse,
       which is what makes it the reliable way to get an agent's
       answer out of the pane. */
    function flistReadBufferLines(buffer) {
        var listLines = [];
        for (var iRow = 0; iRow < buffer.length; iRow++) {
            var bufferLine = buffer.getLine(iRow);
            if (!bufferLine) continue;
            var sText = bufferLine.translateToString(true);
            if (bufferLine.isWrapped && listLines.length > 0) {
                listLines[listLines.length - 1] += sText;
            } else {
                listLines.push(sText);
            }
        }
        return listLines;
    }

    function fsReadTerminalScrollback(terminal) {
        var listLines = flistReadBufferLines(terminal.buffer.active);
        while (listLines.length > 0 &&
               listLines[listLines.length - 1] === "") {
            listLines.pop();
        }
        return listLines.join("\n");
    }

    function fnCopyPaneScrollback(iPaneId) {
        var dictPane = listPanes[iPaneId];
        if (!dictPane) return;
        var dictTab = dictPane.listTabs[dictPane.iActiveTabIndex];
        if (!dictTab || !dictTab.terminal) return;
        var sScrollback = fsReadTerminalScrollback(dictTab.terminal);
        if (!sScrollback) {
            VaibifyApp.fnShowToast(
                "This terminal has no output to copy yet.", "error");
            return;
        }
        VaibifyFileOps.fnCopyToClipboard(sScrollback);
    }

    function fbTerminalIsAvailableHere() {
        /* Both modes now (2026-08-15 ruling): a host project's shell
           is a real PTY on the researcher's own machine, journaled
           through the gated launch, and the server's per-session
           banner reminds them that processes can outlive the tab.
           The helper survives as the single gate a future
           unavailable mode would flip. */
        return true;
    }

    function flistTerminalUnavailableNotice() {
        /* Kept for the gate above: whatever mode flips it off next
           gets a pane that says something true instead of dialing a
           socket it knows will be refused. */
        return [
            "",
            "  A terminal is not available for this project.",
            "",
        ];
    }

    function fnRenderTerminalUnavailableNotice(terminal) {
        flistTerminalUnavailableNotice().forEach(function (sLine) {
            terminal.write(sLine + "\r\n");
        });
        terminal.options.cursorBlink = false;
    }

    /* --- Lazy shell dial ---
       A shell is a quarantine-bearing operation: once one has run,
       the container's quiescence can only be PROVEN settled, never
       assumed, and an unclean exit leaves a journal record that
       blocks the container until `vaibify reconcile`. Spawning the
       shell on workflow entry meant every visit staked that claim
       whether or not the researcher ever touched the pane — so the
       pane now renders armed but silent, and the socket dials (and
       the shell spawns) only on the researcher's first gesture into
       it, or when a caller explicitly sends a command. */

    function fnArmLazyShellDial(dictPane, dictTab, terminal, elContainer) {
        terminal.write(
            "\x1b[2m  A shell starts here on your first click or " +
            "keystroke.\x1b[0m\r\n");
        dictTab.disposableOnLazyData = terminal.onData(function () {
            fnDialTabShell(dictTab);
        });
        dictTab.fnLazyMousedown = function () {
            /* The container element is shared by every tab in the
               pane; only the visible tab's gesture may dial. */
            if (dictPane.listTabs[dictPane.iActiveTabIndex] === dictTab) {
                fnDialTabShell(dictTab);
            }
        };
        elContainer.addEventListener("mousedown", dictTab.fnLazyMousedown);
        dictTab.elLazyContainer = elContainer;
    }

    function fnDisarmLazyShellDial(dictTab) {
        if (dictTab.disposableOnLazyData) {
            dictTab.disposableOnLazyData.dispose();
        }
        dictTab.disposableOnLazyData = null;
        if (dictTab.elLazyContainer && dictTab.fnLazyMousedown) {
            dictTab.elLazyContainer.removeEventListener(
                "mousedown", dictTab.fnLazyMousedown);
        }
        dictTab.elLazyContainer = null;
        dictTab.fnLazyMousedown = null;
    }

    function fnDialTabShell(dictTab) {
        if (dictTab.websocket || !dictTab.terminal) return;
        if (!fbTerminalIsAvailableHere()) return;
        fnDisarmLazyShellDial(dictTab);
        _fnCancelShellRedial(dictTab);
        dictTab.iRedialAttempt = 0;
        dictTab.fRedialElapsedSeconds = 0;
        dictTab.terminal.reset();
        fnConnectTerminalWebSocket(dictTab, dictTab.terminal);
    }

    /* A dropped terminal socket used to write "[Connection closed]"
       and stop forever: the pane was dead until the researcher
       recreated the tab, which is not something a dashboard should
       ask for after a Wi-Fi blip.

       What comes back is a NEW shell, deliberately. The old one is
       gone -- closing the socket terminates the recorded session and
       proves it dead, which is what lets vaibify say anything honest
       about the project being quiet -- so the pane says the shell
       ended rather than pretending the session resumed. Anything a
       researcher needs to survive a disconnection belongs in a step,
       which is durable; a terminal is not. */

    function _fnReleaseSocketDisposables(dictTab) {
        if (dictTab.disposableOnData) dictTab.disposableOnData.dispose();
        dictTab.disposableOnData = null;
        if (dictTab.disposableOnResize) {
            dictTab.disposableOnResize.dispose();
        }
        dictTab.disposableOnResize = null;
    }

    function _fnCancelShellRedial(dictTab) {
        if (dictTab.iRedialTimer) {
            clearTimeout(dictTab.iRedialTimer);
        }
        dictTab.iRedialTimer = null;
    }

    function _ffNextRedialDelaySeconds(dictTab) {
        /* Same shape and the same budget as the pipeline socket: the
           window belongs to the SESSION, so a terminal that outlived
           it would be retrying against a revoked credential. */
        var fWindow = _F_REDIAL_WINDOW_DEFAULT_SECONDS;
        if (typeof VaibifyWebSocket !== "undefined" &&
                VaibifyWebSocket.ffGetReconnectWindowSeconds) {
            fWindow = VaibifyWebSocket.ffGetReconnectWindowSeconds();
        }
        var fDelay = Math.min(
            Math.pow(2, dictTab.iRedialAttempt || 0),
            _F_REDIAL_MAX_DELAY_SECONDS,
        );
        var fElapsed = dictTab.fRedialElapsedSeconds || 0;
        if (fElapsed + fDelay > fWindow - _F_REDIAL_MARGIN_SECONDS) {
            return -1;
        }
        return fDelay;
    }

    function _fnScheduleShellRedial(dictTab, terminal, event) {
        var iCode = event ? event.code : 0;
        /* A deliberate refusal answers the same way every time, and a
           normal close is the researcher leaving. Neither is retried. */
        var bNormal = iCode === 1000 || iCode === 1001;
        var bRefusal = iCode >= 4000 && iCode < 5000;
        if (bNormal || bRefusal || !fbTerminalIsAvailableHere()) return;
        var fDelay = _ffNextRedialDelaySeconds(dictTab);
        if (fDelay < 0) {
            terminal.write(
                "\x1b[33m[vaibify]\x1b[0m Reconnecting stopped — this " +
                "session has expired. Reload the dashboard to start a " +
                "new shell.\r\n");
            return;
        }
        dictTab.iRedialAttempt = (dictTab.iRedialAttempt || 0) + 1;
        dictTab.fRedialElapsedSeconds =
            (dictTab.fRedialElapsedSeconds || 0) + fDelay;
        terminal.write(
            "\x1b[2m  Reconnecting in " + fDelay + "s — a NEW shell " +
            "will start; the previous one has ended.\x1b[0m\r\n");
        dictTab.iRedialTimer = setTimeout(function () {
            dictTab.iRedialTimer = null;
            if (dictTab.websocket || !dictTab.terminal) return;
            fnConnectTerminalWebSocket(dictTab, dictTab.terminal);
        }, fDelay * 1000);
    }

    function fnConnectTerminalWebSocket(dictTab, terminal) {
        var sProtocol =
            window.location.protocol === "https:" ? "wss:" : "ws:";
        var sContainerId = VaibifyApp.fsGetContainerId();
        var sToken = VaibifyApp.fsGetSessionToken();
        var sLeaseId = VaibifyApp.fsGetLeaseId();
        var sUrl = sProtocol + "//" + window.location.host +
            "/ws/terminal/" + sContainerId +
            "?sToken=" + encodeURIComponent(sToken) +
            "&sLeaseId=" + encodeURIComponent(sLeaseId) +
            "&sTerminalId=" + encodeURIComponent(dictTab.sTerminalId || "");
        if (dictTab.dictWait) {
            sUrl += "&sRunId=" + encodeURIComponent(
                dictTab.dictWait.sRunId || "") +
                "&iPauseSequence=" + encodeURIComponent(
                    dictTab.dictWait.iPauseSequence);
        }
        var ws = new WebSocket(sUrl);
        dictTab.websocket = ws;
        ws.binaryType = "arraybuffer";

        ws.onopen = function () {
            /* This shell runs the step's command. A later redial starts
               a NEW shell that does not, and answers no wait. */
            dictTab.dictWait = null;
            dictTab.iRedialAttempt = 0;
            dictTab.fRedialElapsedSeconds = 0;
            ws.send(JSON.stringify({
                sType: "resize",
                iRows: terminal.rows,
                iColumns: terminal.cols,
            }));
            _fnTypePendingCommand(dictTab, ws);
        };

        ws.onmessage = function (event) {
            if (event.data instanceof ArrayBuffer) {
                terminal.write(new Uint8Array(event.data));
            } else if (typeof event.data === "string") {
                try {
                    var dictData = JSON.parse(event.data);
                    if (dictData.sType === "resizeApplied") {
                        fnAcknowledgeResize(dictTab, dictData);
                    } else if (dictData.sType === "error") {
                        terminal.write(
                            "\r\nError: " + dictData.sMessage + "\r\n"
                        );
                    }
                } catch (_) {
                    terminal.write(event.data);
                }
            }
        };

        ws.onclose = function (event) {
            if (dictTab.websocket !== ws) return;
            dictTab.websocket = null;
            _fnReleaseSocketDisposables(dictTab);
            if (ws.bClosingForRelease && event.code === _I_REJECT_BAD_TOKEN) {
                terminal.write(
                    "\r\n[This container was released; the shell ended]" +
                    "\r\n");
                return;
            }
            terminal.write(
                "\r\n" + fsDescribeTerminalClose(event) + "\r\n");
            _fnScheduleShellRedial(dictTab, terminal, event);
        };

        dictTab.disposableOnData = terminal.onData(function (sData) {
            if (ws.readyState === WebSocket.OPEN) {
                ws.send(new TextEncoder().encode(sData));
            }
        });

        /* Deliberately NOT sending a resize here. Every dimension
           change now goes out as a request BEFORE the buffer
           reflows (fnRequestResizeBeforeReflowing), so this fires
           only as the LAST step of a resize the hub has already
           applied. Sending again would ask for what was just done
           and buy a second, pointless round trip. The one resize
           that still travels on its own is the initial sync in
           ws.onopen, which tells a brand-new shell the size the pane
           already is. */
    }

    /* The deliberate close codes, named. A researcher told only
       "[Connection closed]" for a refusal reads it as a network fault
       and retries forever; each of these sends them somewhere
       different, which is the whole reason the server keeps them
       distinct. */
    /* The redial budget. The window itself belongs to the session and
       is answered by VaibifyWebSocket, which was told it by the
       server; this default only covers the moment before a connect
       handshake has landed. */
    var _F_REDIAL_WINDOW_DEFAULT_SECONDS = 15;
    var _F_REDIAL_MAX_DELAY_SECONDS = 30;
    var _F_REDIAL_MARGIN_SECONDS = 2;

    var _I_REJECT_TERMINAL_DISABLED = 4503;
    var _I_REJECT_TERMINAL_NOT_ON_HOST = 4504;
    var _I_REJECT_POISONED = 4423;
    var _I_REJECT_BAD_ORIGIN = 4003;
    var _I_REJECT_BAD_TOKEN = 4401;
    var _I_REJECT_FOREIGN_LEASE = 4403;
    var _I_REJECT_DUPLICATE_SESSION = 4409;

    /* The authorization refusals reach this pane exactly as often as
       the terminal-specific ones do, and used to arrive as
       "[Connection closed]" -- the very reading the server keeps the
       codes distinct to prevent. A browser RESTART is the ordinary way
       to earn one: the per-browser credential and the container lease
       both live in sessionStorage, which the restart clears, so the
       socket is refused for a reason the researcher can act on while
       the pane reported a network fault they cannot. The recovery
       differs per code, so each names its own. */
    var DICT_TERMINAL_CLOSE_MESSAGES = {};
    DICT_TERMINAL_CLOSE_MESSAGES[_I_REJECT_TERMINAL_DISABLED] =
        "[Terminals are disabled in this build]";
    DICT_TERMINAL_CLOSE_MESSAGES[_I_REJECT_TERMINAL_NOT_ON_HOST] =
        "[This project runs on your machine; use your own shell]";
    DICT_TERMINAL_CLOSE_MESSAGES[_I_REJECT_POISONED] =
        "[This container needs 'vaibify reconcile' before it can be "
        + "used]";
    DICT_TERMINAL_CLOSE_MESSAGES[_I_REJECT_BAD_ORIGIN] =
        "[Refused: this page was not served from this machine]";
    DICT_TERMINAL_CLOSE_MESSAGES[_I_REJECT_BAD_TOKEN] =
        "[This browser's credential is gone -- restarting the browser "
        + "clears it. Reload the dashboard from the address vaibify "
        + "printed]";
    DICT_TERMINAL_CLOSE_MESSAGES[_I_REJECT_FOREIGN_LEASE] =
        "[Another browser session still holds this container. Reload "
        + "the dashboard and claim it]";
    DICT_TERMINAL_CLOSE_MESSAGES[_I_REJECT_DUPLICATE_SESSION] =
        "[Another live session is already driving this container. "
        + "Close the other tab, then reload]";

    function fsDescribeTerminalClose(event) {
        var iCode = event ? event.code : 0;
        if (DICT_TERMINAL_CLOSE_MESSAGES[iCode]) {
            return DICT_TERMINAL_CLOSE_MESSAGES[iCode];
        }
        /* A 4xxx nobody named is still a DELIBERATE refusal, and
           calling it a closed connection misreports a healthy server
           as a dead one. Name the code so it can be looked up. */
        if (iCode >= 4000 && iCode < 5000) {
            return "[The server refused this terminal (code " + iCode
                + ")]";
        }
        return "[Connection closed]";
    }

    function fdictCaptureTerminalMetrics(term) {
        return {
            iCols: term ? term.cols : -1,
            iRows: term ? term.rows : -1,
            iYdisp: (term && term.buffer && term.buffer.active)
                ? term.buffer.active.viewportY : -1,
            iBase: (term && term.buffer && term.buffer.active)
                ? term.buffer.active.baseY : -1,
        };
    }

    function fnLogResizeChange(dictBefore, dictAfter, dictProposed) {
        var bDimsChanged = (dictBefore.iCols !== dictAfter.iCols ||
            dictBefore.iRows !== dictAfter.iRows);
        var bViewportJumped = (dictBefore.iYdisp !== dictAfter.iYdisp);
        if (bDimsChanged || bViewportJumped) {
            console.log("[TERM-RESIZE]",
                "cols:", dictBefore.iCols, "->", dictAfter.iCols,
                "rows:", dictBefore.iRows, "->", dictAfter.iRows,
                "ydisp:", dictBefore.iYdisp, "->", dictAfter.iYdisp,
                "baseY:", dictBefore.iBase, "->", dictAfter.iBase,
                "proposed:", dictProposed);
        }
    }

    function fdictProposeDimensions(fitAddon) {
        try {
            return fitAddon.proposeDimensions();
        } catch (_) {
            return null;
        }
    }

    function fbDimensionsRefitNeeded(terminal, dictProposed) {
        if (!dictProposed) return false;
        var bSized = dictProposed.cols > 0 && dictProposed.rows > 0 &&
            isFinite(dictProposed.cols) && isFinite(dictProposed.rows);
        if (!bSized) return false;
        return dictProposed.cols !== terminal.cols ||
            dictProposed.rows !== terminal.rows;
    }

    function fnRefitTabPreservingSelection(dictTab, fitAddon) {
        if (dictTab.terminal && dictTab.terminal.hasSelection()) {
            dictTab.bFitDeferred = true;
            return;
        }
        dictTab.bFitDeferred = false;
        var dictProposed = fdictProposeDimensions(fitAddon);
        if (!fbDimensionsRefitNeeded(dictTab.terminal, dictProposed)) {
            return;
        }
        fnRequestResizeBeforeReflowing(dictTab, dictProposed);
    }

    /* Why the browser does not simply fit.

       xterm REFLOWS its buffer the instant it is resized, re-wrapping
       text that is already on screen. The program in the pane learns
       its new width much later: the request travels over the socket,
       the hub applies the ioctl, and only then does SIGWINCH reach
       the program. In between, a program that repaints in place --
       cursor up N rows, clear, reprint, which is what a full-screen
       agent does dozens of times a second -- composes its frame for
       the OLD width and paints it into a buffer already re-wrapped to
       the NEW one. Its cursor-up lands short, the erase misses, and
       the old frame survives above the new one. Measured on a real
       pane against a SIGWINCH-aware repainter: three residual frames
       without this ordering, one with it.

       So the reflow WAITS for the hub to say the ioctl has happened.
       Because that acknowledgement travels the same socket as the
       output, everything composed at the old width arrives before it
       and is painted into the old-width buffer, and everything after
       it is painted into the new one. The ordering, not the delay, is
       what fixes this -- see _fnApplyPendingResizeAndAcknowledge in
       pipelineServer.py, which is why the ioctl happens in the READ
       loop rather than where the request lands. */
    var _I_RESIZE_ACKNOWLEDGEMENT_TIMEOUT_MILLISECONDS = 750;

    function fnRequestResizeBeforeReflowing(dictTab, dictProposed) {
        var ws = dictTab.websocket;
        if (!ws || ws.readyState !== WebSocket.OPEN) {
            /* No shell to coordinate with: nothing can be composing
               text at the old width, so reflow now. */
            fnApplyProposedDimensions(dictTab, dictProposed);
            return;
        }
        dictTab.iResizeSequence = (dictTab.iResizeSequence || 0) + 1;
        dictTab.dictPendingResize = dictProposed;
        ws.send(JSON.stringify({
            sType: "resize",
            iRows: dictProposed.rows,
            iColumns: dictProposed.cols,
            iSequence: dictTab.iResizeSequence,
        }));
        fnArmResizeAcknowledgementTimeout(dictTab);
    }

    /* A hub that never acknowledges must not leave the pane the wrong
       size for its container for ever. The fallback reflows anyway,
       accepting the race this ordering exists to avoid rather than
       leaving the researcher with a pane that no longer fits. */
    function fnArmResizeAcknowledgementTimeout(dictTab) {
        fnDisarmResizeAcknowledgementTimeout(dictTab);
        dictTab.iResizeAckTimer = window.setTimeout(function () {
            dictTab.iResizeAckTimer = null;
            console.warn(
                "[terminal] no resize acknowledgement; reflowing "
                + "without it");
            fnApplyProposedDimensions(
                dictTab, dictTab.dictPendingResize);
        }, _I_RESIZE_ACKNOWLEDGEMENT_TIMEOUT_MILLISECONDS);
    }

    function fnDisarmResizeAcknowledgementTimeout(dictTab) {
        if (dictTab.iResizeAckTimer) {
            window.clearTimeout(dictTab.iResizeAckTimer);
            dictTab.iResizeAckTimer = null;
        }
    }

    function fnAcknowledgeResize(dictTab, dictData) {
        if ((dictData.iSequence || 0) !== (dictTab.iResizeSequence || 0)) {
            /* A newer resize is already in flight; reflowing to the
               older size would undo it and start the race again. Its
               fallback is left armed, because this acknowledgement
               says nothing about whether that one will arrive. */
            return;
        }
        fnReflowOncePendingOutputIsParsed(dictTab, {
            cols: dictData.iColumns,
            rows: dictData.iRows,
        });
    }

    /* The acknowledgement orders the SOCKET, not the parser.

       xterm's write() is asynchronous: it queues bytes and parses them
       in chunks across frames. So output that arrived BEFORE the
       marker can still be sitting unparsed when the marker is
       handled, and reflowing then re-wraps the buffer first and
       parses the old-width bytes into it afterwards -- the very
       stranding the hub's ordering exists to prevent, reintroduced
       inside the browser. The wire order is right and the outcome is
       still wrong, which is why this looked like a hub bug.

       Measured on Firefox against the SIGWINCH-aware repainter: three
       stale frames on roughly a tenth of resizes, with the
       acknowledgement arriving cleanly and the fallback never firing.
       Chromium parses fast enough to hide it. write()'s callback
       fires once everything queued ahead of it has been parsed, so an
       empty write is the barrier.

       The acknowledgement timeout is disarmed INSIDE the callback,
       never before it: if the barrier never fires, the fallback is
       what still reflows the pane, and disarming early would trade a
       stale frame for a pane stuck at the wrong size. */
    function fnReflowOncePendingOutputIsParsed(dictTab, dictProposed) {
        if (!dictTab.terminal) return;
        var genericTerminal = dictTab.terminal;
        var iSequence = dictTab.iResizeSequence || 0;
        genericTerminal.write("", function () {
            if (dictTab.terminal !== genericTerminal ||
                    (dictTab.iResizeSequence || 0) !== iSequence ||
                    !dictTab.dictPendingResize) return;
            fnDisarmResizeAcknowledgementTimeout(dictTab);
            fnApplyProposedDimensions(dictTab, dictProposed);
        });
    }

    /* Is the pane still following the newest output?

       Asked of the SCROLLING ELEMENT, not of the buffer's ydisp. The
       buffer's view position lags behind its base while output is
       arriving -- measured mid-stream: ydisp 6 against baseY 14 on a
       pane sitting flush at the bottom of its scrollbar -- so reading
       the buffer answers "the researcher has scrolled up" about a
       pane nobody has touched. The element's own geometry is what the
       researcher can see, and it is the thing xterm restores.

       The row height is the tolerance: within one row of the bottom
       is at the bottom, which absorbs sub-pixel rounding without ever
       admitting a genuine scroll-back. */
    function fbPaneIsFollowingOutput(terminal) {
        if (!terminal || !terminal.element) return true;
        var elViewport = terminal.element.querySelector(".xterm-viewport");
        if (!elViewport) return true;
        var fRemaining = elViewport.scrollHeight - elViewport.scrollTop
            - elViewport.clientHeight;
        var fRowHeight = terminal.rows > 0
            ? elViewport.clientHeight / terminal.rows
            : _I_FALLBACK_CELL_HEIGHT_PIXELS;
        return fRemaining <= Math.max(fRowHeight, 1);
    }

    /* Put the pane back on the newest line after a reflow.

       Once, and again on the next frame. The immediate call is not
       enough on its own: resize() re-wraps the buffer but the
       viewport's own dimensions are recomputed asynchronously, so a
       scroll issued in the same tick is measured against the geometry
       the pane had BEFORE the reflow and lands short. Landing short
       is not a cosmetic miss -- xterm resumes auto-scrolling only for
       a pane that is exactly at the bottom, so being one row off
       stops the pane following its output for the rest of the
       session. */
    /* Remember whether the researcher is following the output, kept
       up to date as they scroll rather than measured when a resize
       arrives.

       Measuring at resize time cannot work: by the time anything of
       ours runs, the browser has already re-laid-out the pane, so the
       element reports its NEW height against a buffer that has not
       reflowed yet. Measured on a real pane, that combination read
       "128 pixels from the bottom" -- a scroll-back that had not
       happened -- for a pane the researcher had never touched.

       Output-driven scrolling keeps the answer true, because xterm
       moves a following pane to the bottom as it writes; only a
       researcher scrolling back makes it false. */
    function fnDisarmFollowingOutputRestore(dictTab) {
        if (dictTab.iFollowingRestoreFrame != null) {
            window.cancelAnimationFrame(dictTab.iFollowingRestoreFrame);
        }
        dictTab.iFollowingRestoreFrame = null;
    }

    function fnTrackFollowingOutput(dictPane, dictTab, terminal) {
        var elViewport = terminal.element
            && terminal.element.querySelector(".xterm-viewport");
        if (!elViewport) return;
        var iPreviousClientHeight = elViewport.clientHeight;
        dictTab.bFollowingOutput = true;
        function fnRememberScrollbackGesture() {
            fnDisarmFollowingOutputRestore(dictTab);
            dictTab.bFollowingOutput = false;
        }
        elViewport.addEventListener("scroll", function () {
            var iClientHeight = elViewport.clientHeight;
            if (iClientHeight !== iPreviousClientHeight) {
                iPreviousClientHeight = iClientHeight;
                return;
            }
            if (dictTab.iFollowingRestoreFrame != null) return;
            dictTab.bFollowingOutput = fbPaneIsFollowingOutput(terminal);
        });
        terminal.element.addEventListener("wheel", function (genericEvent) {
            if (ffMeasureWheelDelta(genericEvent) < 0 &&
                    (!fbProgramHoldsTheMouse(terminal) || genericEvent.shiftKey ||
                     dictPane.bSelectTextMode)) fnRememberScrollbackGesture();
        }, true);
        elViewport.addEventListener("mousedown", function (genericEvent) {
            if (genericEvent.button === 0 && genericEvent.target === elViewport) {
                fnRememberScrollbackGesture();
            }
        }, true);
        terminal.element.addEventListener("keydown", function (genericEvent) {
            if (genericEvent.shiftKey &&
                    (genericEvent.key === "PageUp" || genericEvent.key === "Home")) {
                fnRememberScrollbackGesture();
            }
        }, true);
    }

    function fnApplyProposedDimensions(dictTab, dictProposed) {
        if (!dictProposed || !dictTab.terminal) return;
        fnDisarmFollowingOutputRestore(dictTab);
        dictTab.dictPendingResize = null;
        if (dictTab.terminal.hasSelection()) {
            dictTab.bFitDeferred = true;
            return;
        }
        var dictBefore = fdictCaptureTerminalMetrics(dictTab.terminal);
        var bWasFollowingOutput = dictTab.bFollowingOutput !== false;
        dictTab.terminal.resize(dictProposed.cols, dictProposed.rows);
        /* A reflow re-wraps every line, so the row the viewport was
           parked on is no longer the row it should be parked on --
           measured on a real pane, a resize while output streamed left
           it 16 pixels down a buffer 1475 tall, showing the fourth
           line of forty. xterm only auto-scrolls a pane that is
           already at the bottom, so it never recovered: new output
           kept arriving below a viewport that had stopped following
           it, and from the chair the terminal simply stopped.

           Restored only when it WAS following. A researcher who had
           scrolled up to read something is reading it, and yanking
           them to the newest line because the window changed size
           would be its own defect. */
        if (bWasFollowingOutput) {
            /* Landing one row short is not a cosmetic miss:
               xterm resumes auto-scrolling only for a pane exactly at
               the bottom, so a near miss stops it following its
               output for the rest of the session. */
            dictTab.terminal.scrollToBottom();
            var genericTerminal = dictTab.terminal;
            var iSequence = dictTab.iResizeSequence || 0;
            var iRestoreFrame = window.requestAnimationFrame(function () {
                if (dictTab.iFollowingRestoreFrame !== iRestoreFrame) return;
                dictTab.iFollowingRestoreFrame = null;
                if (dictTab.terminal !== genericTerminal ||
                        (dictTab.iResizeSequence || 0) !== iSequence ||
                        dictTab.dictPendingResize ||
                        genericTerminal.cols !== dictProposed.cols ||
                        genericTerminal.rows !== dictProposed.rows ||
                        dictTab.bFollowingOutput === false ||
                        genericTerminal.hasSelection()) return;
                genericTerminal.scrollToBottom();
            });
            dictTab.iFollowingRestoreFrame = iRestoreFrame;
        }
        var dictAfter = fdictCaptureTerminalMetrics(dictTab.terminal);
        fnLogResizeChange(dictBefore, dictAfter, dictProposed);
    }

    function fnScheduleRefit(dictTab, fitAddon) {
        if (dictTab.iRefitTimer) {
            window.clearTimeout(dictTab.iRefitTimer);
        }
        dictTab.iRefitTimer = window.setTimeout(function () {
            dictTab.iRefitTimer = null;
            fnRefitTabPreservingSelection(dictTab, fitAddon);
        }, 60);
    }

    function fnBindTerminalResize(dictPane, dictTab, elContainer, fitAddon) {
        var resizeObserver = new ResizeObserver(function () {
            if (dictPane.listTabs[dictPane.iActiveTabIndex] !== dictTab) {
                return;
            }
            fnScheduleRefit(dictTab, fitAddon);
        });
        resizeObserver.observe(elContainer);
        dictTab.resizeObserver = resizeObserver;
    }

    function fnCloseTabInPane(iPaneId, iTabIndex) {
        var dictPane = listPanes[iPaneId];
        if (!dictPane) return;
        if (iTabIndex < 0 || iTabIndex >= dictPane.listTabs.length) return;

        VaibifyApp.fnShowConfirmModal(
            "Close Terminal",
            "Are you sure you want to close this terminal tab?",
            function () {
                fnForceCloseTabInPane(iPaneId, iTabIndex);
            }
        );
    }

    function fnDisposeTab(dictTab) {
        fnDisarmLazyShellDial(dictTab);
        _fnCancelShellRedial(dictTab);
        if (dictTab.websocket) dictTab.websocket.close();
        dictTab.websocket = null;
        if (dictTab.disposableOnData) dictTab.disposableOnData.dispose();
        dictTab.disposableOnData = null;
        if (dictTab.disposableOnResize) dictTab.disposableOnResize.dispose();
        dictTab.disposableOnResize = null;
        fnDisarmResizeAcknowledgementTimeout(dictTab);
        fnDisarmFollowingOutputRestore(dictTab);
        dictTab.dictPendingResize = null;
        if (dictTab.disposableOnSelectionChange) {
            dictTab.disposableOnSelectionChange.dispose();
        }
        dictTab.disposableOnSelectionChange = null;
        if (dictTab.disposableClipboardHandler) {
            dictTab.disposableClipboardHandler.dispose();
        }
        dictTab.disposableClipboardHandler = null;
        dictTab.dictClipboardRequest = null;
        dictTab.dictHeldClipboardRequest = null;
        if (dictTab.iRefitTimer) {
            window.clearTimeout(dictTab.iRefitTimer);
            dictTab.iRefitTimer = null;
        }
        if (dictTab.iCopyOnSelectTimer) {
            window.clearTimeout(dictTab.iCopyOnSelectTimer);
            dictTab.iCopyOnSelectTimer = null;
        }
        dictTab.bFitDeferred = false;
        if (dictTab.elKillButton && dictTab.elKillButton.parentNode) {
            dictTab.elKillButton.parentNode.removeChild(
                dictTab.elKillButton
            );
        }
        dictTab.elKillButton = null;
        if (dictTab.terminal) {
            dictTab.terminal.clear();
            _fnDisposeTerminalAfterItsOpeningSync(dictTab.terminal);
        }
        dictTab.terminal = null;
        dictTab.fitAddon = null;
        if (dictTab.resizeObserver) dictTab.resizeObserver.disconnect();
        dictTab.resizeObserver = null;
    }

    function _fnDisposeTerminalAfterItsOpeningSync(terminal) {
        /* xterm 5.5's viewport syncs its scroll area on a bare
           setTimeout that open() queues, and that sync reads the
           renderer dispose() drops: a terminal closed in the task that
           opened it threw an uncaught TypeError when the timer fired
           (a reload restoring a saved layout closes the pane it has
           just opened). A timeout queued now runs after open()'s, so
           the terminal leaves the page at once and is disposed then. */
        if (terminal.element) terminal.element.remove();
        window.setTimeout(function () { terminal.dispose(); }, 0);
    }

    function fnReconcileActiveTab(iPaneId, iClosedIndex) {
        var dictPane = listPanes[iPaneId];
        if (dictPane.listTabs.length === 0) {
            if (listPanes.length > 1) {
                fnRemovePane(iPaneId);
                return;
            }
            dictPane.iActiveTabIndex = -1;
            var elContainer = dictPane.elPane.querySelector(
                ".terminal-pane-container"
            );
            elContainer.innerHTML = "";
        } else if (iClosedIndex < dictPane.iActiveTabIndex) {
            /* Every tab after the closed one moved down a place, the
               one on screen among them. Left alone, the index named
               its right-hand neighbour: the tab bar highlighted a tab
               that was not showing, and Copy all and a clipboard
               request answered for the wrong program. */
            dictPane.iActiveTabIndex -= 1;
        } else if (dictPane.iActiveTabIndex >= dictPane.listTabs.length) {
            dictPane.iActiveTabIndex = dictPane.listTabs.length - 1;
            fnActivateTabInPane(iPaneId, dictPane.iActiveTabIndex);
        } else if (dictPane.iActiveTabIndex === iClosedIndex) {
            var iNewIndex = Math.min(
                iClosedIndex, dictPane.listTabs.length - 1);
            dictPane.iActiveTabIndex = -1;
            fnActivateTabInPane(iPaneId, iNewIndex);
        }
    }

    function fnForceCloseTabInPane(iPaneId, iTabIndex) {
        var dictPane = listPanes[iPaneId];
        if (!dictPane) return;
        if (iTabIndex < 0 || iTabIndex >= dictPane.listTabs.length) return;
        fnDisposeTab(dictPane.listTabs[iTabIndex]);
        dictPane.listTabs.splice(iTabIndex, 1);
        fnReconcileActiveTab(iPaneId, iTabIndex);
        fnRenderPaneTabs(iPaneId);
    }

    /* --- Resize Handle Between Panes --- */

    function fnBindTerminalResizeHandle(elHandle, iPaneId) {
        elHandle.addEventListener("mousedown", function (event) {
            event.preventDefault();
            var iStartX = event.clientX;
            var elPrev = listPanes[iPaneId - 1].elPane;
            var iStartWidth = elPrev.offsetWidth;

            function fnMouseMove(e) {
                var iDelta = e.clientX - iStartX;
                var iNewWidth = Math.max(200, iStartWidth + iDelta);
                elPrev.style.flex = "0 0 " + iNewWidth + "px";
            }
            function fnMouseUp() {
                document.removeEventListener("mousemove", fnMouseMove);
                document.removeEventListener("mouseup", fnMouseUp);
                fnFitAllTerminals();
            }
            document.addEventListener("mousemove", fnMouseMove);
            document.addEventListener("mouseup", fnMouseUp);
        });
    }

    /* --- Public API Helpers --- */

    function _fnSetClosingForRelease(bClosing) {
        listPanes.forEach(function (dictPane) {
            dictPane.listTabs.forEach(function (dictTab) {
                if (dictTab.websocket) {
                    dictTab.websocket.bClosingForRelease = bClosing;
                }
            });
        });
    }

    function fnMarkClosingForRelease() {
        _fnSetClosingForRelease(true);
    }

    function fnUnmarkClosingForRelease() {
        _fnSetClosingForRelease(false);
    }

    function fnCloseAll() {
        while (listPanes.length > 0) {
            var dictPane = listPanes[0];
            while (dictPane.listTabs.length > 0) {
                fnDisposeTab(dictPane.listTabs[0]);
                dictPane.listTabs.splice(0, 1);
            }
            dictPane.elPane.remove();
            listPanes.splice(0, 1);
        }
        /* Clear strip and reset */
        var elStrip = document.getElementById("terminalStrip");
        elStrip.innerHTML = "";
        fnUpdateAddPaneButton();
    }

    function fnFitAllTerminals() {
        listPanes.forEach(function (dictPane) {
            if (dictPane.iActiveTabIndex >= 0 &&
                dictPane.iActiveTabIndex < dictPane.listTabs.length) {
                var dictTab = dictPane.listTabs[dictPane.iActiveTabIndex];
                if (dictTab.fitAddon) {
                    fnRefitTabPreservingSelection(
                        dictTab, dictTab.fitAddon);
                }
            }
        });
    }

    /* --- The saved layout ---

       Geometry and identity only: how many panes, how wide, which tabs
       each holds and which is in front, and each tab's terminal id so
       the hub can say which agent chat it held. Shells are never kept
       alive across a leave -- the quiescence claim depends on that --
       so a restored tab gets a new shell, and a resumed chat is a
       command typed into it once it opens. */

    var _REGEX_PANE_FLEX = /^0 0 \d{1,5}px$/;
    var _REGEX_TAB_LABEL = /^[A-Za-z0-9 ._-]{1,40}$/;

    function fdictCaptureLayout() {
        return {
            listPanes: listPanes.map(function (dictPane) {
                return {
                    sFlex: dictPane.elPane.style.flex || "",
                    iActiveTabIndex: dictPane.iActiveTabIndex,
                    listTabs: dictPane.listTabs.map(function (dictTab) {
                        return {sTerminalId: dictTab.sTerminalId,
                                sLabel: dictTab.sLabel,
                                bShellStarted: Boolean(dictTab.websocket)};
                    }),
                };
            }),
        };
    }

    function _fnTypePendingCommand(dictTab, ws) {
        var sCommand = dictTab.sPendingCommand;
        if (!sCommand) return;
        dictTab.sPendingCommand = "";
        /* Typed after the shell has drawn its first prompt; the rcfile
           must have defined the agent wrappers before the command runs. */
        setTimeout(function () {
            if (ws.readyState === WebSocket.OPEN) {
                ws.send(new TextEncoder().encode(sCommand + "\r"));
            }
        }, 700);
    }

    function _fnRestoreOnePane(dictSavedPane, fsCommandForTab, iPaneIndex) {
        fnCreatePane();
        var dictPane = listPanes[listPanes.length - 1];
        var listSavedTabs = Array.isArray(dictSavedPane.listTabs) &&
            dictSavedPane.listTabs.length ? dictSavedPane.listTabs : [{}];
        for (var iTab = 1; iTab < listSavedTabs.length; iTab++) {
            fnCreateTab(dictPane.iId);
        }
        listSavedTabs.forEach(function (dictSavedTab, iTabIndex) {
            var dictTab = dictPane.listTabs[iTabIndex];
            if (_REGEX_TAB_LABEL.test(dictSavedTab.sLabel || "")) {
                dictTab.sLabel = dictSavedTab.sLabel;
            }
            dictTab.sPendingCommand =
                fsCommandForTab(iPaneIndex, iTabIndex) || "";
        });
        if (_REGEX_PANE_FLEX.test(dictSavedPane.sFlex || "")) {
            dictPane.elPane.style.flex = dictSavedPane.sFlex;
        }
        var iActive = parseInt(dictSavedPane.iActiveTabIndex, 10);
        if (!(iActive >= 0 && iActive < dictPane.listTabs.length)) iActive = 0;
        fnActivateTabInPane(dictPane.iId, iActive);
    }

    function fnRestoreLayout(dictLayout, fsCommandForTab) {
        /* Replaces whatever panes are open. A tab with a command to
           type starts its shell now when it is in front of its pane;
           a tab behind starts on first focus, as every tab does. */
        fnCloseAll();
        var listSavedPanes = ((dictLayout || {}).listPanes || [])
            .slice(0, I_MAX_PANES);
        var fsCommand = fsCommandForTab || function () { return ""; };
        listSavedPanes.forEach(function (dictSavedPane, iPaneIndex) {
            _fnRestoreOnePane(dictSavedPane || {}, fsCommand, iPaneIndex);
        });
        fnUpdateAddPaneButton();
    }

    function fbHasOpenPanes() {
        return listPanes.length > 0;
    }

    function flistTabsAt() {
        /* [{iPane, iTab, sTerminalId}] for every open tab, in order. */
        var listTabs = [];
        listPanes.forEach(function (dictPane, iPane) {
            dictPane.listTabs.forEach(function (dictTab, iTab) {
                listTabs.push({iPane: iPane, iTab: iTab,
                               sTerminalId: dictTab.sTerminalId});
            });
        });
        return listTabs;
    }

    /* --- Init --- */

    document.addEventListener("DOMContentLoaded", function () {
        iCurrentScrollback = fiReadStoredScrollback();
        /* Remove placeholder pane from HTML */
        var elStrip = document.getElementById("terminalStrip");
        elStrip.innerHTML = "";

        document.getElementById("btnAddTerminalPane").addEventListener(
            "click", fnCreatePane
        );
    });

    function _fbSendWhenReady(dictPane, sCommand) {
        /* A freshly created tab's socket is still CONNECTING, so the
           send waits for open. It reports true because the command IS
           going to be delivered -- the caller's question is "will this
           reach a shell", not "has it arrived yet". */
        var dictTab = dictPane.listTabs[dictPane.iActiveTabIndex];
        if (!dictTab || !dictTab.websocket) return false;
        var ws = dictTab.websocket;
        if (ws.readyState === WebSocket.OPEN) {
            ws.send(new TextEncoder().encode(sCommand + "\r"));
            return true;
        }
        if (ws.readyState !== WebSocket.CONNECTING) return false;
        ws.addEventListener("open", function () {
            setTimeout(function () {
                ws.send(new TextEncoder().encode(sCommand + "\r"));
            }, 500);
        }, { once: true });
        return true;
    }

    function fnKillTabDirect(dictTab) {
        if (!dictTab || !dictTab.websocket) return;
        var ws = dictTab.websocket;
        if (ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({ sType: "kill" }));
            if (dictTab.terminal) {
                dictTab.terminal.write(
                    "\r\n\x1b[31m[Process killed]\x1b[0m\r\n"
                );
            }
        }
    }

    function fnApplyTerminalTheme(term, sColor, iPaneIndex, iTabIndex) {
        var iYdispBefore = (term.buffer && term.buffer.active)
            ? term.buffer.active.viewportY : -1;
        term.options.theme =
            Object.assign({}, DICT_TERMINAL_THEME, { cursor: sColor });
        var iYdispAfter = (term.buffer && term.buffer.active)
            ? term.buffer.active.viewportY : -1;
        if (iYdispBefore !== iYdispAfter) {
            console.log("[TERM-THEME]",
                "pane:", iPaneIndex, "tab:", iTabIndex,
                "ydisp:", iYdispBefore, "->", iYdispAfter);
        }
    }

    function fnUpdateCursorColor(sColor) {
        if (sColor === sCurrentCursorColor) return;
        sCurrentCursorColor = sColor;
        for (var i = 0; i < listPanes.length; i++) {
            var listTabs = listPanes[i].listTabs;
            for (var j = 0; j < listTabs.length; j++) {
                if (listTabs[j].terminal) {
                    fnApplyTerminalTheme(
                        listTabs[j].terminal, sColor, i, j);
                }
            }
        }
    }

    function fiReadStoredScrollback() {
        try {
            var sStored = localStorage.getItem(S_SCROLLBACK_STORAGE_KEY);
            if (sStored === "unlimited") return I_UNLIMITED_SCROLLBACK;
            var iValue = parseInt(sStored, 10);
            if (isFinite(iValue) && iValue >= I_MINIMUM_SCROLLBACK) {
                return Math.min(iValue, I_UNLIMITED_SCROLLBACK);
            }
        } catch (_) { /* localStorage may be unavailable */ }
        return I_DEFAULT_SCROLLBACK;
    }

    function fnApplyScrollbackToOpenTerminals() {
        listPanes.forEach(function (dictPane) {
            dictPane.listTabs.forEach(function (dictTab) {
                if (dictTab.terminal) {
                    dictTab.terminal.options.scrollback = iCurrentScrollback;
                }
            });
        });
    }

    function fnPersistScrollback(bUnlimited) {
        try {
            localStorage.setItem(
                S_SCROLLBACK_STORAGE_KEY,
                bUnlimited ? "unlimited" : String(iCurrentScrollback));
        } catch (_) { /* localStorage may be unavailable */ }
    }

    function fnSetScrollback(iLines, bUnlimited) {
        if (bUnlimited) {
            iCurrentScrollback = I_UNLIMITED_SCROLLBACK;
        } else if (isFinite(iLines)) {
            iCurrentScrollback = Math.max(
                I_MINIMUM_SCROLLBACK,
                Math.min(iLines, I_UNLIMITED_SCROLLBACK));
        } else {
            iCurrentScrollback = I_DEFAULT_SCROLLBACK;
        }
        fnPersistScrollback(bUnlimited);
        fnApplyScrollbackToOpenTerminals();
    }

    function fiGetScrollback() {
        return iCurrentScrollback;
    }

    function fbScrollbackIsUnlimited() {
        return iCurrentScrollback >= I_UNLIMITED_SCROLLBACK;
    }

    return {
        fnUpdateCursorColor: fnUpdateCursorColor,
        fnSetScrollback: fnSetScrollback,
        fiGetScrollback: fiGetScrollback,
        fbScrollbackIsUnlimited: fbScrollbackIsUnlimited,
        fnCreateTab: function () {
            if (listPanes.length === 0) {
                fnCreatePane();
            } else {
                fnCreateTab(0);
            }
        },
        fnEnsureTab: function () {
            if (listPanes.length === 0) {
                fnCreatePane();
            }
        },
        fnCreatePane: fnCreatePane,
        fnCloseAll: fnCloseAll,
        fdictCaptureLayout: fdictCaptureLayout,
        fnRestoreLayout: fnRestoreLayout,
        fbHasOpenPanes: fbHasOpenPanes,
        flistTabsAt: flistTabsAt,
        fnMarkClosingForRelease: fnMarkClosingForRelease,
        fnUnmarkClosingForRelease: fnUnmarkClosingForRelease,
        fnFitActiveTerminal: fnFitAllTerminals,
        /* Returns whether the command reached a shell. The Boolean is
           load-bearing and survives the terminal coming back: a caller
           that needs a shell must learn it cannot have one rather than
           firing and then polling forever for output that will never
           arrive. It answers false wherever no terminal exists — a
           host project today — which is exactly the case the void
           signature used to hide. */
        /* dictWait names the run and the wait of the interactive step
           this tab is opened for; other callers leave it out. */
        fbSendCommandInFreshTab: function (sCommand, dictWait) {
            if (!fbTerminalIsAvailableHere()) return false;
            if (listPanes.length === 0) {
                fnCreatePane();
            } else {
                fnCreateTab(0);
            }
            /* An explicit command is as deliberate as a keystroke:
               the fresh tab is armed lazy, so dial it before asking
               whether the command will reach a shell. */
            var dictPane = listPanes[0];
            var dictTab = dictPane.listTabs[dictPane.iActiveTabIndex];
            if (dictTab) {
                dictTab.dictWait = dictWait || null;
                fnDialTabShell(dictTab);
            }
            return _fbSendWhenReady(dictPane, sCommand);
        },
    };
})();
