# vaibify/gui/static — frontend agent guide

This subtree contains the vanilla-JavaScript frontend. Rules here apply
to any change under `vaibify/gui/static/`.

For repo-wide rules, read `../../../AGENTS.md` first. For the reasoning
behind the module layout and state design, see
`../../../docs/architecture.md`.

## IIFE pattern

Every JS module follows the immediately-invoked function expression
(IIFE) pattern:

```javascript
var ModuleName = (function () {
    // private state
    function fnPrivateHelper() { ... }
    return {
        fnPublicApi: ...,
    };
})();
```

- No build tools, no npm, no ES modules, no bundler.
- Scripts load via `<script>` tags in a specific order set by the HTML
  template; new modules must be added in the correct load position.
- Module names start with a capital letter (`VaibifyUtilities`,
  `VaibifyApp`); file names use camelCase with a `script` prefix
  (`scriptUtilities.js`).

## State management

`scriptApplication.js` holds all application state in three top-level
dicts:

```javascript
_dictSessionState   // session token, container id, per-tab lease, user name, dashboard mode
_dictWorkflowState  // workflow, step status, file caches, undo stack
_dictUiState        // selected step, expansion sets, timestamp toggle
```

**Sets are shared by reference.** The render context holds references
to Sets inside `_dictUiState` (e.g., `setExpandedSteps`). Reassigning
(`setExpandedSteps = new Set()`) breaks rendering. Use `.clear()` and
mutate in place.

When resetting state across workflow switches, use
`_fnResetWorkflowState()`. This factory resets all fields atomically
and preserves reference identity where needed.

## Rendering

`fnRenderStepList()` is debounced via `requestAnimationFrame`. Multiple
rapid calls (WebSocket events, polling ticks, user clicks) coalesce
into a single DOM rebuild. Do not bypass the debounce unless you
specifically need the synchronous variant (`fnRenderStepListSync()`),
and document why.

Every render calls `fnUpdateHighlightState()` to sync the toolbar
verification indicator. If you add a new render path, call it.

## Traps

- **Sets are shared by reference.** See above. Reassigning breaks
  rendering.
- **The dashboard is ground truth.** Do not cache display state beyond
  its natural lifetime; do not short-circuit polling to appear
  responsive; do not optimistically mark steps as passed. If the
  backend is slow or a step is failing, show it. See "The rules with
  no trigger" in `../../../AGENTS.md`, and the
  `dashboard-state-honesty` skill.
- **A failure the researcher can see ends in a next step.** Report it
  through `VaibifyDiagnosis.fnReportFailure` /
  `fnReportFailureFromError` (`scriptDiagnosis.js`), whose toast ends
  in "Click to run a diagnosis" and opens the host checks of
  `vaibify doctor` through `GET /api/system/doctor`; never a bare
  `fnShowToast(fsSanitizeErrorForUser(error.message), "error")`, which
  is the shape the 2026-09-18 audit found on every hub action. A
  silent `return` on a failed request is a dead click, not a design.
  The server explains Docker's own text at the boundary
  (`dockerErrorDiagnosis.fsExplainContainerOperationFailure` /
  `fsExplainBuildFailure`) and keeps the daemon's words after
  "Docker said:" as evidence, so `fsSanitizeErrorForUser` must pass
  such a sentence through -- its substring rewrites match exactly
  that evidence and would replace the remedy with the symptom. The
  one exception is the server's to make: a build failure whose detail
  or progress record carries `bOfferDiagnosis: false` (a package
  archive's 5xx, a fault on another machine) hides the build-failure
  window's diagnosis button, because its sentence already names the
  next step. The page renders that flag and never decides it.
- **HTTP goes through `VaibifyApi`.** Do not call `fetch()` directly
  from feature modules; route through `scriptApiClient.js`. This
  centralizes error handling, auth, and response sanitization.
- **WebSocket events dispatch through `VaibifyWebSocket`.** Do not add
  raw `socket.onmessage` handlers in feature modules; register via
  `fnOnEvent(sType, fnHandler)`.
- **Polling cadences are invariants.** File-status polls every 5
  seconds by default (the researcher's Poll Interval setting, 1 to 60
  seconds, changes it through `VaibifyPolling.fnSetPollInterval`);
  pipeline-state polls every 10 seconds. Do not change these defaults
  without discussion — they affect the server's computed-state load.
- **Per-container exclusivity is a server-minted lease (`sLeaseId`).**
  The claim response carries it; store it per-tab in `sessionStorage`
  (so a reload re-asserts the same ownership instead of locking the user
  out) and present it as the `sLeaseId` query param on the pipeline and
  terminal WebSocket URLs, and as the `X-Vaibify-Lease` header on REST
  calls (claim / release / registry and every container-scoped route),
  which the authenticated-fetch shim adds to every request. The one REST
  exception is the browser-performed file download (`scriptFilePull.js`):
  an anchor click carries no header, so it rides the query string
  (`routeScope.fsLeaseFromRequest`). The lease — not the shared
  session token — is what says *which*
  browser session owns a container; a 409 from claim surfaces an "In use
  in another browser session" toast and the tile renders locked from
  `bOwnedByOtherSession`. The `pagehide` handler deliberately sends NO
  release: the browser fires it on reload and navigation, not only on a
  real close, so releasing there would drop a running container every
  time the researcher refreshed. The handler stops polling and nothing
  else, and the backend's disconnect-grace reaper is the only release.
  The intended single fetch choke point is `VaibifyApi`; a
  legacy `window.fetch` shim (`fnInstallAuthenticatedFetch`) still
  injects the shared token and is known debt — do not add a second
  token-injection path, and migrate callers toward `VaibifyApi`.

## Public API of `scriptApplication.js`

New modules register behavior through the public API that
`scriptApplication.js` exposes (`fnSetStepStatus`, `fnRenderStepList`,
and related). Do not manipulate the state dicts or the DOM directly
from feature modules; always go through the application's public
methods.

## Escaping, copying, dragging and stale marks

- `VaibifyUtilities.fnEscapeHtml` is the only HTML escaper. The
  `textContent` to `innerHTML` idiom does not escape quotes, so it is
  banned in attribute context (a source scan enforces it). Prefer DOM
  assignment for constructed elements.
- `scriptImageTrust.js` asks how an image vaibify did not build may run
  (restricted, as its author built it, or inspect only). The question
  and its option text come from one backend module; do not restate them
  in JavaScript.
- Copy buttons go through `VaibifyFileOps.fpromiseCopyText` and report
  the real outcome, including a rejected `writeText`.
- Step drags carry the private `vaibify/step` type with an index
  validated on drop; never read a drag payload as a plain-text type.
- A PROOF requirement row whose readiness request failed says
  "unknown", never an invented "not met" (`data-req-key` keys the rows
  to the gate's verdict).
- The GitHub and Zenodo rows, on the PROOF tab and in Published copies,
  render the Level 2 authorities' states (`dictPublishedCopyStates`,
  `dictPublicAccessStates`) with the server's `sReason`, never a
  boolean or a count. `unknown` is "?" (a stale record, one about
  another remote, one predating the reader question, a withheld
  comparison), and a withheld Zenodo comparison reads "Not compared",
  never "0 of 0" or "N diverged".
- A poll that omits the envelope, or a failed resource-monitor poll,
  marks what is on screen as stale (`bEnvelopeDetailStale`); never leave
  a stale verdict on screen unmarked.

## Non-refactored island

`scriptFigureViewer.js` is a single large module that was not part of
the 2026-01 refactor. It handles PDF rendering, dual-viewer
comparison, and history. When working inside it, follow its existing
internal structure rather than imposing the newer IIFE + state-dict
pattern wholesale.

## L1 blocker surfacing

- L1 blocker state lives at `_dictWorkflowState.dictBlockersByStep`
  (populated from each poll's `listBlockers`). Collapsed
  rows render NO inline blocker glyphs: every warning a step carries
  (the backend level warning, the dominant L1 blocker's remediation
  hint, the hub's own script-stale sentence when another blocker
  outranks it, the hub's warning about a passing test file no command
  names, output/upstream staleness, unseeded randomness) is
  consolidated by `fdictRegressionWarning` →
  `_flistStepWarningReasons` into the single ⚠ column of the level
  strip, one plain-English tooltip line per reason, deduplicated
  against the dominant blocker. Red is reserved for genuine failures
  (`_fbStepWarningIsRed`: backend red, or the red axis glyph meta).
  The per-file failure-mode glyphs on offending files and dependency
  edges in the expanded detail are unchanged. The criterion glyph
  dicts (`_DICT_BLOCKER_CRITERION_GLYPHS`,
  `_DICT_AXIS_SUBSTATE_GLYPHS`) survive as the tooltip-language +
  severity source and feed the legend catalog. Do not introduce an
  acknowledge affordance in any blocker context — the only path to
  clear a blocker is `run-step` (or `verify-step` for
  `user-not-approved`). The two dependency-scan blockers are the
  exception by design: an undeclared dependency clears when the
  researcher declares it or presses **Dismiss** (a recorded,
  researcher-only decision bound to the script's bytes), and a scan
  that is not current clears when a scan answers. A third,
  `test-category-unanswered`, clears when the category gets tests or
  the researcher states a reason it does not apply from the category's
  **⋯** menu (recorded in the Project file, published, and refused to
  the agent lane).
- **The page decides no level and no verdict.** The theme's level is
  the hub's `iProofLevel` (`fiClientProofLevel`), a step holds Level 1
  when the hub's Level 1 cell says so (`fbStepIsAtLeastLevel1`), the
  Unit Tests badge and each category row draw the hub's answers
  (`fdictStepTestAnswers`, from the poll's `dictTestAnswersByStep` and
  from the `dictTestAnswers` every run answer carries), and the
  Dependencies badge draws the hub's fold (`fsStepDependencyVerdict`).
  The page once judged all four, by rules that differed from the
  gate's. Do not put a fold back, even between polls: after the
  researcher's own action ask for one poll
  (`VaibifyPolling.fnPollFileStatusOnce`). A category with no tests and
  no reason reads "No tests", muted and never green; N/A is for a
  stated reason, drawn with its author.
- **The sign-off and a category's actions are chosen from a menu**
  (`VaibifySyncManager.fnOpenActionMenu`). The sign-off badge is a
  `<button>` with the plain `.btn` border, never orange; its menu holds
  Sign off (or Sign off again), Mark failed and Clear sign-off, with
  the held state marked and disabled, and `fnSetUserVerification`
  sends the state chosen. Opening a menu sends nothing. A render of
  the step list does not close an open action menu: it is moved to the
  rebuilt control, and closes only when the step object at that
  position was replaced, since its choice is keyed by position. The
  same check runs again as a choice is made and when the reason dialog
  is saved, and a category answer carries the workflow fingerprint the
  page held when its menu opened. After the page reorders or deletes a
  step it drops the hub's position-keyed test answers and dependency
  verdicts and asks for one poll (`_fnForgetAnswersKeyedByPosition`).
- The **Undeclared dependencies** row is drawn in the Level 1
  workbench (`_fsRenderUndeclaredDependenciesRow`), only while the
  Level 1 cell's `listRequirements` carries `dependencies-reconciled`,
  so the row and the cell fail on the same set. It was once built on
  the requirement-row path, which Level 1 never takes, and appeared on
  no screen. State, cause, reason and the running flag
  (`bDependencyScanRunning`) all come from the poll; "Scanning" is
  drawn only while that flag is true, and the cause
  `outside-repository` gets its reason with no **Scan again**, because
  no scan can read a script the project repository does not hold.
- A step below one that does not hold Level 1 does not hold it either.
  The hub fails its `upstream-at-level-one` requirement and gives it
  the `upstream-below-level-one` blocker (or `upstream-level-one-unknown`),
  whose sentence names the upstream step; a step whose own blocker won
  carries the sentence as `sUpstreamLevelOneHint`, and the warning
  column lists it too. The Dependencies row's upstream standing and
  that requirement read one function (`levelGates.fsLevelOneStanding`),
  so the row never reads failed beside an attained cell. At Level 1
  the path from the glyph is the Dependencies row, which names the
  upstream step; there is no requirement row to hang a hint on.
- The **Dependencies** badge draws the hub's verdict on each edge
  (`flistDependencyEdgesOfStep`, from the poll's
  `dictDependencyEdgesByStep`): its **Step Status** and **Up to date**
  rows, the hub's sentence for the edge, and the ⚠ line. The badge
  above them is the hub's fold of the edges
  (`dictDependencyVerdictByStep`). A stale edge's
  sentence is drawn as a warning; an edge the hub could not judge draws
  the dash with its sentence beneath as a plain note, which says the
  step has no output to compare and whether it is flagged all the same.
  The page judges no edge. Until a poll delivers the verdicts every row
  is unknown, never passed or failed. Do not reintroduce a comparison
  of timestamps here.
- A stale sign-off's reason and a test tier's note about a file no
  command runs are the server's sentences (`dictSignOffStaleReasons`,
  `fsUnrunTestFilesNote`); the page composes neither. The hub's
  warning about a test file no command names whose results still pass
  (`fsUndeclaredPassingTestFilesNote`) is drawn the same way: a note
  under the tier's row, whose badge does not change, and the same
  sentence in the step's ⚠ column (`_flistStepWarningReasons`), orange.
  The hub decides which tiers and files it is about; the page never
  filters it by the tier's state. A test-run
  answer and a pipeline `testResult` event carry the hub's value for
  each test axis (`dictTestAxes`); the page stores those as given
  (`fdictApplyRunVerdict`) and derives none. Only an event that carries
  no axes falls back to the category states and the exit status, and an
  exit status never replaces an axis the hub left at `error`. An answer
  that carries no state for a category is the hub saying nothing about
  it: that category's notes stay as the last poll sent them
  (`_fnRecordCategoryFileNotes` runs only for a category the answer
  speaks for). Do not clear a tier's notes when a run answers.
- A test-run route saves the step before it answers, and its answer
  carries the fingerprints of what it saved. The page adopts them
  (`_fnAdoptWhatTheHubSaved`) and sends no save after the run: the run
  itself moved the workflow, so a verdict re-sent with the fingerprint
  the page read beforehand was refused as a stale edit every time. Do
  not put a `fnSaveStepUpdate` back after `run-tests`,
  `run-test-category` or `save-and-run-test`. A pipeline `testResult`
  event is the exception: the runner writes nothing to the step, so
  the page still saves what that event carries.
- "External run detected" is the hub's claim, never the page's guess.
  The poll's newest-run summary says whether the hub started the run
  (`bHubStarted`), because a poll can read the hub's own run before
  the hub's answer reaches the page. The page announces only a run the
  hub did not start, once per run.

## L2 and L3 blocker surfacing

- L2 blocker state lives at `_dictWorkflowState.dictBlockersByStepLevel2`
  (populated from each poll's `listLevel2Blockers`). Criteria:
  `not-in-github-mirror`, `not-in-zenodo-deposit`, `figure-not-frozen`,
  `ai-declaration-unattested` (per-step); `github-verify-stale`,
  `zenodo-verify-stale`, `github-repository-not-public`,
  `zenodo-archive-not-public`, `missing-ai-declaration-step`,
  `ai-models-undeclared`, `personal-layer-unanswered`,
  `image-archive-unanswered`, `basename-collision`,
  `overleaf-verify-stale`, `not-in-overleaf`,
  `arxiv-mismatch`, `arxiv-version-stale` (workflow-scope,
  `iStepIndex=-1`; the Overleaf pair fires only while an Overleaf
  project is bound, and the arXiv pair only when an arXiv submission
  is recorded — both claims are opt-in, so an untracked one emits no
  blocker). The header cell counts these from the tuples in
  `levelGates` (`_T_WORKFLOW_LEVEL2_BASE_CRITERIA` and its Overleaf and
  arXiv siblings); a criterion a gate emits but no tuple lists is
  invisible to the header. Workflow-scope blockers render
  as banner rows above the step list, not as per-step glyphs. The AI
  declaration's sign-off is a LEVEL 2 requirement (ruling
  2026-07-02: the declaration only has meaning at publication) —
  ai-declaration steps emit no L1 blockers, their L1 cell reads
  not-applicable (dash), and their attestation counts on their L2
  cell.
- L3 blocker state lives at `_dictWorkflowState.dictBlockersByStepLevel3`
  (populated from `listLevel3Blockers`). Per-step criteria:
  `missing-from-manifest`, `script-not-pinned`,
  `nondeterminism-undeclared`, `binary-not-declared`,
  `binary-not-captured`, `binary-drifted`. Workflow-scope criteria
  mirror the backend's `_fdictL3WorkflowChecks` dict:
  `dockerfile-not-pinned`, `dependency-lock-missing`,
  `environment-snapshot-missing`, `reproduce-script-missing`,
  `l3-attestation-stale`, `binaries-not-declared-or-waived`,
  `envelope-not-in-github-mirror`, `envelope-not-in-zenodo-archive`
  (the published-envelope pair; the Zenodo remediation is "publish a
  new deposit version", never "push"),
  `attestation-not-in-zenodo-archive`, `image-not-archived`,
  `an-archive-is-a-sandbox-deposit`, `reproduce-script-stale`.
- Every blocker entry carries `iLevel`, `iStepIndex`, `sStepLabel`,
  `sScope`, `sCriterion`, `listOffendingFiles`,
  `listOffendingUpstreamSteps`, `sRemediationHint`. Per-step L3
  entries additionally carry `listFailingCriteria` — the complete
  failing set behind the single dominant glyph, which the level-cell
  projection counts so a step failing every criterion reads "none",
  not a near-complete partial. Glyph tooltips
  prefer `sRemediationHint` (server-supplied per-criterion language)
  over the static-dict `sLabel` fallback. This is enforced by the
  contract test `tests/testStepRendererBlockerGlyphs.py`.

## Climbing-the-ladder UX

- The PROOF chip in the dashboard header renders a 4-state
  progression: L0 = "Self-Consistent (N steps blocking)" red, L1 =
  "Self-Consistent ✓ · Published (N blocking)" orange, L2 =
  "Published ✓ · Reproducible (env pending)" yellow, L3 =
  "Reproducible ✓" green. Each segment is clickable and scrolls the
  PROOF tab to the corresponding readiness card. Logic lives in
  `scriptProofTab.js::_fsFormatBlockerCountSuffix`.
- Each step row has two clusters. LEFT: the execution cluster —
  the run checkbox (intent: include this step in the next run) and
  the run light (`_fsBuildStepStatusCell`, FACT and execution-only:
  queued / running / failed / over-budget; it must never fold in
  verification signals — that was the pre-2026-07 design and it
  made the light read as a shadow L1. A successful run renders a
  QUIET PALE-BLUE DOT — visible but never the vaibify check, which
  is reserved for attained level cells (2026-07-17 ruling; a fully
  empty pass cell shipped as a phantom missing-marker bug when a
  restart restored last-run results, 2026-07-18); success detail
  lives in the expanded step's Last run line). RIGHT: the
  verification strip (`_fsBuildStepLevelStrip`) — the ⚠ warning
  column then L1|L2|L3 (no text in the level cells). One column-header row
  labels both clusters ("Run" on the left; ⚠/L1/L2/L3 on the
  right), every header with an explanatory title. Step rows carry
  no hover edit affordance — hand-editing steps is deliberately
  de-emphasized (right-click context menu remains the one manual
  entry point; agents edit via the action catalog).
  Each level is computed INDEPENDENTLY (no upward propagation) and
  arrives as a CELL dict (`sState`, `iSatisfied`, `iTotal`,
  `bRegression`). Visual vocabulary (one builder,
  `VaibifyUtilities.fsBuildLevelCell`): hollow outlined circle =
  "not-started" (no activity and no declared output on disk), gray
  filled circle = "unassessed" (outputs exist, never assessed), red
  circle = "none" (activity, nothing satisfied), orange circle =
  "partial", the vaibify favicon image = "attained", muted question
  mark = "unknown" (sync verify cache stale — a stale cache must NEVER
  render attained), muted dash = "not-applicable" (per-step L3 only:
  no criterion has a domain on the step — nothing to reproduce must
  NEVER render as a vacuous attained). Project-block requirement rows
  add three states the same builder draws: "running" (pulsing orange
  circle), "diverged" (red ⚠) and "closed" (red ✗). First-attainment
  dates persist in `dictLevelHighWater` in state.json and are never
  erased.
- The expanded step detail is HIERARCHICAL (2026-07-18): an
  optional expandable Description block (`sDescription`, inline
  editor saving through the ordinary step-edit PUT; NO Directory
  display — the rename cascade pins directory to step name), then
  one expandable section per ladder rung
  (`_fsRenderStepLevelSection`). Level 1's body is the workbench
  (input data, scripts, commands, outputs, tests, sign-off — the
  step's own artifacts ARE its self-consistency surface) and ends
  with the Run Step button + the Last run line; Levels 2
  and 3 render one row per applicable criterion from the cell's
  `listRequirements` wire breakdown — the SAME list the cell counts
  derive from; never recompute requirement state client-side. Each
  section header reuses the shared level cell plus an ⓘ
  requirements modal; banner cells carry `data-level` and open
  their section. First open seeds the step's target rung
  (`fiStepNextTargetLevel`) expanded via `setLevelSeededSteps`;
  after that the researcher's toggles (`setExpandedStepLevels`,
  keys `"iStep:iLevel"`, mutate in place) are authoritative and are
  part of the render hash.
- The ⚠ column is the SINGLE consolidated warnings surface for a
  step (2026-07-02 redesign — see "L1 blocker surfacing"). The
  backend still gates the LEVEL warning in `dictStepLevelWarnings`
  to the step's lowest non-attained level (a regression at a higher
  level is suppressed until lower levels pass) — never re-derive
  that gating client-side. The frontend composes that entry with the
  client-known staleness signals into the cell's multi-line tooltip;
  red ⚠ only when a genuine failure underlies it, orange ⚠ for
  staleness/regression. One hub warning is deliberately absent from
  it (ruled 2026-12-28): a test category answered only by the test
  generator's reason carries `sWarning` on its answer, drawn as an
  orange ⚠ on the Unit Tests row and on the category's note, so the
  researcher meets it on opening the step and not on the banner.
- The Project row (`fsRenderProjectBlock`, labeled "Project"
  precisely so it does not read as a summary of the steps) is an
  expandable step-like row. Its cells are NOT an aggregate or summary of the
  step rows: they cover only the requirements that attach to the
  workflow as a whole (L1: project repo present; L2: the GitHub and
  Zenodo published-copy checks and whether a reader can retrieve each
  copy, the AI-model and Personal AI Configuration declarations and the
  environment-archive question,
  plus arXiv and Overleaf while each is connected; L3: the
  workflow-scope envelope checks — the backend's tuples in
  `levelGates.py` are the authority, see `vaibify/gui/AGENTS.md`).
  The all-steps aggregate is the scalar `iProofLevel` (`levelGates.fiProofLevel`)
  rendered by the PROOF chip, so a Project-row L1 check above red step
  rows is a consistent display, and the cell tooltips say so.
  Collapsed the row shows the same columns at workflow scope; expanded
  it renders independently expandable sections — Repository, Software,
  Artifacts, Determinism, Published copies, AI, Attestation, and
  Interrupted promotions only while one is pending — each with a
  summary mark on its header (`fsRenderProjectBlock`, drawing mostly on
  `dictWorkflowEnvelopeDetail`). Passing items render the vaibify
  favicon (`fsBuildAttainedFavicon`, tinted per PROOF level by the
  `body.proof-level-N` filters so it climbs the ladder); failures
  render warning glyphs; a never-verified cache renders the hollow
  gray circle, never a passing mark. Repository status has ONE home —
  the Repos panel: the Repository section shows only the "Git enabled"
  and "Input data declared" requirements, and each Published copies
  row links to the panel ("Open the Repos panel") rather than
  duplicating it. The AI Declaration step's criterion
  (`missing-ai-declaration-step`) is excluded from the header; its
  home is the AI Declaration interactive step (or the ghost row
  offering to add one).
- NO ✗/X glyphs for blockers, file marks or the step rows' level
  cells — failures and missing items use the red warning glyph ⚠;
  staleness uses orange ⚠ or (per-file) the pencil ✎. Two status marks
  are still X-shaped: the "closed" cell above (✗, written `&#10007;` in
  `fsBuildLevelCell`), an archiving opportunity that can no longer be
  taken, told apart from "diverged" by shape; and the verification
  badges, whose `fsVerificationStateIcon` draws ✗ for failed, error
  and outputs-missing (written as a JavaScript `\u` escape). Otherwise
  X-shaped characters are permitted only as close/delete BUTTON
  chrome. The guards,
  `testNoXGlyphInAnyGlyphDict` and
  `testNoXStatusGlyphInLevelCellRenderers`, scan for the literal
  characters ✗ ✕ × only — in the glyph dicts of `scriptApplication.js`
  and in the source of `scriptStepRenderer.js`, `scriptLegendPanel.js`
  and `scriptUtilities.js` — so an HTML entity or a `\u` escape passes
  them. `axis-not-green` carries `sSubState`
  (failed/outputs-missing/outputs-changed/untested) mapped through
  `_DICT_AXIS_SUBSTATE_GLYPHS` — failed/missing carry red severity,
  outputs-changed orange, and untested maps to null (no warning
  line; the orange L1 partial cell carries "not yet done"). These metas
  now drive the consolidated ⚠ column's severity and tooltip lines,
  not inline banner glyphs. Per-file marks read
  `dictOffendingFileMarks` ("stale" → orange ✎, "failed"/"missing" →
  red ⚠) and render only in the expanded detail.
- The `?` button next to the PROOF chip opens
  `scriptLegendPanel.js`'s legend modal. It lists every glyph per
  level with live counts of active blockers. The only resolution
  paths listed are `run-step` and `verify-step` — there is no
  acknowledge affordance.
- File-list red text now distinguishes three states via modifier
  classes on `.file-necessary-red`: `.file-missing-state` (upright),
  `.file-stale-state` (dotted underline), `.file-unattested-state`
  (italic). Same color, different secondary affordance so the user
  can scan without expanding the verification panel. Logic in
  `scriptFileOperations.js::_fsRedModifierClass`.
- `_dictWorkflowState.iCachedProofLevel` is a scalar (not a Set);
  mutate it via `VaibifyApp.fnSetCachedProofLevel(iLevel)`. The
  shared-Sets-by-reference trap does not apply.

## Discovery commands

- `ls vaibify/gui/static/*.js` — current JS modules
- `python tools/listModules.py vaibify/gui/static` — module name + first
  comment line per module
- `grep -LE "^(var|const) [A-Za-z]+ = \(function" vaibify/gui/static/*.js`
  — list any module that is NOT an IIFE (empty output means every
  module complies; several modules declare theirs with `const`)

## Required after frontend edits

- Run the full backend test suite if the change could affect backend
  contracts (e.g., a new API call or WebSocket message shape):
  `python -m pytest tests/ -q --ignore=tests/testContainerBuildIntegration.py`.
  A green Python suite says nothing about the frontend; it does not
  execute this directory at all.
- Run the browser lane. It loads the real dashboard in a real browser
  engine — Chromium by default; `VAIBIFY_BROWSER=firefox` or `webkit`
  selects another, and CI runs all three on every pull request —
  against a real uvicorn hub and fails on any console error, uncaught
  rejection, or failed asset, so pushing a branch is a genuine
  verification path:

  ```bash
  pip install -e '.[browser]' && python -m playwright install chromium
  python -m pytest tests/browser -m browser
  ```

  It drives a fail-closed fake Docker adapter, so it says nothing
  about container launch, file ownership, terminal content, figure
  rendering, or the sync panel. Those belong to the nightly container
  acceptance lane.
- Exercise the feature in a running GUI for anything the lane does not
  assert — layout, wording, a specific interaction — and against a
  real container for anything touching the lease, the WebSockets, or
  the file-status poll. See the root `AGENTS.md`, "Required after JS
  changes", for the full procedure.
