"""Agent-action catalog for in-container agents.

Every researcher-initiated UI action that mutates state has exactly
one agent-facing name here. The in-container ``vaibify-do`` CLI reads
this catalog (serialized to JSON, shipped into the container at
connect time) and uses it to translate natural-language intent into
the HTTP or WebSocket call the UI itself would make.

Design notes:

- The authoritative list is :data:`LIST_AGENT_ACTIONS` below. Every
  state-mutating HTTP route should also be decorated with
  :func:`ffnAgentAction` so the invariant test can pair them up and
  catch drift.
- WebSocket actions are dispatched via a switch in
  :func:`pipelineServer.fnDispatchAction`, so there is no per-handler
  function to decorate; they live in the static list only.
- The shared constants :data:`S_SESSION_ENV_PATH`,
  :data:`S_CATALOG_JSON_PATH`, and :data:`S_SESSION_HEADER_NAME` are
  consumed by both the backend (when writing into a container) and
  the ``vaibify-do`` CLI (when reading). Changing any of them is a
  breaking change that requires coordinated updates.
"""

__all__ = [
    "LIST_AGENT_ACTIONS",
    "SET_INTENTIONALLY_EXCLUDED_PATHS",
    "SET_STATE_MUTATING_METHODS",
    "S_CATALOG_JSON_PATH",
    "S_CATALOG_SCHEMA_VERSION",
    "S_SESSION_ENV_PATH",
    "S_SESSION_HEADER_NAME",
    "fbAgentLanePermitsRoute",
    "fdictBuildCatalogJson",
    "fdictLookupAction",
    "ffnAgentAction",
]


S_SESSION_ENV_PATH = "/tmp/vaibify-session.env"
S_CATALOG_JSON_PATH = "/tmp/vaibify-action-catalog.json"
S_SESSION_HEADER_NAME = "X-Vaibify-Session"
S_CATALOG_SCHEMA_VERSION = "1.0"


def ffnAgentAction(sName):
    """Attach the agent-action name to an HTTP route handler.

    Usage::

        @ffnAgentAction("run-step")
        @app.post("/api/steps/{sContainerId}/{iStepIndex}/run-tests")
        async def fnHandler(...): ...

    The decorator is metadata only — it does not alter the handler's
    behavior. Server-side enforcement of ``bAgentSafe`` lives in
    :func:`fbAgentLanePermitsRoute`, consulted by
    ``serverMiddleware.SessionTokenMiddleware`` on every agent-lane
    request. The invariant test
    ``tests/testArchitecturalInvariants.py::testAgentActionRegistered``
    walks the FastAPI route registry and verifies that every
    state-mutating route either has this marker or is explicitly
    excluded via :data:`SET_INTENTIONALLY_EXCLUDED_PATHS`.
    """
    def _ffnDecorator(fn):
        fn._sAgentActionName = sName
        return fn
    return _ffnDecorator


LIST_AGENT_ACTIONS = [
    # ---- Execution (WebSocket except kill + acknowledge) ----
    # Remote-data gate (all run actions): a run covering a step whose
    # listRemoteData files already exist on disk is answered with
    # runRefused sReason=remoteDataOverwrite. Relay the question to
    # the researcher; only after their yes re-issue with
    # --confirm-remote-overwrite (bConfirmRemoteOverwrite=true).
    {"sName": "run-all", "sCategory": "execution",
     "sMethod": "WS", "sPath": "runAll",
     "bAgentSafe": True,
     "sDescription": "Run every enabled step in the active workflow in "
                     "order; disabled steps are skipped, not run. Each "
                     "step runs its data, then plots, then tests, so "
                     "do not follow this with run-all-tests. "
                     "Refused with sReason=remoteDataOverwrite when a "
                     "covered step would re-pull remote data over the "
                     "canonical copy — ask the researcher, then retry "
                     "with --confirm-remote-overwrite."},
    {"sName": "force-run-all", "sCategory": "execution",
     "sMethod": "WS", "sPath": "forceRunAll",
     "bAgentSafe": True,
     "sDescription": "Run every enabled step unconditionally, ignoring "
                     "cache; disabled steps are still skipped. Subject "
                     "to the same remote-data overwrite gate as run-all."},
    {"sName": "run-from-step", "sCategory": "execution",
     "sMethod": "WS", "sPath": "runFrom",
     "bAgentSafe": True,
     "sDescription": "Run from the given step to the end. "
                     "Args: {iStartStep: int} or {sStartStepLabel: 'A09'}. "
                     "CLI accepts labels directly: run-from-step A09. "
                     "Subject to the remote-data overwrite gate."},
    {"sName": "run-selected-steps", "sCategory": "execution",
     "sMethod": "WS", "sPath": "runSelected",
     "bAgentSafe": True,
     "sDescription": "Run the listed steps in order. "
                     "Args: {listStepIndices: [int, ...]} or "
                     "{listStepLabels: ['A09', ...]}; both may be combined. "
                     "CLI accepts labels as positionals: "
                     "run-selected-steps A09 A10 A11. "
                     "Subject to the remote-data overwrite gate."},
    {"sName": "run-step", "sCategory": "execution",
     "sMethod": "WS", "sPath": "runSelected",
     "bAgentSafe": True,
     "sDescription": "Run a single step by label (A09 / I01) or 0-based "
                     "index. Alias for run-selected-steps with one entry. "
                     "Subject to the remote-data overwrite gate."},
    {"sName": "run-data-only", "sCategory": "execution",
     "sMethod": "WS", "sPath": "runSelected",
     "bAgentSafe": True,
     "sDescription": "Run one step's data commands, then its tests "
                     "(plots are skipped). Args: step label or 0-based "
                     "index. Payload: sRunMode=dataOnly."},
    {"sName": "run-plots-only", "sCategory": "execution",
     "sMethod": "WS", "sPath": "runSelected",
     "bAgentSafe": True,
     "sDescription": "Run only the plot commands for one step (skip "
                     "data and tests). Args: step label or 0-based "
                     "index. Payload: sRunMode=plotsOnly."},
    {"sName": "verify-only", "sCategory": "execution",
     "sMethod": "WS", "sPath": "verify",
     "bAgentSafe": True,
     "sDescription": "Check outputs without executing step commands."},
    {"sName": "run-all-tests", "sCategory": "execution",
     "sMethod": "WS", "sPath": "runAllTests",
     "bAgentSafe": True,
     "sDescription": "Execute integrity, qualitative, and "
                     "quantitative tests for every step."},
    {"sName": "kill-pipeline", "sCategory": "execution",
     "sMethod": "POST", "sPath": "/api/pipeline/{sContainerId}/kill",
     "bAgentSafe": False,
     "sDescription": "Stop a running pipeline. User-only because "
                     "aborting work is a researcher decision."},
    {"sName": "acknowledge-step", "sCategory": "execution",
     "sMethod": "POST",
     "sPath": "/api/pipeline/{sContainerId}/acknowledge-step/{iStepIndex}",
     "bAgentSafe": True,
     "sDescription": "Update mtime baseline after confirming a step's "
                     "outputs look right."},
    # ---- Verification / judgment ----
    {"sName": "run-unit-tests", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/steps/{sContainerId}/{iStepIndex}/run-tests",
     "bAgentSafe": True,
     "sDescription": "Run all test categories for one step."},
    {"sName": "run-test-category", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/steps/{sContainerId}/{iStepIndex}/run-test-category",
     "bAgentSafe": True,
     "sDescription": "Run a single test suite. "
                     "Args: {sCategory: 'integrity'|'qualitative'|'quantitative'}."},
    {"sName": "save-and-run-test", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/steps/{sContainerId}/{iStepIndex}/save-and-run-test",
     "bAgentSafe": True,
     "sDescription": "Write a test file and execute it. "
                     "Args: {sFilePath, sContent}."},
    {"sName": "generate-tests-deterministic",
     "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/steps/{sContainerId}/{iStepIndex}"
              "/generate-test-deterministic",
     "bAgentSafe": True,
     "sDescription": "Generate test files by INTROSPECTING the step's "
                     "declared output data files — columns, JSON keys, "
                     "array names, shapes, values. Args: "
                     "{sCategory: 'integrity'|'qualitative'|"
                     "'quantitative'}, or omit sCategory for all "
                     "three. Prefer this over hand-writing a test: it "
                     "pins what is actually in the data. Never reaches "
                     "an LLM and never overwrites an edited test file "
                     "— it answers bNeedsOverwriteConfirm with the "
                     "paths, which you bring back to the researcher."},
    {"sName": "generate-tests", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/steps/{sContainerId}/{iStepIndex}/generate-test",
     "bAgentSafe": False,
     "sDescription": "Have vaibify generate test boilerplate for the "
                     "step. User-only because the researcher should "
                     "review AI-generated test content."},
    {"sName": "delete-generated-tests", "sCategory": "verification",
     "sMethod": "DELETE",
     "sPath": "/api/steps/{sContainerId}/{iStepIndex}/generated-test",
     "bAgentSafe": False,
     "sDescription": "Remove an auto-generated test suite. "
                     "User-only: destructive."},
    {"sName": "delete-unused-test-files", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/steps/{sContainerId}/{iStepIndex}"
              "/delete-unused-test-files",
     "bAgentSafe": False,
     "sDescription": "Delete test files in the step's tests folder that "
                     "no test command names, each with its unclaimed "
                     "standards file. Args: {listTestFileNames}. "
                     "User-only: destructive, like deleting generated "
                     "tests."},
    {"sName": "declare-test-category-not-applicable",
     "sCategory": "verification", "sMethod": "POST",
     "sPath": "/api/steps/{sContainerId}/{iStepIndex}"
              "/test-category-not-applicable",
     "bAgentSafe": False,
     "sDescription": "State why a test category has no tests on a step "
                     "that must answer it. Args: {sCategory: "
                     "'integrity'|'qualitative'|'quantitative', sReason}. "
                     "Saved in the Project file and published. "
                     "User-only: the reason is the researcher's to give."},
    {"sName": "withdraw-test-category-not-applicable",
     "sCategory": "verification", "sMethod": "POST",
     "sPath": "/api/steps/{sContainerId}/{iStepIndex}"
              "/test-category-not-applicable/withdraw",
     "bAgentSafe": False,
     "sDescription": "Withdraw a test category's stated reason; the "
                     "category then has no answer. Args: {sCategory}. "
                     "User-only: the reason is the researcher's."},
    {"sName": "move-test-command-into-category",
     "sCategory": "verification", "sMethod": "POST",
     "sPath": "/api/steps/{sContainerId}/{iStepIndex}/move-test-command",
     "bAgentSafe": True,
     "sDescription": "Declare a test command the step already runs "
                     "outside the three categories as the test of the "
                     "category its file is named for (test_<category>"
                     "*.py in the step's tests folder). Args: "
                     "{sCategory, sCommand}, the command verbatim. No "
                     "new command text is accepted."},
    {"sName": "accept-plots-as-standard", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/steps/{sContainerId}/{iStepIndex}/standardize-plots",
     "bAgentSafe": False,
     "sDescription": "Promote the step's current plots to the "
                     "reference standards. User-only: requires "
                     "researcher judgment about scientific correctness."},
    {"sName": "compare-plot", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/steps/{sContainerId}/{iStepIndex}/compare-plot",
     "bAgentSafe": True,
     "sDescription": "Prepare a plot/standard diff payload for one "
                     "figure. Read-only; returns data."},
    # ---- Workflow editing ----
    # bAgentSafe=True reverses the sibling policy on create-project and
    # init-project-repo, deliberately. Refusing adoption grants
    # nothing: an agent can already run `git init` and write
    # project.json with the shell, and that is exactly what it does
    # when refused -- producing a directory the dashboard never hears
    # about, which is the defect this action exists to end. The choice
    # is between the agent doing this correctly and the agent doing it
    # badly, not between doing it and not. It also reaches nothing
    # outside the workspace the agent already writes to, and it cannot
    # open the project, so the researcher still decides what to work
    # in.
    {"sName": "adopt-directory-as-project", "sCategory": "workflow",
     "sMethod": "POST",
     "sPath": "/api/workflows/{sContainerId}/adopt-directory",
     "bAgentSafe": True,
     "sDescription": "Turn an EXISTING workspace directory into a "
                     "tracked Project in one step. Args: {sDirectory, "
                     "sProjectName, sFileName (optional, derived from "
                     "sProjectName)}. Makes the directory a git repo "
                     "if it is not one, commits once if it has no "
                     "commits, writes a project.json naming itself, "
                     "and tracks the repo so the dashboard offers it. "
                     "Idempotent: reports saStagesPerformed and "
                     "saStagesAlreadySatisfied, and never overwrites "
                     "an existing project file. Never creates the "
                     "directory and never rewrites git history. Ask "
                     "the researcher to open the project from the "
                     "Project field afterwards; this cannot open it."},
    {"sName": "create-project", "sCategory": "workflow",
     "sMethod": "POST",
     "sPath": "/api/workflows/{sContainerId}/request-creation",
     "bAgentSafe": True,
     "sDescription": "Ask the researcher to create a new Project. "
                     "Creating a project.json is a researcher-only "
                     "structural decision, so this never creates one "
                     "directly: it opens the New Project dialog in "
                     "the researcher's browser (within ~5 s), "
                     "prefilled from the optional args "
                     "{sWorkflowName, sRepoDirectory}. The "
                     "researcher reviews and confirms there; once "
                     "the project exists, populate it with "
                     "create-step."},
    {"sName": "rename-project", "sCategory": "workflow",
     "sMethod": "POST",
     "sPath": "/api/workflows/{sContainerId}/rename",
     "bAgentSafe": False,
     "sDescription": "Researcher-only: rename a project. Args: "
                     "{sWorkflowPath, sNewName, bDryRun}; bDryRun "
                     "defaults to true and returns the PROOF "
                     "requirements and labels the new bytes would "
                     "invalidate. An agent asks the researcher to "
                     "rename from the Project hub's menu, or on the "
                     "host with `vaibify do rename-project`."},
    {"sName": "create-step", "sCategory": "workflow",
     "sMethod": "POST",
     "sPath": "/api/steps/{sContainerId}/create",
     "bAgentSafe": True,
     "sDescription": "Append a new step to the active workflow. "
                     "Args: the step's fields. bPlotOnly defaults to "
                     "false; true skips the data commands on every "
                     "run. bNoInputData=true declares no raw input."},
    {"sName": "insert-step", "sCategory": "workflow",
     "sMethod": "POST",
     "sPath": "/api/steps/{sContainerId}/insert/{iPosition}",
     "bAgentSafe": True,
     "sDescription": "Insert a new step at the given 0-based "
                     "position. Args: as create-step."},
    {"sName": "align-step-directories", "sCategory": "workflow",
     "sMethod": "POST",
     "sPath": "/api/steps/{sContainerId}/align-directories",
     "bAgentSafe": True,
     "sDescription": "Migrate every step whose directory does not "
                     "match slug(name) to the name<->directory "
                     "contract, running the full rename cascade "
                     "(git mv, marker, manifest, path rewrites) per "
                     "step with names unchanged. Steps whose names "
                     "contain forbidden characters are reported "
                     "skipped — rename those first. Refused 409 "
                     "while a pipeline action is running."},
    {"sName": "rename-step", "sCategory": "workflow",
     "sMethod": "POST",
     "sPath": "/api/steps/{sContainerId}/{iStepIndex}/rename",
     "bAgentSafe": True,
     "sDescription": "Rename a step and cascade the rename through "
                     "its directory (git mv), verification marker, "
                     "manifest paths, and every declared path. Args: "
                     "{sNewName, bDryRun}. Call with bDryRun=true "
                     "first — it returns the change-set and script "
                     "warnings without touching anything; apply with "
                     "bDryRun=false. Refused 409 while a pipeline "
                     "action is running."},
    {"sName": "update-step", "sCategory": "workflow",
     "sMethod": "PUT",
     "sPath": "/api/steps/{sContainerId}/{iStepIndex}",
     "bAgentSafe": True,
     "sDescription": "Edit properties of an existing step. "
                     "Args: a partial step object limited to "
                     "definition fields (descriptions, commands, "
                     "file lists, dependencies, dictTests, bPlotOnly, "
                     "bNoInputData, wall-clock budget); any other field, "
                     "including dictVerification, the researcher's "
                     "sign-off, is "
                     "refused 403 by name. Edits that would "
                     "empty saTestCommands, saOutputDataFiles, or "
                     "saInputDataFiles on a step that currently has "
                     "them require an explicit bConfirmDestructive="
                     "true flag in the body. Removing one input file "
                     "goes through this action (send the remaining "
                     "saInputDataFiles list)."},
    {"sName": "add-input-data-file", "sCategory": "workflow",
     "sMethod": "POST",
     "sPath": "/api/steps/{sContainerId}/{iStepIndex}/input-data",
     "bAgentSafe": True,
     "sDescription": "Declare one raw input data file on a step "
                     "(shown in its Input Data block and watched for "
                     "modification). Args: {sPath} repo-relative; "
                     "step products are rejected — those stay "
                     "{step:<sStepId>.<stem>} tokens in commands."},
    {"sName": "declare-no-input-data", "sCategory": "workflow",
     "sMethod": "POST",
     "sPath": "/api/steps/{sContainerId}/declare-no-input-data",
     "bAgentSafe": True,
     "sDescription": "Set bNoInputData=true on every step that has "
                     "no input files listed and no declaration yet. "
                     "A step reaches Level 1 only when it lists "
                     "inputs or carries this declaration."},
    {"sName": "delete-step", "sCategory": "workflow",
     "sMethod": "DELETE",
     "sPath": "/api/steps/{sContainerId}/{iStepIndex}",
     "bAgentSafe": False,
     "sDescription": "Remove a step from the workflow. User-only: "
                     "destructive to intent and invalidates downstream."},
    {"sName": "reorder-steps", "sCategory": "workflow",
     "sMethod": "POST",
     "sPath": "/api/steps/{sContainerId}/reorder",
     "bAgentSafe": False,
     "sDescription": "Move a step to a new position. User-only: "
                     "changes pipeline semantics."},
    # ---- Sync / git / external ----
    {"sName": "commit-canonical", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/git/{sContainerId}/commit-canonical",
     "bAgentSafe": True,
     "sDescription": "Stage and commit the vaibify canonical "
                     "state (project.json, markers). "
                     "Args: {sCommitMessage} optional."},
    {"sName": "untrack-ai-declaration", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/git/{sContainerId}/untrack-ai-declaration",
     "bAgentSafe": False,
     "sDescription": "Remove the AI declaration file from git "
                     "tracking (the file stays on disk) and commit "
                     "the removal. Args: {sPath} required — must be "
                     "a step's declared declaration file. User-only: "
                     "withdrawing the declaration from the published "
                     "record is the researcher's call."},
    {"sName": "init-project-repo", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/repos/{sContainerId}/init",
     "bAgentSafe": False,
     "sDescription": "Initialize a /workspace/<sDirectory> as a git "
                     "repository so it can host vaibify workflows. "
                     "Args: {sDirectory: str, bCreateIfMissing: bool}. "
                     "Creates an empty initial commit so downstream "
                     "diff/marker logic has a parent. 409 if the "
                     "target is already a git repo. Demoted to "
                     "bAgentSafe=False: creating a project repo is a "
                     "structural decision the researcher should make "
                     "explicitly, not one the agent should improvise "
                     "in response to ambiguous instructions."},
    {"sName": "fetch-project-repo", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/git/{sContainerId}/fetch-project-repo",
     "bAgentSafe": True,
     "sDescription": "Fetch origin in the project repo and report "
                     "iBehind/iAhead so the dashboard can show drift "
                     "against origin/<branch>. Cached for 30s; pass "
                     "{bForce: true} to bypass. Does not modify the "
                     "working tree."},
    {"sName": "refresh-remotes", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/git/{sContainerId}/refresh-remotes",
     "bAgentSafe": True,
     "sDescription": "Fetch origin and return HEAD and upstream shas, "
                     "committer dates, and ahead/behind counts so the "
                     "dashboard reconciles with GitHub in one round "
                     "trip. Args: {bForce: bool, default true} to "
                     "bypass the 30s fetch cache. Agent-safe: only "
                     "remote-tracking refs change; the working tree "
                     "is untouched."},
    {"sName": "reconcile-remote-state", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/git/{sContainerId}/reconcile-remote-state",
     "bAgentSafe": True,
     "sDescription": "Run this after ANY push that did not go "
                     "through vaibify — a plain 'git push' in the "
                     "terminal, or a push from a script. Fetches "
                     "origin, re-runs the GitHub content verify the "
                     "Published (L2) cells read, records what the "
                     "verify proved, and repaints the dashboard. "
                     "Without it the researcher's screen keeps "
                     "showing the pre-push state. No args. "
                     "Agent-safe: read-side plus bookkeeping — the "
                     "working tree is untouched."},
    {"sName": "pull-project-repo", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/git/{sContainerId}/pull-project-repo",
     "bAgentSafe": True,
     "sDescription": "Fast-forward the project repo to origin. "
                     "Refuses on a dirty working tree, returning a "
                     "structured sRefusal so the dashboard can guide "
                     "the user. No args."},
    {"sName": "merge-upstream", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/git/{sContainerId}/merge-upstream",
     "bAgentSafe": False,
     "sDescription": "Merge the tracked upstream branch into the "
                     "checked-out one, after confirming the merge is "
                     "clean. Refuses a dirty tree and refuses a "
                     "conflicting merge rather than leaving conflict "
                     "markers behind. User-only: it writes a merge "
                     "commit into the researcher's history, which is "
                     "their call to make, not an agent's. No args."},
    {"sName": "push-to-github", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/github/{sContainerId}/push",
     "bAgentSafe": True,
     "sDescription": "Stage, commit, and push specific output files to "
                     "the GitHub mirror (the Level-2 publication flow). "
                     "REQUIRES a listFilePaths body field — pass it as a "
                     "JSON list, e.g. "
                     "listFilePaths='[\"Step/out.csv\",\"Plot/fig.pdf\"]'; "
                     "optional sCommitMessage, sTargetDirectory. Verifies "
                     "the token owner matches the remote before pushing. "
                     "This is NOT a general 'git push' of existing "
                     "commits — to push code/commits, push the branch "
                     "directly, then ALWAYS follow with "
                     "reconcile-remote-state: a push vaibify did not "
                     "make leaves the dashboard showing the pre-push "
                     "state until something reconciles it."},
    {"sName": "add-file-to-github", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/github/{sContainerId}/add-file",
     "bAgentSafe": True,
     "sDescription": "Commit a single data file to GitHub and push."},
    {"sName": "set-git-identity", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/github/{sContainerId}/identity",
     "bAgentSafe": True,
     "sDescription": "Set git user.name and user.email inside the "
                     "project repo so commits can attribute. Args: "
                     "{sName, sEmail}. Local to the project repo "
                     "only; does not touch global git config."},
    {"sName": "push-to-overleaf", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/overleaf/{sContainerId}/push",
     "bAgentSafe": False,
     "sDescription": "Push plots or tables to the Overleaf project. "
                     "User-only: externally visible."},
    {"sName": "refresh-overleaf-mirror", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/overleaf/{sContainerId}/mirror/refresh",
     "bAgentSafe": True,
     "sDescription": "Fetch the current Overleaf project state into "
                     "the local mirror. Read-side."},
    {"sName": "pull-manuscript", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/overleaf/{sContainerId}/pull-manuscript",
     "bAgentSafe": True,
     "sDescription": "Pull the Overleaf manuscript sources (.tex/"
                     ".bib/.bbl) into <repo>/.vaibify/manuscript/ "
                     "for in-container reading (the read-manuscript "
                     "skill). Read-side: never dirties the repo."},
    {"sName": "delete-overleaf-mirror", "sCategory": "sync",
     "sMethod": "DELETE",
     "sPath": "/api/overleaf/{sContainerId}/mirror",
     "bAgentSafe": False,
     "sDescription": "Remove the cached Overleaf mirror. User-only: "
                     "destructive."},
    {"sName": "publish-to-zenodo", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/zenodo/{sContainerId}/archive",
     "bAgentSafe": False,
     "sDescription": "Archive outputs to Zenodo. User-only: a Zenodo "
                     "DOI is a public research artifact."},
    {"sName": "archive-zenodo-completion", "sCategory": "sync",
     "sMethod": "POST", "bAgentSafe": False,
     "sPath": "/api/zenodo/{sContainerId}/archive-completion",
     "sDescription": "Archive the completion version recording that Level "
                     "2 holds. User-only: it mints a public DOI."},
    {"sName": "set-zenodo-metadata", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/zenodo/{sContainerId}/metadata",
     "bAgentSafe": False,
     "sDescription": "Set Zenodo title, creators, license, keywords. "
                     "User-only: researcher authorship / licensing."},
    {"sName": "declare-zenodo-record", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/zenodo/{sContainerId}/records",
     "bAgentSafe": True,
     "sDescription": "Declare an additional Zenodo record the "
                     "archive checks should consult (e.g. a software "
                     "deposit made by Zenodo's GitHub integration). "
                     "Args: {sRecordId: '123456'} or {sDoi: "
                     "'10.5281/zenodo.123456'}. Declaring cannot fake "
                     "agreement — files still have to hash-match."},
    {"sName": "remove-zenodo-record", "sCategory": "sync",
     "sMethod": "DELETE",
     "sPath": "/api/zenodo/{sContainerId}/records/{sRecordId}",
     "bAgentSafe": True,
     "sDescription": "Stop consulting a previously declared Zenodo "
                     "record. Only declared records are removable; "
                     "the primary record belongs to the archive "
                     "flow."},
    {"sName": "verify-remote", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/sync/{sContainerId}/{sService}/verify",
     "bAgentSafe": True,
     "sDescription": "Verify the workflow manifest against one remote "
                     "(github, overleaf, zenodo, or arxiv). Returns "
                     "iMatching, iTotalFiles, listDiverged. Path: "
                     "sService is the remote name."},
    {"sName": "configure-arxiv", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/sync/{sContainerId}/arxiv/configure",
     "bAgentSafe": True,
     "sDescription": "Set or clear the arXiv ID used to verify figures "
                     "against the published e-print tarball. Args: "
                     "{sArxivId: '2401.12345'} to set, "
                     "{bRemove: true} to stop tracking. Optional: "
                     "{dictPathMap: {sLocalRelPath: sTarballPath}} for "
                     "renames. Auto-runs verify on success."},
    {"sName": "verify-manifest", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/manifest/verify",
     "bAgentSafe": True,
     "sDescription": "Recompute SHA-256 hashes for every file in "
                     "MANIFEST.sha256 and report mismatches. Returns "
                     "iTotal, iMatching, listMismatches."},
    {"sName": "resolve-commands", "sCategory": "workflow",
     "sMethod": "GET",
     "sPath": "/api/steps/{sContainerId}/resolve-commands",
     "bAgentSafe": True,
     "sDescription": "Dry-run the workflow (the graph's `make -n`): "
                     "substitute every step command against the live "
                     "workflow WITHOUT running anything. Returns per "
                     "command the original text, the fully resolved "
                     "text, and any residual cross-step tokens that "
                     "failed to resolve, plus listWarnings from "
                     "reference validation (including the deprecation "
                     "nudge for the positional {StepNN.stem} form). Use "
                     "this to verify a rewire before running a step."},
    # ---- PROOF ladder readiness ----
    {"sName": "report-l1-blockers", "sCategory": "verification",
     "sMethod": "GET",
     "sPath": "/api/workflow/{sContainerId}/level2/readiness",
     "bAgentSafe": True,
     "sDescription": "Return what is blocking Level 1, per step, with "
                     "the plain-English remediation hint the dashboard "
                     "shows the researcher. Ask this instead of "
                     "inferring a reason from project.json or "
                     "state.json, and relay sRemediationHint rather "
                     "than the sCriterion identifier. "
                     "bScriptStalenessEvaluated=false means the "
                     "script-stale criterion was not evaluated, so an "
                     "empty list is not proof of nothing blocking."},
    {"sName": "check-l2-readiness", "sCategory": "verification",
     "sMethod": "GET",
     "sPath": "/api/workflow/{sContainerId}/level2/readiness",
     "bAgentSafe": True,
     "sDescription": "Return iProofLevel, the L1 blockers and the L2 "
                     "Publication gaps (dictLevel2Gaps). bAtLeastLevel2 "
                     "is the gate's verdict and a false criterion key "
                     "names one remaining criterion; bPromptRecordCurrent, "
                     "bSupervisionClean and bProjectContextFileExists are "
                     "informational and gate nothing."},
    {"sName": "report-l2-gaps", "sCategory": "verification",
     "sMethod": "GET",
     "sPath": "/api/workflow/{sContainerId}/level2/readiness",
     "bAgentSafe": True,
     "sDescription": "Prose-formatted alias of check-l2-readiness for "
                     "agent consumption: same endpoint, the CLI "
                     "translates the booleans into human-readable "
                     "remediation hints."},
    {"sName": "generate-ai-declaration-template",
     "sCategory": "workflow",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}"
              "/ai-declaration/generate-template",
     "bAgentSafe": True,
     "sDescription": "Write a starter AI_USAGE.md template to the "
                     "project repo root for the AI Declaration step "
                     "to point at. Refuses to overwrite an existing "
                     "file. Args: {sRelativePath?: str} (default "
                     "AI_USAGE.md)."},
    {"sName": "add-ai-declaration-step", "sCategory": "workflow",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}"
              "/ai-declaration/add-step",
     "bAgentSafe": True,
     "sDescription": "Append an AI Declaration step to the end of "
                     "the active workflow. 409 when a declaration "
                     "step already exists. Args: {sName?, "
                     "sDirectory?, sDeclarationFile?}; sDirectory "
                     "must be repo-relative and unique among step "
                     "directories (default AIDeclaration). The step "
                     "is interactive: only the researcher's sUser "
                     "badge can pass it. It does not create the "
                     "declaration file; see "
                     "generate-ai-declaration-template."},
    {"sName": "check-ai-declaration-file", "sCategory": "workflow",
     "sMethod": "GET",
     "sPath": "/api/workflow/{sContainerId}"
              "/ai-declaration/file-state",
     "bAgentSafe": True,
     "saQueryFields": ["sRelativePath"],
     "sDescription": "Report whether the AI Declaration file exists: "
                     "sFileState is present, absent, or unknown "
                     "(could not check; sReason says why). Query: "
                     "sRelativePath? (default: the step's file, else "
                     "AI_USAGE.md)."},
    {"sName": "attach-ai-declaration-file", "sCategory": "workflow",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}"
              "/ai-declaration/attach",
     "bAgentSafe": True,
     "sDescription": "Point the AI Declaration step at an existing "
                     "repo-relative file. 409 when the file is absent, "
                     "503 when its existence could not be checked. "
                     "Attaching a different file withdraws the "
                     "researcher's sign-off (bSignOffWithdrawn). "
                     "Args: {sRelativePath: str}."},
    {"sName": "check-l3-readiness", "sCategory": "verification",
     "sMethod": "GET",
     "sPath": "/api/workflow/{sContainerId}/level3/readiness",
     "bAgentSafe": True,
     "sDescription": "Return per-criterion pass/fail for the L3 "
                     "Reproducibility readiness check (manifest "
                     "complete and matching the files, lockfile, "
                     "environment snapshot, Dockerfile pin, "
                     "reproduce.sh, determinism answered, binaries "
                     "declared or waived) and bL3AttestationCurrent."},
    {"sName": "audit-determinism", "sCategory": "verification",
     "sMethod": "GET",
     "sPath": "/api/workflow/{sContainerId}/level3/readiness",
     "bAgentSafe": True,
     "sDescription": "Read-only diagnostic view of the determinism row "
                     "of the L3 readiness card. Returns the same JSON "
                     "as check-l3-readiness; read bDeterminismDeclared "
                     "for the verdict and listDeterminismIssues for "
                     "what produced it (the repeatability question not "
                     "yet answered, and any step flagged "
                     "bUnseededRandomnessWarning). A project with no "
                     "RNG still answers the question: the gate asks "
                     "what the researcher chooses, not what the "
                     "scripts happen to do. Does not modify the "
                     "workflow or the project repo."},
    {"sName": "generate-l3-envelope", "sCategory": "verification",
     "sMethod": "GET",
     "sPath": "/api/workflow/{sContainerId}/level3/readiness",
     "bAgentSafe": True,
     "sDescription": "Read-only diagnostic view that surfaces which "
                     "envelope artifacts (MANIFEST.sha256, "
                     "requirements.lock, .vaibify/environment.json) are "
                     "missing or stale. Returns the same JSON as "
                     "check-l3-readiness. To actually rewrite the "
                     "artifacts, use regenerate-envelope; the envelope "
                     "also regenerates automatically when a "
                     "verification transition leaves the workflow at "
                     "Level 1 or higher."},
    {"sName": "regenerate-envelope", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/level3/envelope",
     "bAgentSafe": True,
     "sDescription": "Rewrite the reproducibility envelope now: "
                     "MANIFEST.sha256, requirements.lock, and "
                     ".vaibify/environment.json. Tier failures are "
                     "isolated and logged; the response carries the "
                     "fresh L3 readiness gaps so the caller sees what "
                     "the regeneration achieved."},
    {"sName": "list-committed-file-differences",
     "sCategory": "verification",
     "sMethod": "GET",
     "sPath": "/api/workflow/{sContainerId}/committed-file-differences",
     "bAgentSafe": True,
     "sDescription": "List the files MANIFEST.sha256 pins (as committed "
                     "at HEAD, plus the manifest) whose working copy "
                     "differs from the last commit, with whose manifest "
                     "it is. Changes nothing."},
    # User-only: it discards the container's changes to those files.
    {"sName": "restore-committed-files", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/restore-committed-files",
     "bAgentSafe": False,
     "sDescription": "Inside a container only, write the last commit's "
                     "version of every pinned file that differs from "
                     "it, so the manifest describes the files again. "
                     "Discards the container's changes to those files; "
                     "a project on this machine is refused."},
    {"sName": "verify-dependency-lock", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/dependencies/verify",
     "bAgentSafe": True,
     "sDescription": "Structural check of requirements.lock: every "
                     "dependency pinned by exact version with SHA-256 "
                     "hashes. Returns listProblems (empty = clean); "
                     "format-only — actual install verification is "
                     "pip install --require-hashes."},
    {"sName": "scan-determinism", "sCategory": "verification",
     "sMethod": "GET",
     "sPath": "/api/workflow/{sContainerId}/determinism/scan",
     "bAgentSafe": True,
     "sDescription": "Scan every step script for determinism "
                     "ANTI-PATTERNS: clock-derived seeds, os.urandom, "
                     "/dev/urandom, the secrets module, and torch "
                     "non-determinism opt-outs. Returns {listIssues, "
                     "listScanned, listUnreadable, sScopeNote}. "
                     "Read-only. An empty listIssues means none of "
                     "those patterns were found -- it is NOT proof "
                     "the workflow is deterministic and does not "
                     "discharge the declaration, which is the "
                     "researcher's assertion. Report it that way; "
                     "listUnreadable names scripts that could not be "
                     "read, which is not the same as clean."},
    {"sName": "delete-determinism", "sCategory": "verification",
     "sMethod": "DELETE",
     "sPath": "/api/workflow/{sContainerId}/determinism",
     "bAgentSafe": False,
     "sDescription": "Clear the workflow's declared determinism rules "
                     "(stored in project.json). The declare endpoint "
                     "only merges keys, so this is the one way to "
                     "retract a mistaken declaration; the researcher "
                     "then re-declares what still applies."},
    {"sName": "generate-reproduce-script", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/level3/reproduce-script",
     "bAgentSafe": True,
     "sDescription": "Render reproduce.sh from the active workflow + "
                     "environment.json and write it to the project repo "
                     "root. Idempotent; safe to invoke whenever the "
                     "readiness card flags the script as absent or "
                     "out of date."},
    {"sName": "copy-image-dockerfile", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/level3/dockerfile",
     "bAgentSafe": False,
     "sDescription": "Compose the container image's build chain (the "
                     "base Dockerfile plus each enabled feature "
                     "overlay, in order) into one multi-stage "
                     "Dockerfile at the project repo root, then re-pin "
                     "the manifest. Refuses to overwrite a Dockerfile "
                     "vaibify did not generate. USER-ONLY twice over: "
                     "it reads the researcher's registry and "
                     "vaibify.yml, which are HOST files outside the "
                     "workspace volume, and the handler rejects the "
                     "agent lane itself."},
    {"sName": "view-l3-attestation", "sCategory": "verification",
     "sMethod": "GET",
     "sPath": "/api/workflow/{sContainerId}/level3/attestation",
     "bAgentSafe": True,
     "sDescription": "Return the current L3 attestation file plus "
                     "the full history of attempts so the agent can "
                     "report pass/fail status and timing without "
                     "triggering a new rebuild."},
    {"sName": "pin-base-image-digest", "sCategory": "workflow",
     "sMethod": "GET",
     "sPath": "/api/workflow/{sContainerId}/level3/readiness",
     "bAgentSafe": False,
     "sDescription": "Read-only diagnostic view that exposes the "
                     "Dockerfile pinning gap (which FROM line lacks an "
                     "@sha256: digest). User-only because the actual "
                     "Dockerfile rewrite is a researcher decision and "
                     "must not be done autonomously. The agent reports "
                     "the gap; the human edits the file."},
    {"sName": "verify-l3-reproducibility", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/level3/verify",
     "bAgentSafe": False,
     "sDescription": "Re-run the workflow in a throwaway container "
                     "from the pinned image, grade every output, and "
                     "write .vaibify/l3_attestation.json. User-only: "
                     "it is the only L3 promotion path."},
    {"sName": "declare-standalone-binaries", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/binaries/declare",
     "bAgentSafe": False,
     "sDescription": "Set the workflow's binary-declaration state: "
                     "either {bNoStandaloneBinaries: true, "
                     "listDeclaredBinaries: []} (waiver) or "
                     "{bNoStandaloneBinaries: false, "
                     "listDeclaredBinaries: [{sBinaryPath, sPurpose, "
                     "sExpectedVersion}, ...]} (declaration). "
                     "User-only because misdeclaration produces a "
                     "falsely-passing L3 attestation."},
    {"sName": "declare-determinism", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/determinism/declare",
     "bAgentSafe": False,
     "sDescription": "Record the researcher's answer to the one "
                     "determinism question: how much speed vaibify "
                     "should trade for repeatable files (answering is "
                     "the criterion, not any particular answer). Args: "
                     "{sRepeatabilityAnswer: speed|across}, or null to "
                     "withdraw it. The route records the newest "
                     "execution profile for the answer "
                     "(sExecutionProfile); a caller never names one. "
                     "Changing the answer retires the current Level 3 "
                     "attestation. User-only: this is a choice about "
                     "the researcher's own work and an agent must not "
                     "make it on their behalf."},
    {"sName": "rescan-dependencies", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/dependencies/rescan",
     "bAgentSafe": True,
     "sDescription": "Scan every step's scripts again for reads of "
                     "other steps' declared outputs. Read-only; clears "
                     "a 'dependency scan not current' Level 1 state."},
    {"sName": "dismiss-dependency-finding", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/steps/{sContainerId}/{iStepIndex}/dependencies/"
              "dismiss",
     "bAgentSafe": False,
     "sDescription": "Record that the researcher reviewed a scan-found "
                     "cross-step read and it is not a dependency. Args: "
                     "{sScannedPath, sUpstreamStepId}. Bound to the "
                     "script's hash, so a changed script asks again. "
                     "User-only: the review is the researcher's."},
    {"sName": "answer-environment-archive", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/environment-archive/answer",
     "bAgentSafe": False,
     "sDescription": "Record the researcher's answer to the "
                     "environment-archive question. Args: {sAnswer: "
                     "archived|referenced|declined}, plus sVersionDoi "
                     "when the answer is 'referenced'. Answering is "
                     "the Level 2 criterion and 'declined' passes; "
                     "whether an archive EXISTS is a separate Level 3 "
                     "criterion that never reads this answer. "
                     "User-only: declining forfeits a preservation "
                     "opportunity that a prune or a rebuild can close "
                     "for good, and only the researcher may make that "
                     "trade."},
    {"sName": "deposit-environment-archive", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/environment-archive/deposit",
     "bAgentSafe": False,
     "sDescription": "Save the container image the envelope pins, "
                     "upload it to Zenodo and publish it, then record "
                     "the version DOI and tarball hash in "
                     ".vaibify/environment.json. Args: {sChoice: "
                     "new-version|new-record-permanent|"
                     "new-record-sandbox}, one of the choices the "
                     "poll's dictDepositPlan offers; it names the "
                     "Zenodo and whether the earlier record is "
                     "continued, and is never defaulted. Runs as durable "
                     "background work and reports progress; poll "
                     "check-l3-readiness for the outcome. User-only, "
                     "and this one is a security decision rather than "
                     "a preference: publishing to Zenodo under the "
                     "researcher's credentials is outward-facing and "
                     "irreversible, so a compromised container agent "
                     "must not be able to trigger it."},
    {"sName": "stop-environment-archive-deposit",
     "sCategory": "verification", "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/environment-archive/"
              "deposit/stop",
     "bAgentSafe": False,
     "sDescription": "Ask the running environment-archive deposit to "
                     "stop at its next checkpoint; the Zenodo draft is "
                     "discarded and nothing is published. Refused (409) "
                     "once the publish has begun. User-only, like the "
                     "deposit it stops."},
    {"sName": "reconcile-promotion", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/promotions/"
              "{sPromotionId}/reconcile",
     "bAgentSafe": False,
     "sDescription": "Ask Zenodo what really happened to an "
                     "interrupted promotion and report one of seven "
                     "outcomes, with only the actions that outcome "
                     "licenses. A 404 is an answer ('gone'); an "
                     "unreadable Zenodo is not ('unknown'), and keeps "
                     "the record. User-only, and a security decision rather than a preference: it acts on a live deposit in a public archive under the researcher's production credential."},
    {"sName": "resume-promotion", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/promotions/"
              "{sPromotionId}/resume",
     "bAgentSafe": False,
     "sDescription": "Publish a promotion's draft that already holds "
                     "every intended file -- an upload that finished "
                     "and a publish call that never returned. Mints "
                     "the permanent DOI. User-only, and a security decision rather than a preference: it acts on a live deposit in a public archive under the researcher's production credential."},
    {"sName": "adopt-promotion", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/promotions/"
              "{sPromotionId}/adopt",
     "bAgentSafe": False,
     "sDescription": "Record a DOI that was minted while vaibify was "
                     "not watching, into the envelope (image lane) or "
                     "the sync sidecar (project lane). Matches on the "
                     "recorded hashes, never filenames, and is "
                     "idempotent. User-only, and a security decision rather than a preference: it acts on a live deposit in a public archive under the researcher's production credential."},
    {"sName": "discard-promotion", "sCategory": "sync",
     "sMethod": "DELETE",
     "sPath": "/api/workflow/{sContainerId}/promotions/"
              "{sPromotionId}",
     "bAgentSafe": False,
     "sDescription": "Delete an interrupted promotion's unpublished "
                     "draft and forget its record. Refuses on a "
                     "published record and on one Zenodo could not be "
                     "asked about. User-only, and a security decision rather than a preference: it acts on a live deposit in a public archive under the researcher's production credential."},
    {"sName": "promote-project-deposit", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/zenodo/{sContainerId}/promote",
     "bAgentSafe": False,
     "sDescription": "Publish this project on PRODUCTION Zenodo as a "
                     "new concept, retiring the sandbox record to a "
                     "superseded note. Not a byte copy: it publishes "
                     "the current publication union, so the DOI names "
                     "the tree as it is now. User-only, and a "
                     "security decision rather than a preference: it "
                     "spends the researcher's production credential "
                     "and mints a public DOI."},
    {"sName": "start-new-zenodo-concept", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/zenodo/{sContainerId}/start-new-concept",
     "bAgentSafe": False,
     "sDescription": "Retire the recorded Zenodo deposit's "
                     "identifiers into a superseded note so the next "
                     "publish creates a FRESH concept on the declared "
                     "instance. The remedy for a project whose "
                     "recorded deposit and declared target are on "
                     "different Zenodo instances. User-only: it gives "
                     "up a version chain, which is not a judgement an "
                     "agent should make."},
    {"sName": "publish-where-the-zenodo-record-is", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/zenodo/{sContainerId}/publish-where-the-record-is",
     "bAgentSafe": False,
     "sDescription": "Set the project to publish on the Zenodo instance "
                     "that holds its recorded deposit, so the next "
                     "publish is a new version of that record. The "
                     "other remedy for a project whose recorded deposit "
                     "and declared target differ; refused (409) when "
                     "they agree. Changes project.json. User-only: it "
                     "decides where a permanent DOI is minted."},
    {"sName": "promote-environment-archive",
     "sCategory": "verification", "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/environment-archive/promote",
     "bAgentSafe": False,
     "sDescription": "Re-deposit the archived container image on "
                     "PRODUCTION Zenodo and record the new version "
                     "DOI, retiring the sandbox record to a "
                     "superseded note. Zenodo's sandbox and "
                     "production are separate systems and nothing "
                     "transfers, so this mints a NEW permanent DOI. "
                     "User-only, and a security decision rather than "
                     "a preference: it spends the researcher's "
                     "production credential and publishes in a public "
                     "archive."},
    {"sName": "declare-ai-model", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/ai-models/declare",
     "bAgentSafe": True,
     "sDescription": "Declare (or update) one AI model used on this "
                     "project for the Replay-axis provenance record. "
                     "Args: {sVendor, sModelId, sUseStartDate, "
                     "sUseEndDate (YYYY-MM-DD)}; open-weights models "
                     "additionally {bOpenWeights: true, "
                     "sWeightsSource, sWeightsRevisionHash}. Declare "
                     "only facts the researcher confirmed — never "
                     "invent date ranges or weights hashes."},
    {"sName": "remove-ai-model", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/ai-models/remove",
     "bAgentSafe": False,
     "sDescription": "Remove one declared AI model by {sVendor, "
                     "sModelId}. User-only because deleting a "
                     "declaration erases provenance and can drop the "
                     "project below Level 2."},
    {"sName": "update-ai-model", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/ai-models/update",
     "bAgentSafe": False,
     "sDescription": "Edit one declared AI model in place, found by "
                     "{sOriginalVendor, sOriginalModelId}. User-only "
                     "like removal: renaming a declaration rewrites "
                     "provenance."},
    {"sName": "declare-personal-layer", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/personal-layer/declare",
     "bAgentSafe": False,
     "sDescription": "Record the researcher's answer about their "
                     "Personal AI Configuration -- their private "
                     "host-side agent configuration. Args: {sStatus: 'none' | "
                     "'declared-private' | 'included'}; "
                     "'declared-private' may add "
                     "{dictHashCommitment}; 'included' may add "
                     "{listIncludedPaths} (repo-relative). User-only "
                     "because only the researcher can truthfully "
                     "answer for their private host configuration — "
                     "an L2 consent moment like the other "
                     "declarations."},
    {"sName": "read-project-context", "sCategory": "workflow",
     "sMethod": "GET",
     "sPath": "/api/workflow/{sContainerId}/project-context",
     "bAgentSafe": True,
     "sDescription": "Read the project context file "
                     "(.vaibify/AGENTS.md) — the researcher's "
                     "standing instructions to the agent. Returns "
                     "{bExists, sContent}."},
    {"sName": "update-project-context", "sCategory": "workflow",
     "sMethod": "PUT",
     "sPath": "/api/workflow/{sContainerId}/project-context",
     "bAgentSafe": True,
     "sDescription": "Write the project context file "
                     "(.vaibify/AGENTS.md). Args: {sContent}. Use "
                     "when the researcher asks you to draft or "
                     "update the project's standing instructions; "
                     "the file is versioned with the repository, so "
                     "commit it through the normal canonical flow."},
    {"sName": "generate-project-context-template",
     "sCategory": "workflow", "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/project-context/template",
     "bAgentSafe": True,
     "sDescription": "Write the starter project-context template to "
                     ".vaibify/AGENTS.md. Refuses (409) when a "
                     "context file already exists."},
    {"sName": "configure-prompt-record", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/prompt-record/configure",
     "bAgentSafe": False,
     "sDescription": "Enable or disable the opt-in Prompt Record "
                     "(sanitized agent transcripts captured into the "
                     "repository). Args: {bEnabled: bool}. User-only: "
                     "whether the development dialogue is recorded is "
                     "the researcher's decision."},
    {"sName": "capture-prompt-record", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/prompt-record/capture",
     "bAgentSafe": True,
     "saQueryFields": ["bAutomatic"],
     "sDescription": "Run one Prompt Record capture pass: the new "
                     "lines of agent sessions launched inside this "
                     "project's repository are sanitized "
                     "(explicit [REDACTED: …] markers) and landed at "
                     ".vaibify/promptRecord/; sessions launched "
                     "elsewhere are counted and left out. A first "
                     "pass takes minutes: past 45 s it answers "
                     "bStillRunning and lands by itself (check "
                     "view-prompt-record-status, do not retry). "
                     "Agent-safe; 409 when the record is not enabled."},
    {"sName": "view-prompt-record-status", "sCategory": "verification",
     "sMethod": "GET",
     "sPath": "/api/workflow/{sContainerId}/prompt-record/status",
     "bAgentSafe": True,
     "sDescription": "Read the Prompt Record state: capture records, "
                     "coverage intervals (gaps are unmonitored time), "
                     "hash-chain integrity, and any tampered session "
                     "files. Read-only."},
    {"sName": "list-prompt-record-sessions", "sCategory": "verification",
     "sMethod": "GET",
     "sPath": "/api/workflow/{sContainerId}/prompt-record/sessions",
     "bAgentSafe": True,
     "sDescription": "List the Prompt Record's captured sessions with "
                     "redaction counts, the hash-chain and file-tamper "
                     "checks, and coverage. Read-only."},
    {"sName": "read-prompt-record-session", "sCategory": "verification",
     "sMethod": "GET",
     "sPath": "/api/workflow/{sContainerId}/prompt-record/sessions/"
              "{sSessionFileName}",
     "bAgentSafe": True,
     "saQueryFields": ["iOffset", "iLimit"],
     "sDescription": "Read one captured session as redacted turns "
                     "(prompts, replies, tool calls). Read-only."},
    {"sName": "run-falsification", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/steps/{sContainerId}/{iStepIndex}/run-falsification",
     "bAgentSafe": True,
     "sDescription": "Mutation-test a deterministic Python step's "
                     "code against its quantitative tests "
                     "(cosmic-ray) and record the kill-rate as a "
                     "non-gating falsification attestation. "
                     "Expensive: cost is mutants times step runtime, "
                     "bounded by a 300s per-mutant timeout. Measures "
                     "the tests' fault-detection sensitivity, never "
                     "the result's accuracy. 409 when the step is "
                     "not applicable (non-Python or non-deterministic)."},
    {"sName": "view-falsification-attestation",
     "sCategory": "verification",
     "sMethod": "GET",
     "sPath": "/api/steps/{sContainerId}/{iStepIndex}/falsification",
     "bAgentSafe": True,
     "sDescription": "Return the step's falsification attestation: "
                     "live applicability, the persisted kill-rate "
                     "record, digest-keyed staleness, and any "
                     "in-flight run status. Read-only; never runs "
                     "mutation testing."},
    {"sName": "capture-binary-environment", "sCategory": "verification",
     "sMethod": "POST",
     "sPath": "/api/workflow/{sContainerId}/binaries/capture",
     "bAgentSafe": True,
     "sDescription": "Hash a declared binary and capture its --version "
                     "output, appending the result to "
                     ".vaibify/environment.json so the L3 envelope "
                     "records the binary's SHA + version."},
    # ---- Files ----
    {"sName": "pull-file", "sCategory": "files",
     "sMethod": "POST",
     "sPath": "/api/files/{sContainerId}/pull",
     "bAgentSafe": False,
     "sDescription": "Copy a file from the container to a host path the "
                     "researcher chooses. USER-ONLY: the write lands on "
                     "the researcher's own machine and the agent authors "
                     "the bytes, so an agent asks the researcher to pull "
                     "the file from the dashboard or with `vaibify pull`."},
    {"sName": "upload-file", "sCategory": "files",
     "sMethod": "POST",
     "sPath": "/api/files/{sContainerId}/upload",
     "bAgentSafe": True,
     "sDescription": "Upload a file into the container. "
                     "Args: {sFileName, sBase64Content, sDestination}."},
    # NOT agent-safe: it rewrites the git configuration of the
    # researcher's OWN repository on the host. The handler additionally
    # calls fnRejectAgentTokenLane; the catalog cannot express "writes
    # host state" on its own.
    {"sName": "set-project-git-remote", "sCategory": "registry",
     "sMethod": "POST",
     "sPath": "/api/registry/{sName}/git-remote",
     "bAgentSafe": False,
     "sDescription": "Point a project repository's origin remote at a "
                     "URL. Args: {sRemoteUrl}."},
    # NOT agent-safe: the arguments name paths on the RESEARCHER's own
    # machine, and copying from there into a container is a capability
    # the in-container agent must not hold. The handler additionally
    # calls fnRejectAgentTokenLane, because a catalog entry cannot
    # express "reads host filesystem state" on its own.
    {"sName": "seed-workspace", "sCategory": "files",
     "sMethod": "POST",
     "sPath": "/api/files/{sContainerId}/seed-workspace",
     "bAgentSafe": False,
     "sDescription": "Copy selected files from the project's own host "
                     "directory into the container workspace. "
                     "Args: {saRelativePaths}."},
    # NOT agent-safe: the streamed upload writes anywhere under the
    # researcher's workspace root, which is wider than the in-container
    # agent's repository-confined `upload-file`. The handler additionally
    # calls fnRejectAgentTokenLane; the catalog cannot express "wider
    # write root" on its own.
    {"sName": "upload-file-stream", "sCategory": "files",
     "sMethod": "PUT",
     "sPath": "/api/upload/{sContainerId}/stream",
     "bAgentSafe": False,
     "saQueryFields": ["sDestination", "sFilename", "iSizeBytes",
                       "sRelativePath", "bReplaceAllowed", "bDirectory"],
     "sDescription": "Stream raw bytes into a file, or create a folder, "
                     "anywhere under the researcher's writable root."},
    {"sName": "write-file", "sCategory": "files",
     "sMethod": "PUT",
     "sPath": "/api/file/{sContainerId}/{sFilePath:path}",
     "bAgentSafe": True,
     "saQueryFields": ["sWorkdir"],
     "sDescription": "Write text content to a file inside the container."},
    {"sName": "write-draft", "sCategory": "files",
     "sMethod": "PUT",
     "sPath": "/api/draft/{sContainerId}/{sFilePath:path}",
     "bAgentSafe": False,
     "sDescription": "Persist an in-progress textarea draft so unsaved "
                     "edits survive browser crashes. User-only because "
                     "drafts represent the researcher's in-flight work, "
                     "not authored content."},
    {"sName": "delete-draft", "sCategory": "files",
     "sMethod": "DELETE",
     "sPath": "/api/draft/{sContainerId}/{sFilePath:path}",
     "bAgentSafe": False,
     "saQueryFields": ["sWorkdir"],
     "sDescription": "Discard an editor draft. User-only because "
                     "drafts encode the researcher's unsaved edits."},
    {"sName": "check-files-exist", "sCategory": "files",
     "sMethod": "POST",
     "sPath": "/api/files/{sContainerId}/exist",
     "bAgentSafe": True,
     "sDescription": "Batched existence check: takes "
                     "{saRelativePaths: [str, ...]} (max "
                     "1000 entries, repo-relative or absolute paths) "
                     "and returns {dictExists: {sPath: bool}}. "
                     "Read-only; collapses the per-file HEAD storm "
                     "the file-status pollers used to issue."},
    {"sName": "clean-outputs", "sCategory": "files",
     "sMethod": "POST",
     "sPath": "/api/pipeline/{sContainerId}/clean",
     "bAgentSafe": False,
     "sDescription": "Delete all step outputs. User-only: destructive."},
    # ---- Diagnostics (read-only; safe for in-container agents) ----
    {"sName": "get-host-log-tail", "sCategory": "diagnostics",
     "sMethod": "GET",
     "sPath": "/api/pipeline/{sContainerId}/host-log-tail",
     "bAgentSafe": True,
     "saQueryFields": ["iLines"],
     "sDescription": "Return recent host-side diagnostics for this "
                     "container. Args: {iLines: int, default 200, cap "
                     "1000}; --lines is accepted as an alias. Read-only. "
                     "THE AGENT LANE RECEIVES NO LOG LINES: the raw log "
                     "spans every container and carries host paths, so "
                     "an agent token gets {bSanitized: true, "
                     "listIncidents: [...]} only -- an allowlisted view "
                     "of host exceptions tagged with this container id. "
                     "An empty listIncidents means nothing was recorded "
                     "against this container, NOT that nothing went "
                     "wrong; a failure logged without that tag is not "
                     "visible here at all. The browser lane also gets "
                     "listLines from ~/.vaibify/vaibify.log."},
    {"sName": "get-pipeline-state", "sCategory": "diagnostics",
     "sMethod": "GET",
     "sPath": "/api/pipeline/{sContainerId}/state",
     "bAgentSafe": True,
     "sDescription": "Return the reconciled pipeline_state.json for this "
                     "container, identical to the dashboard's /state poll. "
                     "Read-only; lets the in-container agent see the same "
                     "post-reconciliation view the dashboard sees (with "
                     "stale-heartbeat fields stamped, including a "
                     "redacted sFailureCauseHost and iActiveStepAtDeath)."},
    # ---- Reproducing a published project (human-only) ----
    # REGISTERED rather than excluded, so the catalog says what these
    # are and the server-side gate refuses them by their own flag
    # rather than by a path list. bAgentSafe is False on all three:
    # staging clones a stranger's repository under the researcher's
    # home and reads host state, the run spends the daemon on a shadow
    # container and writes the reproducer's own record, and the
    # discard deletes a staged clone. Each handler ALSO rejects the
    # agent token lane by name, because a host-filesystem capability
    # is not something the catalog can express on its own.
    {"sName": "stage-published-project", "sCategory": "reproduction",
     "sMethod": "POST", "sPath": "/api/reproductions/stage",
     "bAgentSafe": False,
     "sDescription": "Stage a published project from a clone URL or a "
                     "clean local clone as an exact snapshot of one "
                     "commit. Human-only."},
    {"sName": "run-reproduction", "sCategory": "reproduction",
     "sMethod": "POST", "sPath": "/api/reproductions/{sJobId}/run",
     "bAgentSafe": False,
     "sDescription": "Obtain the pinned image and re-run a staged "
                     "snapshot in a shadow container, writing the "
                     "reproducer's own report. Human-only."},
    {"sName": "retry-reproduction", "sCategory": "reproduction",
     "sMethod": "POST", "sPath": "/api/reproductions/{sJobId}/retry",
     "bAgentSafe": False,
     "sDescription": "Re-enter the image download of a reproduction "
                     "that stopped and is waiting for a decision; the "
                     "bytes already downloaded are kept. Human-only."},
    {"sName": "discard-reproduction", "sCategory": "reproduction",
     "sMethod": "POST", "sPath": "/api/reproductions/{sJobId}/discard",
     "bAgentSafe": False,
     "sDescription": "Delete a staged snapshot that will not be run. "
                     "Human-only."},
    # ---- Remote bindings ----
    {"sName": "confirm-remote-binding", "sCategory": "sync",
     "sMethod": "POST", "sPath": "/api/bindings/{sContainerId}/confirm",
     "bAgentSafe": False,
     "sDescription": "Confirm ONE reviewed binding: the Overleaf project, "
                     "or a Zenodo project record or environment archive on "
                     "one instance. Args: the review body `vaibify bindings` "
                     "prints {sService, sRecordKind, sWorkflowKey, "
                     "dictTarget}. Human-only: the record decides where "
                     "the researcher's tokens are spent."},
    {"sName": "set-aside-binding-record", "sCategory": "sync",
     "sMethod": "POST", "sPath": "/api/bindings/{sContainerId}/set-aside",
     "bAgentSafe": False,
     "sDescription": "Move this project's unreadable binding record aside "
                     "(renamed beside itself, never deleted) so its remotes "
                     "can be confirmed again. No args. Refused while the "
                     "record can be read. Human-only: the record decides "
                     "where the researcher's tokens are spent."},
    # ---- Zenodo tokens moved out of the container ----
    {"sName": "decide-migrated-zenodo-token", "sCategory": "sync",
     "sMethod": "POST", "sPath": "/api/zenodo-tokens/{sContainerId}/decide",
     "bAgentSafe": False,
     "sDescription": "Decide about a Zenodo token moved out of this "
                     "project's container: confirm it (it becomes the "
                     "active token), decline it (it is discarded), or "
                     "resolve a conflict with keep-host or stage-pending. "
                     "Args: {sSlot, sDecision, optional sInstance for the "
                     "legacy slot, optional bReplaceActive}. Human-only: "
                     "the container keyring is agent-writable, so only the "
                     "researcher can say the token is theirs."},
    {"sName": "retry-zenodo-token-migration", "sCategory": "sync",
     "sMethod": "POST", "sPath": "/api/zenodo-tokens/{sContainerId}/migrate",
     "bAgentSafe": False,
     "sDescription": "Run the Zenodo token migration pass again now, "
                     "retrying a validation the host could not complete. "
                     "Human-only."},
    {"sName": "decide-token-rotation", "sCategory": "sync",
     "sMethod": "POST",
     "sPath": "/api/zenodo-tokens/{sContainerId}/rotation-decision",
     "bAgentSafe": False,
     "sDescription": "Answer the notice that a token found in this "
                     "project's container may have been read there. Args: "
                     "{sDecision: regenerated|kept}. Either answer, with "
                     "its date, retires the notice until a token is found "
                     "in the container again. Human-only: only the "
                     "researcher knows whether they regenerated their "
                     "tokens."},
]


SET_INTENTIONALLY_EXCLUDED_PATHS = frozenset({
    # Setting up Docker installs software on the researcher's machine,
    # some of it as root, and starts a virtual machine there: never an
    # agent's to do. The handler also rejects the agent token by name.
    ("POST", "/api/runtime/setup/run"),
    # The saved dashboard layout describes how a human views the
    # container: which terminals and agent chats were open, and where.
    # An agent may neither read how the researcher works nor rewrite
    # it, so the reads are excluded too, and every handler rejects the
    # agent token lane by name. The records live on the host.
    ("GET", "/api/dashboard-state/{sContainerId}/environment"),
    ("PUT", "/api/dashboard-state/{sContainerId}/environment"),
    ("GET", "/api/dashboard-state/{sContainerId}/project"),
    ("PUT", "/api/dashboard-state/{sContainerId}/project"),
    ("GET", "/api/dashboard-state/{sContainerId}/terminal-chats"),
    ("POST", "/api/dashboard-state/{sContainerId}/chat-catalog"),
    # A pending containerization is the researcher's decision at every
    # step: try again after a failed download, finish the switch once
    # the project is closed, or give up and delete the partial. The
    # routes write host state under ~/.vaibify and the clone's own
    # vaibify.yml, which the in-container agent has no standing in, and
    # each handler rejects the agent token lane by name as well.
    ("POST", "/api/conversions/{sHostName}/retry"),
    ("POST", "/api/conversions/{sHostName}/commit"),
    ("POST", "/api/conversions/{sHostName}/cancel"),
    # Returning a stuck container entry to host mode rewrites the
    # registry and may restore vaibify.yml from git: researcher-only
    # for the same reasons.
    ("POST", "/api/registry/{sName}/return-to-host-mode"),
    # Agent Council actions are HUMAN-ONLY (design section 10.2):
    # starting paid provider work, answering a council's question,
    # stopping a running council, accepting a plan and deleting a
    # retained campaign are researcher decisions the in-container agent
    # must never make on its own. Each handler also rejects the agent
    # token lane explicitly, so the fail-closed catalog exclusion and
    # the per-handler refusal agree.
    ("POST", "/api/agent-councils/{sContainerId}/start"),
    ("POST", "/api/agent-councils/{sContainerId}/{sCampaignId}/respond"),
    ("POST", "/api/agent-councils/{sContainerId}/{sCampaignId}/resume"),
    ("POST", "/api/agent-councils/{sContainerId}/{sCampaignId}/retry"),
    ("POST",
     "/api/agent-councils/{sContainerId}/{sCampaignId}/request-stop"),
    # Pausing is human-only on the same terms, and one more: it is the
    # researcher saying "I am leaving". An agent that could pause could
    # stall a council indefinitely without ending it, which reads as a
    # hang rather than as an act.
    ("POST", "/api/agent-councils/{sContainerId}/{sCampaignId}/pause"),
    ("POST",
     "/api/agent-councils/{sContainerId}/{sCampaignId}/accept-plan"),
    ("POST",
     "/api/agent-councils/{sContainerId}/{sCampaignId}"
     "/grant-resolution-round"),
    ("POST",
     "/api/agent-councils/{sContainerId}/{sCampaignId}"
     "/resolve-objections"),
    ("POST",
     "/api/agent-councils/{sContainerId}/{sCampaignId}"
     "/reject-candidate"),
    ("DELETE", "/api/agent-councils/{sContainerId}/{sCampaignId}"),
    # Ask-the-chairbot is human-only on the same terms and one more:
    # every message spends the researcher's own provider subscription
    # through a runner carrying a copy of their login, so an agent that
    # could open a conversation could spend it in a loop. The
    # conversation is also the researcher's private reading of the
    # council's work, which the in-container agent has no standing in.
    ("POST",
     "/api/agent-councils/{sContainerId}/{sCampaignId}/chat/open"),
    ("POST",
     "/api/agent-councils/{sContainerId}/{sCampaignId}/chat/ask"),
    ("POST",
     "/api/agent-councils/{sContainerId}/{sCampaignId}/chat/close"),
    # Council credential consent (2026-09-29 ruling): consenting starts a
    # paid test that copies the researcher's provider login into a
    # runner, withdrawing ends every later admission, and cancelling
    # ends a running test. All three are the researcher's decision by
    # definition -- the consent IS the researcher's act -- so the
    # middleware refuses the agent lane here AND every handler refuses
    # it itself.
    ("POST", "/api/council-credentials/{sContainerId}/credential-test"),
    ("POST",
     "/api/council-credentials/{sContainerId}/credential-test/{sJobId}"
     "/cancel"),
    ("DELETE",
     "/api/council-credentials/{sContainerId}/credential-consent"
     "/{sProvider}"),
    # Choosing what a council snapshot copies is the researcher's
    # decision about what every participant will be shown; an agent that
    # could change it could hide files from a council.
    ("POST", "/api/council-snapshots/{sContainerId}/scope"),
    # The dependency scan READS the researcher's own Python files on
    # the host and reports what they import. It writes nothing -- it
    # is a POST only because its input is a list -- but agent-invokable
    # it would be an import oracle over host source: point it at a
    # directory and learn what is in the files there. Same standing as
    # the personal-layer hash below, and handled the same way:
    # excluded here AND the handler rejects the agent token lane.
    ("POST", "/api/registry/{sName}/scan-dependencies"),
    # Permanently deleting an environment destroys the container, both
    # volumes and every image tag the project owns, and cannot be
    # undone. It is the researcher's decision in the strongest sense
    # available here -- the route additionally requires a typed
    # confirmation phrase -- and an in-container agent asking to delete
    # the environment it is running inside must never be carried out on
    # the researcher's behalf. Excluded here AND the handler rejects the
    # agent token lane.
    ("POST", "/api/registry/{sName}/delete-environment"),
    # Renaming an environment re-keys the lock, lease and journal and
    # copies its volumes as root; researcher only. Excluded here AND the
    # handler rejects the agent token lane.
    ("POST", "/api/registry/{sName}/rename"),
    # Rewrites the researcher's host vaibify.yml; the handler refuses too.
    ("POST", "/api/registry/{sName}/restore-environment-name"),
    # Project-context import reads the HOST filesystem; an
    # agent-invokable host read would let a compromised in-container
    # agent exfiltrate home-directory files into a public repository.
    # Researcher-only, via the dashboard's import picker.
    ("POST", "/api/workflow/{sContainerId}/project-context/import"),
    # The personal-layer hash endpoint reads an arbitrary HOST file
    # and returns its SHA-256 + byte count. Agent-invokable, that is
    # a hash oracle over host files (confirm guesses about
    # credentials, dotfiles, private notes byte-for-byte).
    # Researcher-only: excluded here AND the route itself rejects the
    # agent token lane with 403.
    ("POST", "/api/workflow/{sContainerId}/personal-layer/hash"),
    # The Prompt Record review gate exists so a human confirms what
    # the sanitizer produced before it is treated as publishable; the
    # agent must never approve publication of its own transcript.
    ("POST",
     "/api/workflow/{sContainerId}/prompt-record/"
     "approve-first-capture"),
    # The supervised party must never switch its own supervision on
    # or off; Supervised mode is toggled by the researcher only. The
    # host exit is the same decision under a different name -- an agent
    # that could end supervision could end the record of itself -- so
    # it is excluded on identical terms.
    ("POST", "/api/workflow/{sContainerId}/supervision/configure"),
    ("POST", "/api/workflow/{sContainerId}/supervision/end-on-host"),
    # The capability-bootstrap exchange: mints a per-browser session
    # credential from a launch capability the container never holds. The
    # endpoint itself 403s the agent lane; it is control-plane, never
    # agent-invokable.
    ("POST", "/api/bootstrap"),
    # The transfer-capability redemption ('vaibify open', design §6):
    # commits a host-authorized ownership transfer from a capability
    # minted over the peer-authenticated host control socket, which the
    # container never holds. The endpoint itself 403s the agent lane.
    ("POST", "/api/transfer"),
    # Control-plane endpoints used by the UI to bootstrap a session;
    # agents cannot usefully invoke them.
    ("POST", "/api/connect/{sContainerId}"),
    ("POST", "/api/session/spawn"),
    # Renewing a browser session's absolute cap. The cap bounds a tab
    # nobody is watching; an agent that could restart its clock could
    # keep the researcher's credential alive past the attention it is
    # supposed to track. The route itself 403s the agent lane too.
    ("POST", "/api/session/renew"),
    # The page's report that it drew, or saw closed, an expiry warning.
    # It writes one hub log line about the browser tab that sent it; an
    # agent has no tab and nothing to report. The route 403s the agent
    # lane too.
    ("POST", "/api/session/expiry-warning"),
    # Quit stops this hub and its child windows, and may stop the
    # researcher's environments. An agent inside one of them must never
    # end the hub it is talking to; the route refuses the agent lane too.
    ("POST", "/api/session/quit"),
    ("POST", "/api/workflows/{sContainerId}/create"),
    # Docker-runtime retry — agents run inside the container that
    # needs Docker, so the UI is the only sensible caller.
    ("POST", "/api/system/docker-status/retry"),
    # The remnant panel is researcher-only, like reconcile: ending a
    # session nobody recorded, killing a keep-alive, or removing a
    # container are host-side judgements an agent inside a container
    # must never make, and a rescan reaps host state. Both handlers
    # also reject the agent token lane explicitly.
    ("POST", "/api/system/remnants/rescan"),
    ("POST", "/api/system/remnants/remove"),
    # Configuration surface owned by the researcher.
    ("PUT", "/api/settings/{sContainerId}"),
    # Repos-panel operations — user-only repo management.
    ("POST", "/api/repos/{sContainerId}/{sRepoName}/track"),
    ("POST", "/api/repos/{sContainerId}/{sRepoName}/ignore"),
    ("POST", "/api/repos/{sContainerId}/{sRepoName}/untrack"),
    ("POST", "/api/repos/{sContainerId}/{sRepoName}/push-staged"),
    ("POST", "/api/repos/{sContainerId}/{sRepoName}/push-files"),
    # Dependency / script scans — triggered by the UI's poll loop,
    # not by a researcher clicking a button. These handlers are
    # read-only: they walk the step's saScripts and saDataCommands to
    # report what the source code touches, never mutate project.json,
    # never write to the container filesystem, never reach the network.
    # Invariant: a scan must produce the same dictWorkflow on disk
    # before and after the call. Exclusion is safe so long as that
    # invariant holds.
    ("POST",
     "/api/steps/{sContainerId}/{iStepIndex}/scan-scripts"),
    ("POST",
     "/api/steps/{sContainerId}/{iStepIndex}/scan-dependencies"),
    # The dashboard's open-time remote refresh. It starts the same
    # checks the agent already has as `verify-remote`, but returns no
    # verdict — only which services it began asking about — so an
    # agent invoking it learns nothing it could not learn better one
    # service at a time. It also consumes the container's single
    # durable-task slot, which would refuse the researcher's next
    # action for as long as four network round-trips take. Browser
    # trigger only, on project open and reconnect.
    ("POST", "/api/workflow/{sContainerId}/remotes/refresh"),
    # Sync setup / tracking — credentials and service wiring; user-only.
    ("POST", "/api/sync/{sContainerId}/setup"),
    ("POST", "/api/sync/{sContainerId}/track"),
    # Read-side Overleaf diff preparation.
    ("POST", "/api/overleaf/{sContainerId}/diff"),
    # Hub control plane — container lifecycle, registry/lease management,
    # and host-side project/directory creation. An in-container agent must
    # never operate the control plane: it cannot build, start, stop, or
    # reconfigure containers, add or remove registry projects, claim or
    # release the exclusivity lease, or create host directories/projects.
    # These live on the HUB application (not the workflow viewer), so the
    # viewer-only agent-action invariant never saw them; the hub-app
    # invariant (testHubAppStateMutatingRoutesAreGoverned) does.
    ("POST", "/api/containers/{sName}/build"),
    # Obtaining the author's pinned image and switching a project back
    # to building both read the host clone and rewrite its vaibify.yml
    # and registry entry; the acquire route also loads a tarball into
    # the daemon. Control plane, human-only; each handler rejects the
    # agent lane by name as well.
    ("POST", "/api/containers/{sName}/acquire-image"),
    # Allowing a network host widens the allowlist that seals the agent
    # in; an agent that could extend it would have none. Human-only, and
    # the handler rejects the agent lane by name as well.
    ("POST", "/api/containers/{sName}/network/allow-host"),
    # Build-only vaibify.yml patches rewrite the host recipe an image is
    # built from; in-container agents have no standing to edit it.
    ("POST", "/api/containers/{sName}/config-patch"),
    ("POST", "/api/containers/{sName}/switch-to-building"),
    ("POST", "/api/containers/{sName}/switch-to-pinned-image"),
    # Moves a rebuild's staged tags onto the live ones; control plane.
    ("POST", "/api/containers/{sName}/switch-to-rebuilt-image"),
    # Restacks vaibify's own tools on the image; control plane.
    ("POST", "/api/containers/{sName}/update-tools"),
    ("POST", "/api/containers/{sName}/start"),
    ("POST", "/api/containers/{sName}/start/cancel"),
    ("POST", "/api/containers/{sName}/stop"),
    ("POST", "/api/containers/{sName}/settings"),
    ("POST", "/api/registry"),
    ("DELETE", "/api/registry/{sName}"),
    ("POST", "/api/registry/{sName}/claim"),
    ("POST", "/api/registry/{sName}/release"),
    # Converting a host sandbox to a container re-registers an
    # environment under a new name and renames its lock/lease/journal
    # key. A compromised in-container agent must never operate that
    # control plane, so it is excluded here and the browser-hub route
    # never carries an @ffnAgentAction.
    ("POST", "/api/registry/{sName}/convert-to-container"),
    # Promoting a host sandbox to a host-based Project re-registers an
    # environment under a new name and renames its lock/lease/journal
    # key, exactly like the conversion above. A compromised in-container
    # agent must never operate that control plane, so it is excluded here
    # and the browser-hub route never carries an @ffnAgentAction.
    ("POST", "/api/registry/{sName}/promote-to-host-project"),
    # Clearing a quarantine asserts the container is safe to use again;
    # a compromised agent asserting that about its own container is the
    # exact inversion of what the journal exists for.
    ("POST", "/api/registry/{sName}/reconcile"),
    # Choosing how an image vaibify did not build may run (restricted,
    # as its author built it, inspect only, and whether it may read the
    # researcher's stored credentials) is a trust grant. An in-container
    # agent granting that trust to the very image it runs in is the
    # exact inversion of the question, so only the researcher answers.
    ("POST", "/api/registry/{sName}/image-trust"),
    # Approving what the container may reach (open network mode, X11,
    # bind mounts, allowed hosts, as vaibify.yml asks for them) is the
    # researcher's: an in-container agent approving the reach of the
    # very container it runs in is the exact inversion of the question,
    # so only the researcher answers.
    ("POST", "/api/registry/{sName}/reach-approval"),
    ("POST", "/api/host-directories/create"),
    ("POST", "/api/projects/create"),
    # Host-global browser preference (per-directory host-warning
    # acknowledgement in ~/.vaibify/preferences.json) — host-side UI
    # state the in-container agent has no business writing.
    ("PUT", "/api/preferences/host-warning-acknowledged"),
    # Host-global idle-shutdown timeout. A compromised in-container agent
    # must never disable the hub's idle reaper — researcher-only.
    ("PUT", "/api/preferences/idle-timeout"),
    # Host-global browser-session cap. An agent that could set this to
    # "never" would remove the bound on how long a credential it shares
    # a container with stays valid — researcher-only, for the same
    # reason as the idle timeout above.
    ("PUT", "/api/preferences/session-cap"),
})


SET_STATE_MUTATING_METHODS = frozenset(
    {"POST", "PUT", "PATCH", "DELETE"}
)


def fbAgentLanePermitsRoute(sMethod, sRouteTemplate):
    """Return True when the in-container agent may invoke this route.

    The ``vaibify-do`` CLI already consults ``bAgentSafe`` before it
    dispatches, but that check is client-side and a compromised agent
    bypasses it by calling the backend directly. This predicate is the
    server-side twin: the session middleware asks it on every agent-lane
    request, so a user-only action is refused at the boundary rather
    than merely discouraged at the client.

    It fails **closed**. A state-mutating route with no catalog entry is
    refused, so a newly added route stays invisible to the agent until
    somebody deliberately registers it as agent-safe. Read-only methods
    are admitted because the catalog only enumerates the actions the UI
    exposes, not every GET the agent legitimately reads.

    Several catalog entries share one path (a diagnostic read alias
    beside the action it aliases), so the decision is "any entry for
    this route is agent-safe", never the first entry found.
    """
    if (sMethod, sRouteTemplate) in SET_INTENTIONALLY_EXCLUDED_PATHS:
        return False
    listEntries = [
        dictEntry for dictEntry in LIST_AGENT_ACTIONS
        if dictEntry["sMethod"] == sMethod
        and dictEntry["sPath"] == sRouteTemplate
    ]
    if listEntries:
        return any(
            dictEntry["bAgentSafe"] for dictEntry in listEntries
        )
    return sMethod not in SET_STATE_MUTATING_METHODS


def fdictLookupAction(sName):
    """Return the catalog entry for sName, or None."""
    for dictEntry in LIST_AGENT_ACTIONS:
        if dictEntry["sName"] == sName:
            return dictEntry
    return None


def fdictBuildCatalogJson():
    """Return a deep-copied catalog in the shape written into the container."""
    return {
        "sSchemaVersion": S_CATALOG_SCHEMA_VERSION,
        "listActions": [dict(dictEntry) for dictEntry in LIST_AGENT_ACTIONS],
    }
