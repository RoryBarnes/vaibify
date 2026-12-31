/* Vaibify — PROOF tab: the requirements ledger.

   Three expandable sections (Level 1 / 2 / 3), each listing every
   requirement vaibify enforces at that level with its live state for
   this workflow, a plain-English description, and how to meet it —
   deep-linking to where the action lives (the Main tab's blocks, the
   Repos panel) rather than duplicating buttons. The Level 3 section
   closes with the rebuild verification button, the current
   attestation, and the reproduction history. The ``?`` legend panel
   stays a pure symbol key; this tab owns the requirement text. */

var VaibifyProofTab = (function () {
    "use strict";

    var fnEscapeHtml = VaibifyUtilities.fnEscapeHtml;

    var _sContainerId = null;
    var _dictLastReadiness = null;
    /* Which project's answers this tab is collecting. Bumped whenever
       the tab is pointed somewhere new, so an answer that lands after
       a project switch is recognised as the other project's -- and so
       that request's in-flight mark does not block the new project's
       first refresh. */
    var _iProjectGeneration = 0;
    var _dictInFlightGenerationBySlot = {};
    var _dictLastL3Readiness = null;
    var _dictLastL3Attestation = null;
    var _bVerifyInFlight = false;
    // A verification runs for minutes to hours in a background task,
    // and until this existed the toast saying "started" was the last
    // thing a researcher ever saw: nothing polled, and the attestation
    // card only refreshed if the tab happened to re-render. A 2.5
    // second refusal and a two-hour rerun looked identical from the
    // chair (researcher-reported, 2026-08-31).
    //
    // This is not a standing cadence like the file-status and pipeline
    // polls. It is armed only while a verification is actually in
    // flight and disarms itself the moment one settles.
    var _iVerifyPollTimer = 0;
    var _I_VERIFY_POLL_MILLISECONDS = 5000;
    var _sLastSettledPhase = "";

    var _DICT_LEVEL_HEADERS = {
        0: {
            sTitle: "Not yet at Level 1",
            sSubtitle: "Approve every step and resolve any " +
                "outstanding test failures.",
        },
        1: {
            sTitle: "Level 1: Self-Consistent",
            sSubtitle: "Every step is user-approved, its tests pass " +
                "and every test category is answered.",
        },
        2: {
            sTitle: "Level 2: Published",
            sSubtitle: "Canonical files mirrored to GitHub and " +
                "Zenodo; AI declaration attested.",
        },
        3: {
            sTitle: "Level 3: Reproducible",
            sSubtitle: "Rebuild produces matching hashes.",
        },
    };

    /* --- Requirement catalog ---
       The single source of truth for what each PROOF level demands and
       how each requirement is met with vaibify. The tab renders one
       expandable section per level from these lists; sStateKey names
       the wire flag that carries the live verdict (Level 1 rows
       resolve client-side in _fbRequirementMet). */

    var _DICT_LEVEL_SECTION_TITLES = {
        1: "Level 1 — Self-Consistent",
        2: "Level 2 — Published",
        3: "Level 3 — Reproducible",
    };

    var _DICT_REQUIREMENT_CATALOG = {
        1: [
            {sStateKey: "gitRepo",
             sLabel: "Project repository",
             sWhat: "The project and every file it touches live " +
                 "inside a git repository, so each change is " +
                 "tracked from the start.",
             sHow: "Vaibify detects this automatically — see the " +
                 "Repository section of the Project block.",
             sFixTabPanel: "steps",
             sFixLabel: "Open the Main tab"},
            {sStateKey: "stepsSelfConsistent",
             sLabel: "Every step self-consistent",
             sWhat: "Each step's tests pass against its current " +
                 "outputs, each of its test categories has tests or " +
                 "a stated reason, nothing has changed since " +
                 "testing, and you have signed off on the results.",
             sHow: "Work through the Steps block: run each step, " +
                 "generate and run its tests, and approve. The " +
                 "warning column names whatever blocks a step.",
             sFixTabPanel: "steps",
             sFixLabel: "Open the Main tab"},
            {sStateKey: "bProjectContextFileExists",
             sLabel: "Project context file (optional)",
             bOptional: true,
             sWhat: "A project context file (.vaibify/AGENTS.md) " +
                 "records the standing instructions the in-container " +
                 "agent works under; versioned in the repository, it " +
                 "becomes part of the provenance record. Optional — " +
                 "it never blocks a level.",
             sHow: "See the Project instructions row of the AI " +
                 "section of the Project block.",
             sFixTabPanel: "steps",
             sFixLabel: "Open the Main tab",
             sFixRequirementGroup: "ai",
             sFixRequirementRow: "projectInstructions"},
        ],
        2: [
            {sStateKey: "bGithubFullySynced",
             sStateSource: "dictPublishedCopyStates",
             sStateService: "github",
             sLabel: "GitHub mirror",
             sWhat: "Every canonical file — scripts, outputs, tests " +
                 "— matches your GitHub repository at a " +
                 "recently verified commit, hashed as it exists on " +
                 "disk at verification time.",
             sHow: "Commit and push from the Repos panel, then " +
                 "re-verify; per-file state is under Published " +
                 "copies in the Project block.",
             sFixTabPanel: "repos",
             sFixLabel: "Open the Repos panel"},
            {sStateKey: "bGithubRepositoryPublic",
             sStateSource: "dictPublicAccessStates",
             sStateService: "github",
             sLabel: "GitHub repository is public",
             sWhat: "A reader with no GitHub login can retrieve the " +
                 "repository. Vaibify asks GitHub with no " +
                 "credentials, as a reader would: your own login " +
                 "reaches private repositories a reader cannot.",
             sHow: "On GitHub, make the repository public under " +
                 "Settings → General → Danger Zone → Change " +
                 "visibility, then use Verify now on the GitHub row " +
                 "under Published copies in the Project block.",
             sFixTabPanel: "repos",
             sFixLabel: "Open the Repos panel"},
            {sStateKey: "bZenodoFullySynced",
             sStateSource: "dictPublishedCopyStates",
             sStateService: "zenodo",
             sLabel: "Zenodo deposit",
             sWhat: "Published files match a Zenodo deposit with a " +
                 "DOI — the citable, permanent archive of your " +
                 "results.",
             sHow: "Publish (or re-verify) the deposit from the " +
                 "Repos panel.",
             sFixTabPanel: "repos",
             sFixLabel: "Open the Repos panel"},
            {sStateKey: "bZenodoArchivePublic",
             sStateSource: "dictPublicAccessStates",
             sStateService: "zenodo",
             sLabel: "Zenodo archive is public",
             sWhat: "Every declared Zenodo record serves its files " +
                 "to a reader with no login. A restricted or " +
                 "embargoed record keeps its DOI but withholds its " +
                 "files, so nothing in it can be compared with " +
                 "yours until it opens.",
             sHow: "On Zenodo, edit the record, set its files to " +
                 "public and publish the edit — its DOI does not " +
                 "change. Then use Verify now on the Zenodo row " +
                 "under Published copies in the Project block.",
             sFixTabPanel: "repos",
             sFixLabel: "Open the Repos panel"},
            {sStateKey: "bArxivFullySynced",
             sLabel: "arXiv manuscript",
             sWhat: "When an arXiv submission is recorded, the " +
                 "posted e-print's figures must match the frozen " +
                 "Overleaf figures. Recording a submission is " +
                 "optional — a project without one meets this " +
                 "automatically.",
             sHow: "After posting to arXiv, record the submission " +
                 "under Published copies in the Project block to " +
                 "verify it.",
             sFixTabPanel: "steps",
             sFixLabel: "Open the Main tab"},
            {sStateKey: "bAiModelsDeclared",
             sLabel: "AI model declared",
             sWhat: "Every AI model used on the project is declared " +
                 "with vendor, model ID, and dates of use — " +
                 "closed-weights models pass by declaration; " +
                 "open-weights models also declare their weights " +
                 "source and revision hash. Undeclared is the only " +
                 "failing state.",
             sHow: "Declare each model, one per entry, with Edit " +
                 "Declaration on the AI models row of the Project " +
                 "block.",
             sFixTabPanel: "steps",
             sFixLabel: "Open the Main tab",
             sFixRequirementGroup: "ai",
             sFixRequirementRow: "aiModels"},
            {sStateKey: "bPersonalLayerDeclared",
             sLabel: "Personal AI Configuration answered",
             sWhat: "The researcher's private host-side agent " +
                 "configuration (global instruction file, personal " +
                 "skills, memory, hooks) is accounted for with one " +
                 "of three answers: none exists, exists but " +
                 "withheld, or included in the repository. Any " +
                 "answer meets the criterion — disclosure is never " +
                 "required; unanswered is the only failing state.",
             sHow: "Answer in the Personal AI Configuration row " +
                 "of the AI section of the Project block.",
             sFixTabPanel: "steps",
             sFixLabel: "Open the Main tab",
             sFixRequirementGroup: "ai",
             sFixRequirementRow: "personalLayer"},
            {sStateKey: "bImageArchiveAnswered",
             sLabel: "Environment archive",
             sWhat: "Your results were produced inside a container " +
                 "image. Its digest is recorded, but a digest only " +
                 "names bytes a registry is storing for you — when " +
                 "the registry forgets them, nobody can rebuild the " +
                 "environment and the result stops being checkable. " +
                 "This asks whether you want the image deposited in " +
                 "a permanent archive. Answering is the requirement: " +
                 "declining meets it. But the image is a local " +
                 "resource a prune, a rebuild or a new laptop can " +
                 "remove, so the opportunity may not come back.",
             sHow: "Answer it in the Artifacts section of the " +
                 "Project block: deposit the image, point at a " +
                 "deposit that already holds it, or decline.",
             sFixTabPanel: "steps",
             sFixLabel: "Open the Main tab"},
            {sStateKey: "bSupervisionClean",
             sLabel: "Supervised mode (optional)",
             bOptional: true,
             sWhat: "When the opt-in watchdog is on, every " +
                 "repository change attributes to a recorded action " +
                 "channel; changes with no recorded cause are " +
                 "flagged permanently. Off meets this automatically " +
                 "— supervision never blocks a level.",
             sHow: "Turn it on from the Supervised mode row of the " +
                 "Project block's AI section (requires the Prompt " +
                 "Record on and its first capture approved).",
             sFixTabPanel: "steps",
             sFixLabel: "Open the Main tab",
             sFixRequirementGroup: "ai",
             sFixRequirementRow: "supervision"},
            {sStateKey: "bPromptRecordCurrent",
             sLabel: "Prompt Record (optional)",
             bOptional: true,
             sWhat: "When the opt-in Prompt Record is enabled, the " +
                 "agent's session transcripts are captured into the " +
                 "repository as redacted transcripts and the first " +
                 "capture is reviewed. A project without the record " +
                 "meets this automatically — recording is the " +
                 "researcher's decision and never blocks a level.",
             sHow: "Turn it on with Recording settings, then review " +
                 "it with Review & Approve, on the Prompt Record row " +
                 "of the Project block's AI section.",
             sFixTabPanel: "steps",
             sFixLabel: "Open the Main tab",
             sFixRequirementGroup: "ai",
             sFixRequirementRow: "promptRecord"},
        ],
        3: [
            {sStateKey: "bManifestComplete",
             sLabel: "Manifest complete",
             sWhat: "MANIFEST.sha256 pins the hash of every " +
                 "declared artifact, script, and test, so any " +
                 "drift is detectable.",
             sHow: "Regenerated automatically at each Level 1 pass, " +
                 "or on demand from the Artifacts section of the " +
                 "Project block.",
             sFixTabPanel: "steps",
             sFixLabel: "Open the Main tab"},
            {sStateKey: "bManifestMatchesTheFiles",
             sLabel: "Manifest matches the files",
             sWhat: "Every hash MANIFEST.sha256 pins is the file's " +
                 "current bytes. Coverage is a different question: a " +
                 "manifest can list every declared file and still " +
                 "describe none of them, and a rebuild grades your " +
                 "work against what it says.",
             sHow: "Regenerate the envelope from the Artifacts " +
                 "section of the Project block; the manifest is " +
                 "written last, after the files it pins. On a clone " +
                 "whose manifest someone else committed, restore the " +
                 "committed files instead -- Verify offers it in a " +
                 "container.",
             sFixTabPanel: "steps",
             sFixLabel: "Open the Main tab"},
            {sStateKey: "bDependencyLockHashed",
             sLabel: "Dependency lock",
             sWhat: "requirements.lock pins every Python dependency " +
                 "(when the project uses Python) by exact version " +
                 "with hashes, so the software stack is rebuildable.",
             sHow: "Regenerated with the envelope; check it from " +
                 "the Artifacts section of the Project block.",
             sFixTabPanel: "steps",
             sFixLabel: "Open the Main tab"},
            {sStateKey: "bEnvironmentDigestPinned",
             sLabel: "Environment snapshot",
             sWhat: "The exact container image digest and system " +
                 "toolchain are recorded, pinning the compute " +
                 "environment.",
             sHow: "Captured with the envelope; see the Artifacts " +
                 "section of the Project block.",
             sFixTabPanel: "steps",
             sFixLabel: "Open the Main tab"},
            {sStateKey: "bDockerfilePinned",
             sLabel: "Dockerfile pinned",
             sWhat: "The Dockerfile builds from an exact base-image " +
                 "digest, so the container can be rebuilt from the " +
                 "same starting image years later.",
             sHow: "Edit the Dockerfile to pin the base image " +
                 "(FROM <image>@sha256:…), or ask the in-container " +
                 "agent to pin it.",
             sFixTabPanel: "steps",
             sFixLabel: "Open the Main tab"},
            {sStateKey: "bReproduceScriptPinned",
             sLabel: "Reproduce script",
             sWhat: "One script at the repository root, reproduce.sh, " +
                 "reruns the whole project, and its hash is pinned " +
                 "in the manifest.",
             sHow: "Generate it from the Artifacts section of the " +
                 "Project block (regenerating also re-pins " +
                 "the manifest).",
             sFixTabPanel: "steps",
             sFixLabel: "Open the Main tab"},
            {sStateKey: "bDeterminismDeclared",
             sLabel: "Determinism declared",
             sWhat: "You have answered how much speed vaibify should " +
                 "trade for repeatable files, which chooses the " +
                 "execution settings every rerun replays.",
             sHow: "Answer the question in the Determinism section of " +
                 "the Project block.",
             sFixTabPanel: "steps",
             sFixLabel: "Open the Main tab"},
            {sStateKey: "bBinariesDeclaredOrWaived",
             sLabel: "Software declared",
             sWhat: "Standalone scientific binaries are declared " +
                 "with their versions and hashes captured (or " +
                 "explicitly waived), pinning the exact code that " +
                 "produced the results.",
             sHow: "Add packages and capture version + SHA in the " +
                 "Software section of the Project block.",
             sFixTabPanel: "steps",
             sFixLabel: "Open the Main tab"},
            {sStateKey: "bEnvelopeInGithubMirror",
             sLabel: "Envelope published",
             sWhat: "The reproduce script, manifest, dependency " +
                 "lock, environment snapshot and Dockerfile match " +
                 "the copies on GitHub. Level 2 publishes the data; " +
                 "this asks whether what a third party needs in " +
                 "order to RE-RUN it is published too — a drifted " +
                 "reproduce.sh means they would run something you " +
                 "never ran.",
             sHow: "Commit and push the envelope, then use Verify " +
                 "now on the GitHub mirror row in the Project block.",
             sFixTabPanel: "repos",
             sFixLabel: "Open the Repos panel"},
            {sStateKey: "bEnvelopeInZenodoArchive",
             sLabel: "Envelope archived",
             sWhat: "The same envelope files are in the Zenodo " +
                 "archive. GitHub is not an archive — repositories " +
                 "are renamed, made private, or deleted — so the " +
                 "re-run claim also needs the envelope under a DOI. " +
                 "Zenodo versions are immutable, so this row goes " +
                 "red after any envelope change and comes back at " +
                 "your next published version. That is expected: " +
                 "Level 3 describes a published release, not the " +
                 "working tree.",
             sHow: "Publish a new deposit version containing the " +
                 "envelope (or declare the Zenodo record that " +
                 "already holds it, e.g. a software deposit from " +
                 "Zenodo's GitHub integration), then use Verify now " +
                 "on the Zenodo row in the Project block.",
             sFixTabPanel: "repos",
             sFixLabel: "Open the Repos panel"},
            {sStateKey: "bImageArchived",
             sStateSource: "dictImageArchive",
             sLabel: "Environment archived",
             sWhat: "The container image these results were produced " +
                 "in is in a permanent archive under its own DOI, " +
                 "and the deposit on record covers the image and " +
                 "platform this project's envelope pins. This is " +
                 "what lets reproduce.sh keep working after the " +
                 "registry that served the image stops serving it.",
             sHow: "Deposit the image from the Artifacts section of " +
                 "the Project block, or point at the deposit that " +
                 "already holds it. Declining the question above " +
                 "does not block this — deposit later and it opens.",
             sFixTabPanel: "steps",
             sFixLabel: "Open the Main tab"},
            {sStateKey: "bReproduceScriptCurrent",
             sLabel: "Reproduce script is current",
             sWhat: "reproduce.sh on disk is byte-identical to what " +
                 "vaibify would generate for this workflow now. The " +
                 "row above asks whether a script exists and is " +
                 "pinned; this asks whether it still matches the " +
                 "generator that made it, which is a different " +
                 "question with a different fix. A script written " +
                 "before the environment archive existed pulls the " +
                 "pinned image and stops — and for a locally built " +
                 "image no registry serves that digest, so a reader " +
                 "fails on the first line while your own deposit " +
                 "holds the image they needed.",
             sHow: "Regenerate reproduce.sh from the Project block, " +
                 "then commit and publish it. Expect the " +
                 "published-copy rows to go red until you push: " +
                 "regenerating changes a file Level 2 compares.",
             sFixTabPanel: "steps",
             sFixLabel: "Open the Main tab"},
            {sStateKey: "bNoArchiveKnownSandbox",
             sLabel: "Archives are permanent",
             sWhat: "Neither the environment archive nor this " +
                 "project's own deposit is on Zenodo's SANDBOX. The " +
                 "sandbox mints test DOIs, promises no preservation, " +
                 "and Zenodo may clear it at any time — so a deposit " +
                 "there holds matching bytes in a place that has " +
                 "promised nothing, and cannot carry a Level 3 " +
                 "claim. A deposit whose instance vaibify cannot " +
                 "read passes: this blocks only on positive evidence " +
                 "of a test instance.",
             sHow: "Sandbox and production are separate systems and " +
                 "nothing transfers between them, so use Make " +
                 "Permanent on the affected row in the Project " +
                 "block. It deposits again on zenodo.org and records " +
                 "the new DOI; the sandbox record stays where it is.",
             sFixTabPanel: "steps",
             sFixLabel: "Open the Main tab"},
            {sStateKey: "bImagePublished",
             sLabel: "Image on a registry (optional)",
             bOptional: true,
             sWhat: "The pinned image is pullable from a container " +
                 "registry such as Docker Hub or GHCR, so the first " +
                 "line of reproduce.sh succeeds at once instead of " +
                 "falling through to the archived copy. Optional — a " +
                 "registry is a commercial service with no " +
                 "preservation commitment, so it never gates a " +
                 "level; the Environment archived row above is the " +
                 "long-term guarantee.",
             sHow: "Push the image to a registry, then re-capture " +
                 "the environment snapshot from the Artifacts " +
                 "section of the Project block.",
             sFixTabPanel: "steps",
             sFixLabel: "Open the Main tab"},
            {sStateKey: "bL3AttestationCurrent",
             sLabel: "Rebuild attestation",
             sWhat: "A full rebuild reran the project and " +
                 "reproduced your outputs with matching hashes, " +
                 "recorded against the current manifest.",
             sHow: "Run the verification below once every other " +
                 "check passes — the rebuild runs in the container " +
                 "and can take hours.",
             sFixTabPanel: "",
             sFixLabel: ""},
        ],
    };

    function fnSetContainerId(sContainerId) {
        _iProjectGeneration += 1;
        _sContainerId = sContainerId;
        _dictLastReadiness = null;
        _dictLastL3Readiness = null;
        _dictLastL3Attestation = null;
        _sLastSettledPhase = "";
        _fnDisarmVerifyPoll();
        _setExpandedLevels.clear();
        _bExpandSeeded = false;
    }

    function _felGetTabContent() {
        return document.getElementById("proofTabContent");
    }

    function _fdictInFlightVerification() {
        return (_dictLastL3Attestation &&
            _dictLastL3Attestation.dictInFlight) || null;
    }

    function _fbVerificationIsLive() {
        var dictInFlight = _fdictInFlightVerification();
        if (!dictInFlight) return false;
        return dictInFlight.sPhase === "starting" ||
            dictInFlight.sPhase === "running";
    }

    function _fnSyncVerifyPolling() {
        // Armed and disarmed purely from what the server reports, so a
        // reload during a long rerun re-arms it and a hub restart that
        // lost the task does not leave the tab polling forever.
        if (_fbVerificationIsLive()) {
            _fnArmVerifyPoll();
            return;
        }
        _fnDisarmVerifyPoll();
        _fnAnnounceSettledPhase();
    }

    function _fnArmVerifyPoll() {
        if (_iVerifyPollTimer) return;
        _iVerifyPollTimer = window.setInterval(function () {
            _fnRefreshL3Attestation().then(function () {
                _fnPaintFromCache();
                _fnSyncVerifyPolling();
            });
        }, _I_VERIFY_POLL_MILLISECONDS);
    }

    function _fnDisarmVerifyPoll() {
        if (!_iVerifyPollTimer) return;
        window.clearInterval(_iVerifyPollTimer);
        _iVerifyPollTimer = 0;
    }

    function _fnAnnounceSettledPhase() {
        // Only for a verification this tab watched settle. Announcing
        // whatever phase happens to be cached would toast a verdict
        // every time the researcher opened the tab.
        var dictInFlight = _fdictInFlightVerification();
        var sPhase = (dictInFlight && dictInFlight.sPhase) || "";
        if (!sPhase || sPhase === _sLastSettledPhase) return;
        _sLastSettledPhase = sPhase;
        if (sPhase === "passed") {
            VaibifyApp.fnShowToast(
                "Level 3 verification passed — the workflow re-ran and " +
                "its outputs are byte-identical." +
                _fsSettledRecordSuffix(dictInFlight), "success");
        } else if (sPhase === "failed") {
            VaibifyApp.fnShowToast(
                "Level 3 verification finished: the outputs DIFFER. " +
                "See the attestation card." +
                _fsSettledRecordSuffix(dictInFlight), "warning");
        } else if (sPhase === "no-verdict") {
            VaibifyApp.fnShowToast(
                "Level 3 verification reached no verdict — nothing was " +
                "attested. See the reason in the PROOF tab.", "warning");
        }
    }

    function _fsSettledRecordSuffix(dictInFlight) {
        /* What the settled run WROTE, from the status record: which
           kind of record, and whether a reproduced manifest now
           sits beside the pinned one. Both are facts the researcher
           acts on next -- one names where to look, the other names
           what to click. */
        var sSuffix = "";
        if (dictInFlight.sRecordKind === "reproduction") {
            sSuffix += " It was recorded as a reproduction under " +
                ".vaibify/reproductions/, not as this project's " +
                "attestation.";
        }
        if (dictInFlight.sReproducedManifestPath) {
            sSuffix += " The reproduced manifest was written to " +
                dictInFlight.sReproducedManifestPath +
                "; Compare manifests is available on the PROOF tab.";
        }
        return sSuffix;
    }

    async function fnRender() {
        var elContent = _felGetTabContent();
        if (!elContent) return;
        if (!_sContainerId) {
            elContent.innerHTML = '<div class="proof-empty">' +
                'Connect to a project to see PROOF status.</div>';
            return;
        }
        if (_dictLastReadiness === null) {
            elContent.innerHTML = '<div class="proof-empty">' +
                'Loading PROOF readiness…</div>';
        }
        await Promise.all([
            _fnRefreshReadiness(),
            _fnRefreshL3Readiness(),
            _fnRefreshL3Attestation(),
        ]);
        _fnPaintFromCache();
        _fnSyncVerifyPolling();
    }

    async function _fnRefreshSlot(sSlot, sPathSuffix, fnStore) {
        /* One fetch per slot per project at a time; an answer is
           stored only while the tab still describes the project that
           asked. */
        if (!_sContainerId) return;
        var iGeneration = _iProjectGeneration;
        if (_dictInFlightGenerationBySlot[sSlot] === iGeneration) return;
        _dictInFlightGenerationBySlot[sSlot] = iGeneration;
        var dictAnswer;
        try {
            dictAnswer = await VaibifyApi.fdictGet(
                "/api/workflow/" + _sContainerId + sPathSuffix);
        } catch (error) {
            dictAnswer = {sError: error.message};
        } finally {
            if (_dictInFlightGenerationBySlot[sSlot] === iGeneration) {
                delete _dictInFlightGenerationBySlot[sSlot];
            }
        }
        if (iGeneration !== _iProjectGeneration) return;
        fnStore(dictAnswer);
    }

    async function _fnRefreshL3Readiness() {
        await _fnRefreshSlot("l3Readiness", "/level3/readiness",
            function (dictAnswer) { _dictLastL3Readiness = dictAnswer; });
    }

    async function _fnRefreshL3Attestation() {
        await _fnRefreshSlot("l3Attestation", "/level3/attestation",
            function (dictAnswer) { _dictLastL3Attestation = dictAnswer; });
    }

    async function _fnRefreshReadiness() {
        await _fnRefreshSlot("readiness", "/level2/readiness",
            function (dictAnswer) { _dictLastReadiness = dictAnswer; });
    }

    function _fnPaintFromCache() {
        var elContent = _felGetTabContent();
        if (!elContent) return;
        if (_dictLastReadiness && _dictLastReadiness.sError) {
            elContent.innerHTML = '<div class="proof-empty">' +
                'Could not load readiness: ' +
                fnEscapeHtml(_dictLastReadiness.sError) +
                '</div>';
            return;
        }
        if (!_dictLastReadiness) return;
        var iLevel = _dictLastReadiness.iProofLevel || 0;
        _fnSeedExpandedLevels(iLevel);
        var dictTailScroll = _fdictReadVerifyTailScroll(elContent);
        elContent.innerHTML = _fsRenderHeaderCard(iLevel) +
            _fsRenderLevelSection(1) +
            _fsRenderLevelSection(2) +
            _fsRenderLevelSection(3);
        _fnRestoreVerifyTailScroll(elContent, dictTailScroll);
        _fnBindGapFixLinks();
        _fnBindLevelSectionHeaders();
        _fnBindGenerateTemplateButton();
        _fnBindVerifyL3Button();
        _fnBindCompareButtons();
        _fnBindProgressSegments();
    }

    /* --- Level sections: requirements + live state + how-to --- */

    var _setExpandedLevels = new Set();
    var _bExpandSeeded = false;

    function _fnSeedExpandedLevels(iLevel) {
        // First paint: open the level the researcher is working
        // toward (the lowest level with an unmet requirement);
        // afterwards their manual choices win.
        if (_bExpandSeeded) return;
        _bExpandSeeded = true;
        for (var i = 1; i <= 3; i++) {
            var listRows = _DICT_REQUIREMENT_CATALOG[i];
            var bAllMet = listRows.every(function (dictReq) {
                return _fbRequirementMet(dictReq);
            });
            if (!bAllMet) {
                _setExpandedLevels.add(i);
                return;
            }
        }
        _setExpandedLevels.add(3);
    }

    function _fbRequirementMet(dictReq) {
        var sKey = dictReq.sStateKey;
        if (sKey === "gitRepo") {
            var dictWorkflow = (VaibifyApp &&
                VaibifyApp.fdictGetWorkflow)
                ? VaibifyApp.fdictGetWorkflow() : null;
            return Boolean((dictWorkflow || {}).sProjectRepoPath);
        }
        if (sKey === "stepsSelfConsistent") {
            return (_dictLastReadiness.iProofLevel || 0) >= 1;
        }
        var dictGaps = _dictLastReadiness.dictLevel2Gaps || {};
        if (sKey in dictGaps) return dictGaps[sKey] === true;
        var dictL3 = (_dictLastL3Readiness &&
            _dictLastL3Readiness.dictL3ReadinessGaps) || {};
        return dictL3[sKey] === true;
    }

    function _fsBuildLevelLight(sState, sTooltip) {
        // "met" is this tab's accessibility language for an attained
        // requirement; the cell markup comes from the shared builder.
        return VaibifyUtilities.fsBuildLevelCell(
            sState, sTooltip, "met");
    }

    function _fsRenderLevelSection(iLevelSection) {
        var listRows = _DICT_REQUIREMENT_CATALOG[iLevelSection];
        var bOpen = _setExpandedLevels.has(iLevelSection);
        // Optional rows (bOptional) never gate their level, so they
        // are excluded from the met count — a missing optional file
        // must not read as a Level blocker.
        var listGating = listRows.filter(function (dictReq) {
            return dictReq.bOptional !== true;
        });
        var iMet = listGating.filter(_fbRequirementMet).length;
        var sState = iMet === listGating.length ? "attained"
            : (iMet === 0 ? "none" : "partial");
        var sHtml = '<div class="proof-card proof-level-section' +
            (bOpen ? '' : ' collapsed') + '" data-level="' +
            iLevelSection + '">' +
            '<div class="proof-card-header proof-level-section-header"' +
            ' data-level="' + iLevelSection + '">' +
            '<span class="proof-card-title">' +
            _DICT_LEVEL_SECTION_TITLES[iLevelSection] + '</span>' +
            '<span class="proof-card-summary">' + iMet + ' of ' +
            listGating.length + ' met</span>' +
            _fsBuildLevelLight(sState,
                _DICT_LEVEL_SECTION_TITLES[iLevelSection]) +
            '</div>';
        if (bOpen) {
            sHtml += '<div class="proof-card-body">';
            for (var i = 0; i < listRows.length; i++) {
                sHtml += _fsRenderRequirementEntry(listRows[i]);
            }
            if (iLevelSection === 3) {
                sHtml += _fsRenderLevel3Extras();
            }
            sHtml += '</div>';
        }
        return sHtml + '</div>';
    }

    // The Level 2 authorities' states, as level-cell lights. Unknown
    // is never "not met": a stale record, one written before vaibify
    // asked what a reader is served, one about another remote and a
    // withheld comparison are all evidence that cannot answer.
    var _DICT_LEVEL2_STATE_LIGHTS = {
        "public": "attained", "matched": "attained",
        "not-public": "none", "differs": "none",
        "unknown": "unknown",
    };

    function _fdictLevel2BackendState(dictReq) {
        // A Level 2 row names a remote (sStateService) and the gaps
        // map holding its authority's answer (sStateSource). A hub
        // that ships no such map leaves the row on its boolean.
        if (!dictReq.sStateService) return null;
        var dictGaps = (_dictLastReadiness || {}).dictLevel2Gaps || {};
        var dictStates = dictGaps[dictReq.sStateSource] || {};
        return dictStates[dictReq.sStateService] || null;
    }

    function _fsRequirementStateOrEmpty(dictReq) {
        // A row may name a backend STATE instead of settling for the
        // met/not-met pair. The environment archive needs it: "not
        // deposited", "the deposit covers another platform",
        // "vaibify could not reach Zenodo" and "declined, and the
        // image is gone" are all not-met, and painting them the same
        // makes a check nobody performed look like a failed one. The
        // state is the BACKEND's verdict — this renders it and never
        // re-derives it, which is the mistake the determinism row
        // shipped.
        if (!dictReq.sStateSource) return "";
        var dictLevel2 = _fdictLevel2BackendState(dictReq);
        if (dictLevel2) {
            return _DICT_LEVEL2_STATE_LIGHTS[dictLevel2.sState] ||
                "unknown";
        }
        if (dictReq.sStateService) return "";
        var dictState = (_dictLastL3Readiness || {})[dictReq.sStateSource];
        return (dictState && dictState.sState) || "";
    }

    function _fbRequirementAnswerMissing(dictReq) {
        /* A Level 3 row's verdict comes from the Level 3 readiness
           answer. When that request failed (its slot holds an error,
           not an answer) or has not arrived, the row has NO verdict:
           painting "not met" would be the tab inventing a failure the
           gate never reported. */
        var sKey = dictReq.sStateKey;
        if (sKey === "gitRepo" || sKey === "stepsSelfConsistent") {
            return false;
        }
        if (sKey in ((_dictLastReadiness || {}).dictLevel2Gaps || {})) {
            return false;
        }
        var dictL3 = _dictLastL3Readiness || {};
        return !dictL3.dictL3ReadinessGaps;
    }

    function _fsRenderRequirementEntry(dictReq) {
        var bMet = _fbRequirementMet(dictReq);
        var sBackendState = _fsRequirementStateOrEmpty(dictReq);
        if (_fbRequirementAnswerMissing(dictReq)) {
            return _fsRenderUnansweredRequirementEntry(dictReq);
        }
        var sReason = sBackendState
            ? ((_fdictLevel2BackendState(dictReq) || {}).sReason || "")
            : "";
        // An unmet optional row shows the neutral dash, never a red
        // light — it is recommended, not a blocker.
        var sLight = sBackendState
            ? _fsBuildLevelLight(sBackendState,
                dictReq.sLabel + ": " + (sReason || sBackendState))
            : (!bMet && dictReq.bOptional === true)
            ? _fsBuildLevelLight("not-applicable",
                dictReq.sLabel + ": optional, not tracked")
            : _fsBuildLevelLight(
                bMet ? "attained" : "none",
                dictReq.sLabel + ": " + (bMet ? "met" : "not met"));
        var sLink = "";
        if (!bMet && dictReq.sFixTabPanel) {
            sLink = ' <a class="proof-gap-fix" data-target-tab="' +
                dictReq.sFixTabPanel + '"' +
                (dictReq.sFixRequirementGroup
                    ? ' data-req-group="' +
                      fnEscapeHtml(dictReq.sFixRequirementGroup) +
                      '" data-req-row="' +
                      fnEscapeHtml(dictReq.sFixRequirementRow || "") +
                      '"'
                    : '') +
                ' href="#">' +
                fnEscapeHtml(dictReq.sFixLabel) + '</a>';
        }
        return '<div class="proof-req-entry state-' +
            (bMet ? "satisfied" : "unsatisfied") + '" data-req-key="' +
            fnEscapeHtml(dictReq.sStateKey) + '">' +
            '<div class="proof-req-row">' + sLight +
            '<span class="proof-req-label">' +
            fnEscapeHtml(dictReq.sLabel) + '</span></div>' +
            '<div class="proof-req-what">' +
            fnEscapeHtml(dictReq.sWhat) + '</div>' +
            _fsRenderRequirementReason(sBackendState, sReason) +
            '<div class="proof-req-how">' +
            fnEscapeHtml(dictReq.sHow) + sLink + '</div></div>';
    }

    function _fsRenderRequirementReason(sBackendState, sReason) {
        // The backend's own sentence for an unmet or unknown row: why,
        // and usually the remedy. An attained row needs no reason.
        if (!sReason || sBackendState === "attained") return "";
        return '<div class="proof-req-reason">' +
            fnEscapeHtml(sReason) + '</div>';
    }

    function _fsRenderUnansweredRequirementEntry(dictReq) {
        return '<div class="proof-req-entry state-unknown" ' +
            'data-req-key="' + fnEscapeHtml(dictReq.sStateKey) + '">' +
            '<div class="proof-req-row">' +
            _fsBuildLevelLight("unknown", dictReq.sLabel +
                ": the readiness check did not answer") +
            '<span class="proof-req-label">' +
            fnEscapeHtml(dictReq.sLabel) + '</span></div>' +
            '<div class="proof-req-what">' +
            fnEscapeHtml(dictReq.sWhat) + '</div>' +
            '<div class="proof-req-how">The readiness check did not ' +
            'answer, so this requirement has no verdict yet.</div></div>';
    }

    function _fsRenderLevel3Extras() {
        var dictL3 = (_dictLastL3Readiness &&
            _dictLastL3Readiness.dictL3ReadinessGaps) || {};
        return _fsRenderVerifyL3Button(dictL3) +
            _fsRenderVerifyProgressCard() +
            _fsRenderNoVerdictCard() +
            _fsRenderUnsettledTeardownCard() +
            _fsRenderL3AttestationCard(dictL3) +
            _fsRenderLatestReproductionCard() +
            _fsRenderReproductionHistory() +
            _fsRenderL3HistoryTable();
    }

    function _fnBindLevelSectionHeaders() {
        var elContent = _felGetTabContent();
        if (!elContent) return;
        elContent.querySelectorAll(".proof-level-section-header")
            .forEach(function (elHeader) {
                elHeader.addEventListener("click", function () {
                    var iLevel = parseInt(
                        elHeader.dataset.level, 10);
                    if (_setExpandedLevels.has(iLevel)) {
                        _setExpandedLevels.delete(iLevel);
                    } else {
                        _setExpandedLevels.add(iLevel);
                    }
                    _fnPaintFromCache();
                });
            });
    }

    function _fnNotifyCachedProofLevel(iLevel) {
        // Mirror the PROOF-tab's read of /level2/readiness into the
        // application state so per-step level dots can render before
        // the PROOF tab is open.
        if (VaibifyApp && VaibifyApp.fnSetCachedProofLevel) {
            VaibifyApp.fnSetCachedProofLevel(iLevel);
        }
    }

    function _fsRenderHeaderCard(iLevel) {
        _fnNotifyCachedProofLevel(iLevel);
        var dictHeader = _DICT_LEVEL_HEADERS[iLevel] ||
            _DICT_LEVEL_HEADERS[0];
        return '<div class="proof-header-card">' +
            '<div class="proof-header-title">' +
            fnEscapeHtml(dictHeader.sTitle) + '</div>' +
            '<div class="proof-header-subtitle">' +
            fnEscapeHtml(dictHeader.sSubtitle) + '</div>' +
            '<div class="proof-header-progress-wrap">' +
            _fsFormatBlockerCountSuffix(iLevel) +
            '</div></div>';
    }

    function _fsFormatBlockerCountSuffix(iLevel) {
        // Section F: workflow-header progression. Four states (L0..L3),
        // each rendered as two clickable segments separated by ' · '.
        // Reuses the existing PROOF-tab readiness cards as the click
        // target so the header is a navigation aid, not a new page.
        var dictCounts = _fdictBlockerCountsByLevel();
        var listSegments = _flistProgressSegments(iLevel, dictCounts);
        if (listSegments.length === 0) return "";
        var sHtml = '<div class="proof-progress">';
        for (var i = 0; i < listSegments.length; i++) {
            if (i > 0) {
                sHtml += '<span class="proof-progress-divider"> · </span>';
            }
            sHtml += listSegments[i];
        }
        sHtml += '</div>';
        return sHtml;
    }

    function _fdictBlockerCountsByLevel() {
        if (VaibifyApp && VaibifyApp.fdictBlockerCountsByLevel) {
            return VaibifyApp.fdictBlockerCountsByLevel();
        }
        var iCount = (VaibifyApp && VaibifyApp.fiGetL1BlockerCount)
            ? VaibifyApp.fiGetL1BlockerCount() : 0;
        return {iLevel1: iCount, iLevel2: 0, iLevel3: 0};
    }

    function _flistProgressSegments(iLevel, dictCounts) {
        if (iLevel >= 3) return [_fsProgressSegment("L3", "Reproducible ✓", "green")];
        if (iLevel === 2) return _flistL2DoneSegments();
        if (iLevel === 1) return _flistL1DoneSegments(dictCounts);
        return [_fsProgressSegment("L1",
            "Self-Consistent (" + dictCounts.iLevel1 +
            _fsBlockerNoun(dictCounts.iLevel1) + ")", "red")];
    }

    function _flistL1DoneSegments(dictCounts) {
        return [
            _fsProgressSegment("L1", "Self-Consistent ✓", "green"),
            _fsProgressSegment("L2",
                "Published (" + dictCounts.iLevel2 + " blocking)", "orange"),
        ];
    }

    function _flistL2DoneSegments() {
        return [
            _fsProgressSegment("L2", "Published ✓", "green"),
            _fsProgressSegment("L3", "Reproducible (env pending)", "yellow"),
        ];
    }

    function _fsProgressSegment(sLevelKey, sLabel, sColorClass) {
        var sTitle = sLevelKey === "L1"
            ? "Show the blocking steps in the step list"
            : "Jump to the Level " + sLevelKey.charAt(1) +
                " readiness card";
        return '<span class="proof-progress-segment ' +
            'proof-progress-state-' + sColorClass + '" ' +
            'data-progress-target="' + sLevelKey + '" ' +
            'title="' + sTitle + '">' +
            fnEscapeHtml(sLabel) + '</span>';
    }

    function _fsBlockerNoun(iCount) {
        var sNoun = iCount === 1 ? "step" : "steps";
        return " " + sNoun + " blocking";
    }

    function _fnBindProgressSegments() {
        var elContent = _felGetTabContent();
        if (!elContent) return;
        var listSegments = elContent.querySelectorAll(
            ".proof-progress-segment");
        Array.prototype.forEach.call(listSegments, function (elSegment) {
            elSegment.addEventListener("click", function () {
                _fnScrollToReadiness(elSegment.dataset.progressTarget);
            });
        });
    }

    function _fnScrollToReadiness(sLevelKey) {
        if (sLevelKey === "L1") {
            // The Level 1 work itself lives in the step list — take
            // the researcher to the blocked steps rather than a dead
            // in-tab scroll.
            var elStepsTab = document.querySelector(
                '.left-tab[data-panel="steps"]');
            if (elStepsTab) elStepsTab.click();
            return;
        }
        var iLevel = sLevelKey === "L3" ? 3 : 2;
        _setExpandedLevels.add(iLevel);
        _fnPaintFromCache();
        var el = _felGetTabContent();
        if (!el) return;
        var elTarget = el.querySelector(
            '.proof-level-section[data-level="' + iLevel + '"]');
        if (!elTarget) return;
        elTarget.scrollIntoView({behavior: "smooth", block: "start"});
    }

    function _fnBindGapFixLinks() {
        var elContent = _felGetTabContent();
        if (!elContent) return;
        elContent.querySelectorAll(".proof-gap-fix").forEach(
            function (elLink) {
                elLink.addEventListener("click", function (event) {
                    event.preventDefault();
                    _fnNavigateToFixSurface(
                        elLink.dataset.targetTab,
                        elLink.dataset.reqGroup || "",
                        elLink.dataset.reqRow || "");
                });
            });
    }

    function _fnNavigateToFixSurface(sTargetTab, sReqGroup, sReqRow) {
        var elTab = document.querySelector(
            '.left-tab[data-panel="' + sTargetTab + '"]'
        );
        if (elTab) elTab.click();
        if (!sReqGroup) return;
        // Row-level deep link: open the Project-block group + row,
        // then scroll the row header into view once the re-render
        // has painted it.
        VaibifyApp.fnExpandRequirementRow(sReqGroup, sReqRow);
        window.requestAnimationFrame(function () {
            var elRow = document.querySelector(
                '.requirement-row-header[data-req="' + sReqRow + '"]'
            );
            if (elRow) {
                elRow.scrollIntoView(
                    {behavior: "smooth", block: "center"});
            }
        });
    }

    function _fnBindGenerateTemplateButton() {
        var elContent = _felGetTabContent();
        if (!elContent) return;
        elContent.querySelectorAll(
            ".btn-proof-generate-template"
        ).forEach(function (elButton) {
            elButton.addEventListener(
                "click", _fnHandleGenerateTemplate
            );
        });
    }

    async function _fnHandleGenerateTemplate() {
        if (!_sContainerId) return;
        try {
            var dictResult = await VaibifyApi.fdictPost(
                "/api/workflow/" + _sContainerId +
                "/ai-declaration/generate-template",
                {}
            );
            VaibifyApp.fnShowToast(
                "AI_USAGE.md template written to " +
                dictResult.sRelativePath, "info"
            );
        } catch (error) {
            VaibifyApp.fnShowToast(
                "Template generation failed: " + error.message,
                "error"
            );
        }
        await fnRender();
    }

    function _fsRenderVerifyL3Button(dictL3) {
        var bReady = dictL3.bL3ReadinessOK === true;
        var sDisabled = bReady ? "" : " disabled";
        var sTooltip = bReady ? "Run the Level 3 rebuild + hash compare " +
            "(can take hours)" :
            "All six readiness checks must pass before attempting " +
            "Level 3 verification";
        var sInFlight = _bVerifyInFlight ? " in-flight" : "";
        var sLabel = _bVerifyInFlight ? "Verifying…" :
            "Verify Level 3 Reproducibility";
        return '<div class="proof-verify-row">' +
            '<button type="button" class="btn-proof-verify-l3' +
            sInFlight + '" title="' + fnEscapeHtml(sTooltip) + '"' +
            sDisabled + '>' + fnEscapeHtml(sLabel) +
            '</button></div>';
    }

    function _fsRenderVerifyProgressCard() {
        if (!_fbVerificationIsLive()) return "";
        var dictInFlight = _fdictInFlightVerification();
        var sPhase = dictInFlight.sPhase === "starting" ?
            "Starting…" :
            "Re-running the workflow in a throwaway copy of this " +
            "project. This can take as long as the workflow itself.";
        return '<div class="proof-card proof-verify-progress">' +
            '<div class="proof-card-header">' +
            '<span class="proof-card-title">Verification in progress' +
            '</span>' +
            '<span class="proof-card-summary pulsing">running</span>' +
            '</div><div class="proof-card-body">' +
            fnEscapeHtml(sPhase) +
            _fsRenderVerifyOutput(dictInFlight) +
            '</div></div>';
    }

    function _fdictLiveOutputOfThisRun(dictInFlight) {
        /* The hub keeps the last run's lines after it ends; only the
           lines of the run in flight belong under this card. */
        var dictLive = (_dictLastL3Attestation &&
            _dictLastL3Attestation.dictLiveOutput) || null;
        if (!dictLive || !dictInFlight ||
                dictLive.sAttemptId !== dictInFlight.sAttemptId) {
            return null;
        }
        return dictLive;
    }

    function _fsRenderVerifyOutput(dictInFlight) {
        var dictLive = _fdictLiveOutputOfThisRun(dictInFlight);
        if (!dictLive || !dictLive.iLineCount) return "";
        var saLines = dictLive.saTailLines || [];
        var sStep = dictLive.sStepLabel
            ? '<div class="proof-verify-step">Step ' +
              fnEscapeHtml(dictLive.sStepLabel) +
              (dictLive.sStepName ? ": " + fnEscapeHtml(dictLive.sStepName) : "") +
              '</div>'
            : "";
        return sStep +
            '<pre class="proof-verify-tail">' +
            fnEscapeHtml(saLines.join("\n")) + '</pre>' +
            '<div class="proof-verify-caption">The last ' + saLines.length +
            ' of ' + dictLive.iLineCount + ' lines the throwaway container ' +
            'has printed.</div>';
    }

    function _fdictReadVerifyTailScroll(elContent) {
        /* Each poll rebuilds the tab. At the newest line the log follows
           new lines; scrolled back, it stays where the reader is. */
        var elTail = elContent.querySelector(".proof-verify-tail");
        if (!elTail) return {bFollowing: true, iScrollTop: 0};
        return {
            bFollowing: elTail.scrollHeight - elTail.scrollTop -
                elTail.clientHeight < 8,
            iScrollTop: elTail.scrollTop,
        };
    }

    function _fnRestoreVerifyTailScroll(elContent, dictScroll) {
        var elTail = elContent.querySelector(".proof-verify-tail");
        if (!elTail) return;
        elTail.scrollTop = dictScroll.bFollowing
            ? elTail.scrollHeight : dictScroll.iScrollTop;
    }

    function _fsRenderNoVerdictCard() {
        // Deliberately NOT an attestation. The run reached no verdict,
        // so there is nothing on disk and nothing about Level 3 has
        // changed -- but the researcher still has to be told why.
        var dictNoVerdict = (_dictLastL3Attestation &&
            _dictLastL3Attestation.dictLastNoVerdict) || null;
        if (!dictNoVerdict) return "";
        var listReasons = dictNoVerdict.listReasons || [];
        var sReasons = listReasons.map(function (sReason) {
            return '<li>' + fnEscapeHtml(sReason) + '</li>';
        }).join("");
        return '<div class="proof-card proof-no-verdict">' +
            '<div class="proof-card-header">' +
            '<span class="proof-card-title">Last attempt reached no ' +
            'verdict</span></div>' +
            '<div class="proof-card-body">' +
            'Nothing was attested, and your Level 3 status is ' +
            'unchanged. The run could not be completed:' +
            '<ul class="proof-no-verdict-reasons">' + sReasons +
            '</ul></div></div>';
    }

    function _fsRenderUnsettledTeardownCard() {
        // A shadow container the rerun could not PROVE destroyed may
        // still be running on the researcher's daemon. The verdict
        // above it stands either way -- the comparison finished before
        // the teardown -- but hiding this would absorb a live
        // container into a passed attestation, and the dashboard never
        // suppresses container state.
        var dictTeardown = (_dictLastL3Attestation &&
            _dictLastL3Attestation.dictUnsettledTeardown) || null;
        if (!dictTeardown) return "";
        return '<div class="proof-card proof-unsettled-teardown">' +
            '<div class="proof-card-header">' +
            '<span class="proof-card-title">Throwaway container not ' +
            'proven destroyed</span></div>' +
            '<div class="proof-card-body">' +
            'The last verification finished, but the throwaway copy ' +
            'of this project could not be proven removed and may ' +
            'still be running: ' +
            fnEscapeHtml(dictTeardown.sReason || "") +
            ' The next verification will attempt to reclaim it.' +
            '</div></div>';
    }

    function _fsRenderL3AttestationCard(dictL3) {
        if (!_dictLastL3Attestation) return "";
        var dictCurrent = _dictLastL3Attestation.dictCurrentAttestation;
        if (!dictCurrent) {
            return '<div class="proof-card proof-attestation-card empty">' +
                '<div class="proof-card-header">' +
                '<span class="proof-card-title">Level 3 Attestation</span>' +
                '</div><div class="proof-card-body">' +
                'No reproduction attempt on file yet.' +
                '</div></div>';
        }
        var sStatus = dictCurrent.sStatus || "unknown";
        var sStale = _fsRenderStalenessNotice(dictCurrent);
        /* A record the server marks historical -- the byte-only
           verifier's, or one graded under a comparison policy that is
           no longer current -- is true about the check that made it
           and never shown as current (design F11, D7). */
        var bHistorical = dictCurrent.bHistorical === true;
        var sSummary = bHistorical ? "previous check" : sStatus;
        if (bHistorical) {
            sStatus = "historical";
        }
        // sStatus comes from an agent-writable JSON file; it must be
        // escaped in the attribute context too, not just as text.
        return '<div class="proof-card proof-attestation-card status-' +
            fnEscapeHtml(sStatus) + '">' +
            '<div class="proof-card-header">' +
            '<span class="proof-card-title">Level 3 Attestation</span>' +
            '<span class="proof-card-summary">' +
            fnEscapeHtml(sSummary) + '</span>' +
            '</div><div class="proof-card-body">' +
            _fsRenderAttestationDetails(dictCurrent) +
            sStale +
            _fsRenderCompareButton(dictCurrent, "attestation") +
            '</div></div>';
    }

    function _fsRenderAttestationDetails(dictCurrent) {
        var sTimestamp = dictCurrent.sAttestedAtUtc || "?";
        var sManifest = (dictCurrent.sManifestDigestAtAttestation ||
            "").slice(0, 19);
        var sImage = (dictCurrent.sImageDigest || "").slice(0, 32);
        var iMatched = dictCurrent.iOutputHashesMatched || 0;
        var iTotal = dictCurrent.iOutputHashesTotal || 0;
        var fDuration = dictCurrent.fDurationSeconds || 0;
        return '<div class="proof-attestation-details">' +
            fsRenderAssessmentVerdict(dictCurrent) +
            '<div>Timestamp: <code>' +
            fnEscapeHtml(sTimestamp) + '</code></div>' +
            '<div>Manifest digest: <code>' +
            fnEscapeHtml(sManifest) + '…</code></div>' +
            '<div>Image: <code>' +
            fnEscapeHtml(sImage) + '…</code></div>' +
            '<div>Outputs regenerated identically: ' + iMatched + ' / ' +
            iTotal + '</div>' +
            _fsRenderPinnedInputCounts(dictCurrent) +
            '<div>Duration: ' + fDuration.toFixed(1) +
            ' s</div>' +
            _fsRenderFileOutcomesOrCarried(dictCurrent) +
            '</div>';
    }

    function fsDescribeHistoricalRecord(dictRecord) {
        /* What a previous check said, in the words of the check that
           said it. The byte-only verifier compared hashes alone and
           could pass with failing tests, so its pass is "byte-identical
           under the previous check", never a current reproduction. */
        var sDay = String(dictRecord.sAttestedAtUtc || "").slice(0, 10);
        if (dictRecord.sVerdictRendered) {
            return dictRecord.sVerdictRendered + " (graded under " +
                (dictRecord.sComparisonPolicy || "an earlier policy") +
                ", a previous check, on " + sDay + ")";
        }
        if (dictRecord.sStatus === "passed") {
            return "Byte-identical under the previous check (before " +
                sDay + ")";
        }
        return "Did not reproduce under the previous check (before " +
            sDay + ")";
    }

    function fsRenderAssessmentVerdict(dictRecord) {
        /* The verdict is the comparison policy's own sentence, always
           with its tally: a comparison verdict shown without the count
           of files that differ reads as byte identity. Nothing here
           decides a verdict; it renders the record's. */
        if (dictRecord.bHistorical === true) {
            return '<div class="proof-attestation-verdict ' +
                'proof-attestation-historical">' +
                fnEscapeHtml(fsDescribeHistoricalRecord(dictRecord)) +
                '. The current Level 3 requirement does not accept a ' +
                'previous check; verify again to assess this project.' +
                '</div>';
        }
        if (!dictRecord.sVerdictRendered) return "";
        var sTally = (dictRecord.dictAssessmentReport || {})
            .sTallyRendered || dictRecord.sTallyRendered || "";
        return '<div class="proof-attestation-verdict">' +
            fnEscapeHtml(dictRecord.sVerdictRendered) + '</div>' +
            (sTally ? '<div class="proof-attestation-tally">' +
                fnEscapeHtml(sTally) + '</div>' : "") +
            (dictRecord.sComparisonPolicy ?
                '<div>Comparison policy: <code>' +
                fnEscapeHtml(dictRecord.sComparisonPolicy) +
                '</code></div>' : "");
    }

    function _fsRenderPinnedInputCounts(dictRecord) {
        /* Scripts, input data and environment files are checked
           UNCHANGED, never regenerated, so they are counted apart. A
           record that predates the split carries null here and says
           so rather than inventing a zero. */
        if (typeof dictRecord.iPinnedInputsTotal !== "number") {
            return '<div>Pinned inputs unchanged: not recorded (this ' +
                'attestation predates the regeneration check)</div>';
        }
        return '<div>Pinned inputs unchanged: ' +
            (dictRecord.iPinnedInputsUnchanged || 0) + ' / ' +
            dictRecord.iPinnedInputsTotal + '</div>';
    }

    function _fsRenderFileOutcomesOrCarried(dictRecord) {
        /* A record that kept every per-file hash renders the shared
           table; an older one (schema v4 and before) kept only the
           carried list, and that is all it can honestly show. */
        var listOutcomes = dictRecord.listFileOutcomes;
        if (listOutcomes && listOutcomes.length) {
            return VaibifyFileOutcomes.fsRenderFileOutcomesTable(
                listOutcomes);
        }
        return _fsRenderCarriedPaths(dictRecord);
    }

    function _fsRenderCompareButton(dictRecord, sRecordKind) {
        /* Only when this record wrote a reproduced manifest: a v4
           attestation has null here and offers nothing to compare. */
        var sManifestPath = dictRecord.sReproducedManifestPath;
        if (typeof sManifestPath !== "string" || !sManifestPath) return "";
        return '<div class="proof-compare-row">' +
            '<button type="button" class="btn btn-compare-manifests" ' +
            'data-record-kind="' + fnEscapeHtml(sRecordKind) + '" ' +
            'title="Open MANIFEST.sha256 and ' +
            fnEscapeHtml(sManifestPath) +
            ' side by side in the file viewers, each line coloured by ' +
            'its outcome">Compare manifests</button></div>';
    }

    function _fsRenderLatestReproductionCard() {
        /* A reproduction is the reproducer's own record, written when
           the clone's attestation belongs to somebody else. It sits
           beneath the attestation and never stands in for it; the
           Level 3 cell reads nothing from it. */
        var dictReproduction = (_dictLastL3Attestation &&
            _dictLastL3Attestation.dictLatestReproduction) || null;
        if (!dictReproduction) return "";
        var sVerdict = dictReproduction.sVerdict || "no-verdict";
        var iMatched = dictReproduction.iOutputHashesMatched || 0;
        var iTotal = dictReproduction.iOutputHashesTotal || 0;
        var listCarried = dictReproduction.listCarriedPaths || [];
        return '<div class="proof-card proof-reproduction-card verdict-' +
            fnEscapeHtml(sVerdict) + '">' +
            '<div class="proof-card-header">' +
            '<span class="proof-card-title">Your reproduction</span>' +
            '<span class="proof-card-summary">' +
            fnEscapeHtml(sVerdict) + '</span>' +
            '</div><div class="proof-card-body">' +
            '<div class="proof-attestation-details">' +
            fsRenderAssessmentVerdict(dictReproduction) +
            '<div>Recorded: <code>' +
            fnEscapeHtml(dictReproduction.sCreatedAtIso || "?") +
            '</code></div>' +
            '<div>Outputs regenerated identically: ' + iMatched + ' / ' +
            iTotal +
            (listCarried.length ?
                '; ' + listCarried.length + ' carried in unchanged' : "") +
            '</div>' +
            '<div class="proof-reproduction-note">' +
            fnEscapeHtml(dictReproduction.sRecordedNote || "") +
            '</div>' +
            _fsRenderFileOutcomesOrCarried(dictReproduction) +
            '</div>' +
            _fsRenderCompareButton(dictReproduction, "reproduction") +
            '</div></div>';
    }

    function _fsRenderReproductionHistory() {
        /* Every reproduction this clone recorded, newest first; the
           latest one already has its own card above. Shown only when
           there is an earlier one to add. */
        var listRecords = (_dictLastL3Attestation &&
            _dictLastL3Attestation.listReproductionHistory) || [];
        if (listRecords.length < 2) return "";
        var sRows = listRecords.slice(0, 20).map(function (dictRecord) {
            return '<tr><td><code>' +
                fnEscapeHtml(dictRecord.sCreatedAtIso || "?") +
                '</code></td><td>' + fnEscapeHtml(
                    dictRecord.sVerdictRendered ||
                    dictRecord.sVerdict || "?") + '</td></tr>';
        }).join("");
        return '<div class="proof-card proof-reproduction-history-card">' +
            '<div class="proof-card-header">' +
            '<span class="proof-card-title">Your reproductions</span>' +
            '<span class="proof-card-summary">' + listRecords.length +
            ' recorded</span></div><div class="proof-card-body">' +
            '<table class="proof-history-table"><thead><tr>' +
            '<th>Recorded</th><th>Verdict</th></tr></thead><tbody>' +
            sRows + '</tbody></table></div></div>';
    }

    function _fnBindCompareButtons() {
        var elContent = _felGetTabContent();
        if (!elContent) return;
        elContent.querySelectorAll(".btn-compare-manifests")
            .forEach(function (elButton) {
                elButton.addEventListener("click", function () {
                    VaibifyApp.fnCompareManifests(
                        elButton.dataset.recordKind || "");
                });
            });
    }

    function _fsRenderCarriedPaths(dictCurrent) {
        // The counts above describe only what execution produced. Any
        // file listed here was carried in as given -- a human made it,
        // the rerun could not repeat that, and so the attestation
        // makes NO claim about it. Saying so is what keeps the matched
        // count from reading as a claim about the whole manifest.
        var listCarried = dictCurrent.listCarriedPaths;
        if (!listCarried || !listCarried.length) return "";
        var sItems = listCarried.map(function (sPath) {
            return '<li><code>' + fnEscapeHtml(sPath) + '</code></li>';
        }).join("");
        return '<div class="proof-attestation-carried">' +
            'Not re-derived (produced by a step a human runs, and ' +
            'carried in unchanged so the steps below it had their real ' +
            'inputs):<ul>' + sItems + '</ul></div>';
    }

    function _fsRenderStalenessNotice(dictCurrent) {
        var sLive = _dictLastL3Attestation.sLiveManifestDigest || "";
        var sRecorded = dictCurrent.sManifestDigestAtAttestation || "";
        if (!sLive || !sRecorded || sLive === sRecorded) return "";
        return '<div class="proof-attestation-stale">' +
            'Manifest digest changed since attestation; ' +
            're-run verification to refresh.</div>';
    }

    function _fsRenderL3HistoryTable() {
        var listHistory = (_dictLastL3Attestation &&
            _dictLastL3Attestation.listHistory) || [];
        if (!listHistory.length) return "";
        var sRows = listHistory.slice(0, 20).map(
            _fsRenderHistoryRow).join("");
        return '<div class="proof-card proof-history-card">' +
            '<div class="proof-card-header">' +
            '<span class="proof-card-title">' +
            'Reproduction History</span>' +
            '<span class="proof-card-summary">' +
            listHistory.length + ' attempt(s)</span>' +
            '</div><div class="proof-card-body">' +
            '<table class="proof-history-table">' +
            '<thead><tr><th>Timestamp</th><th>Status</th>' +
            '<th>Manifest</th><th>Duration</th></tr></thead>' +
            '<tbody>' + sRows + '</tbody></table>' +
            '</div></div>';
    }

    function _fsBuildHistoryStatusIconHtml(sStatus) {
        // Warning glyph, never an X: a non-passed reproduction
        // attempt is a failed verification, so the glyph reads red.
        if (sStatus === "passed") return "✓";
        return '<span class="proof-history-fail-glyph">⚠</span>';
    }

    function _fsRenderHistoryRow(dictEntry) {
        var sStatus = dictEntry.sStatus || "?";
        var sIconHtml = _fsBuildHistoryStatusIconHtml(sStatus);
        /* A previous check is labelled as one; an assessed attempt
           shows its verdict, the server's word for it. */
        var sLabel = dictEntry.bHistorical === true ?
            "previous check (" + sStatus + ")" :
            (dictEntry.sVerdict || sStatus);
        var sManifest = (dictEntry.sManifestDigestAtAttestation ||
            "").slice(0, 19);
        var fDuration = dictEntry.fDurationSeconds || 0;
        return '<tr class="state-' + fnEscapeHtml(sStatus) + '">' +
            '<td><code>' + fnEscapeHtml(
                dictEntry.sAttestedAtUtc || "?") +
            '</code></td>' +
            '<td>' + sIconHtml + ' ' + fnEscapeHtml(sLabel) +
            '</td>' +
            '<td><code>' + fnEscapeHtml(sManifest) +
            '…</code></td>' +
            '<td>' + fDuration.toFixed(1) + ' s</td></tr>';
    }

    function _fnBindVerifyL3Button() {
        var elContent = _felGetTabContent();
        if (!elContent) return;
        elContent.querySelectorAll(".btn-proof-verify-l3")
            .forEach(function (elButton) {
                if (elButton.disabled) return;
                elButton.addEventListener(
                    "click", _fnHandleVerifyL3,
                );
            });
    }

    function _fnHandleVerifyL3(eventClick) {
        // Confirm BEFORE anything, and through the shared opener in
        // VaibifyApp rather than a warning written here: the Project
        // block has its own Verify control, and the moment this text
        // exists twice one copy starts going stale. See
        // fnConfirmLevel3Verification for why the warning exists.
        //
        // The button goes with it. The opener spends seconds on a
        // readiness round trip before any modal appears, and the busy
        // state belongs to the opener rather than to each of its two
        // call sites -- the same reason the warning itself does.
        if (!_sContainerId) return;
        if (_bVerifyInFlight) return;
        VaibifyApp.fnConfirmLevel3Verification(
            _fnStartVerifyL3,
            eventClick && eventClick.currentTarget,
        );
    }

    async function _fnStartVerifyL3() {
        if (!_sContainerId) return;
        if (_bVerifyInFlight) return;
        _bVerifyInFlight = true;
        try {
            VaibifyApp.fnAwaitVerificationAttempt(await VaibifyApi.fdictPost(
                "/api/workflow/" + _sContainerId +
                "/level3/verify",
                {}
            ));
            VaibifyApp.fnShowToast(
                "Level 3 verification started. The workflow is " +
                "re-running in a throwaway copy of this project; " +
                "results will appear in the attestation card when it " +
                "completes.", "info"
            );
        } catch (error) {
            VaibifyApp.fnShowToast(
                "Level 3 verification failed to start: " + error.message,
                "error"
            );
        }
        _bVerifyInFlight = false;
        await fnRender();
    }

    function fdictGetL3Snapshot() {
        return {
            dictReadiness: _dictLastL3Readiness,
            dictAttestation: _dictLastL3Attestation,
        };
    }

    return {
        fnSetContainerId: fnSetContainerId,
        fnRender: fnRender,
        fdictGenerateTemplate: _fnHandleGenerateTemplate,
        fdictGetL3Snapshot: fdictGetL3Snapshot,
        fsRenderAssessmentVerdict: fsRenderAssessmentVerdict,
        fsDescribeHistoricalRecord: fsDescribeHistoricalRecord,
    };
})();
