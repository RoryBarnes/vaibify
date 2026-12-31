# Architecture

This document describes how Vaibify is organized internally: which modules
exist, how they depend on each other, how state flows, and where the
load-bearing invariants live. It is the "why" companion to the `AGENTS.md`
files, which state the rules; this file explains the reasoning behind them.

Vaibify is a GUI tool for building, running, and verifying reproducible
scientific software and data analysis pipelines inside Docker containers. The backend is a FastAPI
server (Python); the frontend is plain JavaScript using IIFE modules
(no bundler, no npm, no ES modules).

For the human contributor workflow (how to run tests, submit PRs, follow
the style guide) see [developers.md](developers.md). For the methodology
behind the agent documentation, see [For Agents](forAgents.md). 

## Preface

For the full argument of why vaibify exists and what it believes about
AI-assisted scientific computing, see [Vibe Coding Scientific Software](vibeCoding.md).
The short version: the tagline *"Vibe boldly. Verify everything."* is
the architecture specification. Bold vibing happens inside a Docker
container the agent cannot escape. Verification happens in a browser
dashboard that makes the researcher's "yes, I looked at this" a
first-class artifact alongside the code and the data. Every design
choice below — the containerization model, the verification state
machine, the polling cadence, the rule that the dashboard never lies —
falls out of taking both halves of the tagline seriously at the same
time.

## Mental model

A handful of concepts run through the whole codebase. Understanding
them in the abstract makes the module layout below much easier to read.

**Container.** A Docker sandbox, one per project. It holds the
researcher's scripts, their Python environment, and any ephemeral files
the agent produces. The agent launched inside the container sees only what is inside. The host sees
the container through a narrow, audited interface.

**Project.** A `project.json` file that declares an ordered sequence
of steps. Projects are checked into git, travel with the repository, and
reconstruct the same pipeline on a different machine. A project is a
portable unit of reproducibility.

**Step.** One unit of work in a project: typically a data command, a
plot command, or a test command. Steps declare their script and their
outputs, and they carry dependencies on the outputs of earlier steps.
Each step carries verification state.

**Verification state.** A structured record per step that answers three
questions. Did the unit tests pass the last time they ran? Has the
researcher looked at the output since it last changed? Has an upstream
step been modified without this step being rerun? Verification state
lives on the step, is persisted with the project, and degrades
automatically when the world underneath it changes. The full state
machine is defined in [fileStatusManager.py](../vaibify/gui/fileStatusManager.py).

**Dashboard as ground truth.** The browser GUI is the only place where
container status, project state, and verification state are surfaced
together. This is a rule, not an aesthetic. Nothing in vaibify may lie
to the dashboard: no optimistic status, no cached-past-lifetime state,
no quietly swallowed errors. If the truth is slow or ugly, the
dashboard shows it slow and ugly. The [AGENTS.md](https://github.com/RoryBarnes/Vaibify/blob/main/AGENTS.md) trap
list treats dashboard honesty as a hard invariant.

**Every action reachable from the command line.** The authority is the
backend action contract: every state-mutating action a researcher can
invoke is registered in one catalog,
[actionCatalog.py](../vaibify/gui/actionCatalog.py). The dashboard and
both command lines are three clients of that one contract — they call
the same routes. What sets the command lines apart is that they are
*generated* from the catalog rather than hand-written against it:
`vaibify do` on the host
([actionCommands.py](../vaibify/cli/actionCommands.py)) and
`vaibify-do` inside the container
([vaibifyDo.py](../vaibify/containerImage/vaibifyDo.py)). An action
added to the catalog appears in both without anyone maintaining a
parallel list, so neither CLI can drift from the contract.

Command-line reachability is the *default*, and departing from it
requires a recorded decision. This is philosophical, not convenient. A
data scientist works at the command line, and a project that can only
be driven by clicking is not reproducible: Level 3 means someone else
re-runs the work headlessly — on CI, on a cluster, in a batch job,
with no browser present. An accidentally GUI-only action would be an
action that cannot appear in a reproduction script, so it would be a
hole in the ladder rather than a missing convenience. A deliberately
GUI-only one is a considered trade-off, and the difference between the
two is the whole point of what follows.

The default is therefore enforced by accounting, not by coverage.
Where a
route is deliberately not CLI-invokable it is a written exception in
`SET_INTENTIONALLY_EXCLUDED_PATHS` with its rationale recorded beside
it, and `testAgentActionRegistered` fails CI — failing *closed* — for
any state-mutating route with no decision recorded either way. The
guarantee is therefore not that every route is on the command line; it
is that no route can quietly fail to be.

Read this together with the entry above, since both concern where
truth lives and they mean different things. The dashboard is where
truth is *displayed*, and it may never lie about what it displays. The
action contract is where capability is *defined*, and the command line
is its most direct expression.

## The happy path

The most concrete way to understand how vaibify verifies a project is to watch what happens
when a researcher clicks **Run All** in the browser.

1. `VaibifyPipelineRunner.fnRunAll()` fires in `scriptPipelineRunner.js`.
   The click was registered by the delegated handlers in
   `scriptEventBindings.js` and dispatched through `scriptApplication.js`.

2. The runner sends a single WebSocket message through `VaibifyWebSocket`,
   the singleton in `scriptWebSocket.js` that owns the connection to the
   backend. The payload is `{sAction: "runAll"}`.

3. On the backend, the WebSocket handler in `pipelineServer.py`
   dispatches actions to `pipelineRunner.fiRunAllSteps()`. The runner
   validates the project (via `pipelineValidator`), opens a log file
   (via `pipelineLogger`), and walks the step list.

4. For each step, the runner executes the step's command inside the
   container, streaming stdout and stderr back over the same WebSocket
   as `output` events. It emits `stepStarted` before the command runs,
   and `stepPass` or `stepFail` after it returns. Interactive steps
   pause and wait for the researcher via the protocol in
   `interactiveSteps.py`.

5. The frontend dispatches these events through `VaibifyWebSocket` to
   handlers registered by `scriptPipelineRunner.js`. Each handler
   updates the step's status via `VaibifyApp.fnSetStepStatus()` and
   requests a render.

6. `fnRenderStepList()` is debounced with `requestAnimationFrame`, so
   a burst of events from a fast step coalesces into one DOM rebuild.
   `VaibifyStepRenderer.fsRenderStepItem()` produces the HTML for each
   step, including its verification badges.

7. When the run completes, the backend emits a terminal `runComplete`
   event. The next file-status poll (below) detects any new or modified
   output files and degrades stale verifications.

```
User clicks "Run All"
  -> VaibifyPipelineRunner.fnRunAll()
  -> VaibifyWebSocket.fnSend({sAction: "runAll"})
  -> Backend: pipelineServer WebSocket handler
  -> pipelineRunner.fiRunAllSteps()
  -> For each step: backend emits stepStarted, output, stepPass or
     stepFail via WebSocket
  -> Frontend: VaibifyWebSocket dispatches to registered handlers
  -> VaibifyPipelineRunner.fnHandlePipelineEvent()
  -> VaibifyApp.fnSetStepStatus() + VaibifyApp.fnRenderStepList()
  -> VaibifyStepRenderer.fsRenderStepItem() generates HTML
  -> DOM updated (debounced)
```

A reader who absorbs this path has the working model of vaibify:
browser event, WebSocket, orchestrator, extracted executor, event
stream back, debounced render.

### File-status polling

Running the pipeline is only half the story. The other half is keeping
the dashboard honest while nothing is running — the researcher is
editing a script in the container terminal, or the agent just finished
a long analysis off-dashboard. Every five seconds the frontend polls
the backend for the current state of every file the project cares
about.

```
Every 5 seconds (VaibifyPolling):
  -> VaibifyApi.fdictGet("/api/pipeline/{id}/file-status")
  -> Backend: pipelineRoutes._fnRegisterFileStatus handler
  -> fileStatusManager: compute mtimes, detect changes, check stale
     verifications
  -> Response: {dictModTimes, dictInvalidatedSteps, dictTestMarkers, ...}
  -> Frontend: VaibifyApp.fnProcessFileStatusResponse()
  -> Updates caches, applies invalidations, applies test markers
  -> VaibifyApp.fnRenderStepList() (debounced, cascading updates
     coalesce)
```

A step runs its data commands, then its plots, then its tests, so the
tests judge the plots the step has just drawn. When a step's data or
plot file changes, its unit-test state resets to `untested`. When a
plot changes, the researcher's sign-off becomes `stale`: a sign-off
records the SHA-256 of every declared plot, server-side, at the moment
it is given (`dictUserVerifiedHashes`), and the poll holds it to those
bytes. A step that declares no plots signs off its declared data
outputs instead, so a change to those makes its sign-off stale; a
sign-off given before that rule recorded none of them and stays stale
until the researcher signs off again. Only evidence of change voids a
sign-off: different bytes, a file the container reports deleted, or a
change in which files are covered. A file vaibify could not hash
proves nothing and leaves the sign-off as it was. Change is judged by
content, not by clock: a byte-identical file with a newer mtime
changes neither the tests nor the sign-off.
Only the server decides whether a sign-off survives a run, whoever
dispatched the run, and every poll ships each step's stored sign-off
(`dictSignOffByStep`), which the page renders rather than re-deriving
it from timestamps. The same content rule decides the modified-file
report and the Level 1 pencil (`script-stale`): a data, input or plot
file whose bytes the newest test run, or the sign-off, recorded and
the poll measured unchanged is not stale; scripts, which nothing
hashes, keep the timestamp rule. The modified-file report follows the
bytes in both directions: an entry is added when a file's bytes
change and dropped once they match the step's newest test run again,
and every poll ships each step's stored list
(`dictModifiedFilesByStep`) for the page to render. A step whose own
files changed is blocked as `outputs-modified`, which names exactly
those files. A step is flagged upstream-modified
only by the upstream files it names by `{step:…}` token, and only when
their bytes differ from the ones it recorded consuming while it was
current (`dictConsumedUpstreamDigests`): redrawing a plot no step reads,
or re-running a step that reproduces its data byte for byte, leaves the
steps below it at their level. When an upstream step is modified, downstream steps
are flagged as upstream-modified. The researcher sees verification
badges dim automatically; no one has to remember to invalidate
anything by hand.

A run's own writes are never a modification. Each check compares the
mtimes it measures with the baseline the previous check measured, and
while a run is live it moves that baseline without flagging anything.
A check after a run would otherwise compare the run's outputs with a
baseline from before them whenever nothing checked in between: every
command-line run (nothing polls during one), and on the dashboard every
output written after the run's last poll. So the runner measures the
outputs of the steps it executed just before its terminal state is
written, and records them in that same write
(`runOutputBaseline.S_RUN_OUTPUT_MODTIMES_KEY`). Whichever check first
sees the finished run, a poll or a command's connect, merges them into
its baseline, once per run and only for the run's own project. A file
changed after the run still differs from the run's measurement, and
still reads as changed.

Declared input data (`saInputDataFiles` — raw files a step consumes
that no step produces) rides the same poll: input paths join the
stat batch, an mtime delta on a declared input invalidates every
step that declares it (matched by full resolved path against the
repository root, never by basename), and the marker-hash pass reads
`dictInputHashes` alongside `dictOutputHashes` so content drift with
a preserved mtime is caught while a fresh clone with identical
content stays green. The staleness rows label the input lane
distinctly ("Input data modified since last run").

Run dispatch carries one more gate beside the busy-refusal: a run
covering a step whose `listRemoteData` files already exist on disk
is answered with `runRefused` `sReason=remoteDataOverwrite` unless
the request confirms the overwrite. The gate lives at the single
WebSocket dispatch choke point so the browser and the in-container
agent meet the identical rule; the interactive Run-in-Terminal
buttons never reach dispatch (they compose a shell command
client-side), so that one lane carries the same check in the
frontend — a documented exception, not an enforcement path.

Each poll's path-mtime collection is one `docker exec` total, fed by
a path list written to `/tmp/vaibifyPoll.list` via
`connectionDocker.fnWriteFileViaTar` and consumed by
`xargs -d '\n' -a … stat -c '%n %Y'`. The motivation is that each
`docker exec` on Colima costs roughly 300–800 ms of API round-trip
overhead, independent of how much work runs inside the container.
Coalescing N batches into one is the dominant lever for poll
latency, and it is the reason the polling endpoint scales past a few
hundred tracked paths without saturating the daemon.

An earlier design cached parent-directory mtimes per container and
skipped child stats whenever the parent's mtime had not moved. POSIX
only bumps a directory's mtime on add/remove/rename of children, not
on an in-place rewrite of an existing child, so the optimization
silently fed stale mtimes back to the reload detector and the
"step source modified" invalidation pass whenever an out-of-band
editor (the in-container agent's `Edit` tool, `vim :w`, `sed -i` on
some platforms) modified `project.json` or a step script in place.
The cache layer has been removed: every poll stats the polled paths
directly. This still costs exactly one `docker exec` per poll
(the dominant wire cost) and trades a small per-poll byte increase
on the path-list for the dashboard's honesty contract — the same
contract the [AGENTS.md](https://github.com/RoryBarnes/Vaibify/blob/main/AGENTS.md) "do not suppress or
misrepresent state" trap enforces for every other surface.

Four module-level booleans in `scriptPolling.js` — one each for
pipeline, file-status, repos, and discovery — short-circuit a poll
tick when the previous tick is still pending. These are
duplicate-request suppressors, not state caches. They do not cache
server responses, do not extend mtime values, and do not affect what
the next successful poll sees. Do not extend them into result
caching: that would re-introduce the stale-dashboard failure mode
the [AGENTS.md](https://github.com/RoryBarnes/Vaibify/blob/main/AGENTS.md) "do not suppress or misrepresent
state" trap warns about.

### The poll's freshness stamp, and why it ships `no-store`

The file-status response carries an `ETag` so a client that echoes it
in `If-None-Match` gets a `304` instead of a payload that can reach
500 KB on a large project. That optimization has one failure mode,
and the repository shipped it: the stamp was assembled from a
hand-maintained list of signals, so every field added to the payload
afterwards fell outside it. Two responses differing only in
`dictRunState` — an agent-dispatched run starting, say — hashed
identically, and a client holding the stale body could not tell.

Two changes make the stamp honest, and both are load-bearing:

- The stamp is derived from the **whole serialized payload** minus an
  explicit volatile-key set, so a field added tomorrow is covered the
  moment it exists. A hand-maintained signal list is exactly the
  artifact that drifts.
- The response carries `Cache-Control: no-store`
  (`S_FILE_STATUS_CACHE_CONTROL`). Without it, a `200` bearing an
  `ETag` and no freshness directive is heuristically cacheable: the
  browser may revalidate on its own and hand the JavaScript a cached
  body it never re-downloaded. The frontend manages no ETags itself,
  so that revalidation would be invisible to it.

The stamp is the correctness fix; `no-store` is the belt-and-braces
guarantee that no private cache can serve a stale dashboard behind a
revalidation the application cannot observe.

## Architectural decisions with tradeoffs

Each choice below has a reasonable-looking alternative. The paragraphs
explain what that alternative would cost.

**Vanilla JavaScript IIFE frontend, not React or Vue.** The frontend
uses the pattern `var ModuleName = (function () { ... })();` with
script tags loaded in a fixed order. There is no build step, no
`package.json`, no node_modules tree. This gives up ergonomic
components, reactive state, and the broader ecosystem of a framework.
In exchange, a new contributor who knows plain JavaScript can read any
file top-to-bottom and understand it without learning a framework's
conventions; the repository has no build pipeline to break on CI; and
the frontend has zero transitive npm dependencies to audit, update, or
worry about at install time. For a research tool with a long expected
lifetime and a small contributor pool, the tradeoff favors legibility
over ergonomics.

**FastAPI backend running on the host, not inside the container.** The
backend orchestrates containers, so it cannot live inside one of the
containers it orchestrates. It needs the Docker socket, it needs to
read and write the workspace volume from the host side, and it needs
to serve the GUI over localhost. This is what makes features like pull
files to host, browse host directories, and sync to GitHub possible at
all. The cost is that path traversal is a live concern: any path that
originates from an HTTP request body, a `project.json` field, or a
config file must be validated against its intended root before the
backend opens it. `fsValidatePathWithinRoot(sAbsPath, WORKSPACE_ROOT)`
in `pipelineServer.py` is the canonical guard; the trap list in
[AGENTS.md](https://github.com/RoryBarnes/Vaibify/blob/main/AGENTS.md) flags this explicitly.

**Docker containers, not Python-level sandboxing.** Vaibify does not
try to sandbox the agent with a virtualenv, a restricted subprocess
environment, or a library like `RestrictedPython`. Language-level
sandboxes are shallow: a determined agent can import `ctypes`, spawn a
child process, or exploit a parsing quirk and escape. Docker's
isolation is an industry-standard kernel-level boundary, and the
container ships with an unprivileged user plus `gosu` as a second
layer. The cost is that users need Docker installed and running, but
for a tool whose primary job is preventing an autonomous agent from
touching the host, a shallower boundary would defeat the point.

**Polling for file status, not push notifications.** The frontend polls
`/api/pipeline/{id}/file-status` every five seconds instead of
subscribing to file-change events over the WebSocket. Polling loses
sub-second responsiveness: a file that changes just after a poll will
show as stale for up to five seconds. What it gains is simplicity and
robustness. A push channel would have to survive container restarts,
reconnects, sleep and wake on the host, and the many edge cases where
file-watching APIs miss events on bind-mounted volumes. Polling just
works; it is cheap; and five seconds is faster than a human can notice
in practice. When the dashboard's single job is honesty, a boring
mechanism that cannot lie beats a clever one that occasionally does.

**Leaf modules and the re-export pattern.** The backend's orchestrator
modules (`pipelineRunner`, `pipelineServer`, `testGenerator`,
`syncDispatcher`) re-export symbols from extracted child modules. The
alternative would be to update every caller to import from the new
canonical locations directly. That migration is happening, but
gradually: the re-exports keep external and legacy callers working
while the internal structure is cleaned up. In parallel,
`pipelineUtils.py` and a handful of other files are deliberate leaf
modules with zero intra-package imports, which exist to break
circular-dependency cycles. Removing either pattern naively —
collapsing the leaves or deleting the re-exports — breaks real
callers. `tests/testArchitecturalInvariants.py` encodes both
invariants as executable rules.

**`posixpath` everywhere a container path is handled.**
`workflowManager` manipulates container paths, which are POSIX on
every host operating system, so it uses `posixpath` rather than
`os.path`. A host-side module handling host paths must use `os.path`,
because those carry the host's native separator. Unifying the two
would either mangle Windows host paths or mangle container paths on
any host, and the failure would be silent until a cross-platform user
hit it. The repository formerly carried a host-side `director.py`
whose deliberate divergence from `workflowManager` illustrated this;
it was withdrawn in favor of `vaibify reproduce --rerun`, which
re-runs a project through the container and therefore reproduces the
environment as well as the steps.

## Project = git repo

Every vaibify project lives inside a git repository — its
"repository". The `project.json` file belongs to that repo, not to the
container, not to `/workspace`, and not to a shared vaibify-managed
location. This constraint is enforced at discovery time
(`flistFindWorkflowsInContainer` drops any candidate not inside a git
work tree) and at creation time (`_fsValidateRepoDirectory` rejects
target directories that are not git repos). It maps directly to L1 of
the [PROOF Ladder](proofLadder.md): a project that
cannot be committed cannot be reproduced.

`/workspace` itself is a Docker-managed named volume, not a repo. It
is the *discovery root* — the search origin for project.json files —
but not a git target. Inside a container, `/workspace` contains N
repository subdirectories (each a standalone git clone) plus some
shared configuration. A single container can therefore host multiple
projects: ParameterSweep's paper pipeline today, SurveyCatalog's
cross-system analysis tomorrow, both reusing the same heavy dependency
clones without needing a rebuild.

The **active project determines the badge scope**. At connect time,
`fdictHandleConnect` runs `git rev-parse --show-toplevel` inside the
container, starting from the directory that contains the loaded
`project.json`. The result is stamped on the workflow dict as
`dictWorkflow["sProjectRepoPath"]` and every subsequent git / badge /
manifest call threads it through `containerGit` as the authoritative
workspace. The helper lives in
`containerGit.fsDetectProjectRepoInContainer`; the routes read it from
the active workflow dict.

Per-step output paths (`saOutputDataFiles`, `saPlotFiles`)
must be repo-relative and must stay inside the repository. Absolute
paths and `..`-escaping paths are rejected by
`flistValidateOutputFilePaths` on save. Step directories (`sDirectory`
on each step) are held to the same rule by `flistValidateStepDirectories`
— a value like `/workspace/ParameterSweep/PosteriorCorner` is rejected; the
repo-relative form `PosteriorCorner` is required. A non-empty
`saSetupCommands` or step-level `saCommands` is refused at load, naming
the step and the field, because the runner executes only
`saDataCommands` and `saPlotCommands`. Input references
inside `saPlotCommands` / `saDataCommands` are
deliberately *not* validated — a step may legitimately read an
absolute `/workspace/SurveyCatalog/Plot/foo.pdf` produced by a sibling
project. Badges are emitted only for the producing project; a
consumer project sees the file as a read path, not as a tracked
artifact.

Test markers — JSON files that record each step's test results,
including the output hashes each run was obtained against — live
inside the repository at
`<sProjectRepoPath>/.vaibify/test_markers/<workflowSlug>/<step>.json`
where the file name is derived from the step's (repo-relative)
`sDirectory`. Marker *writes* (by vaibify's marker plugin, which each
step's `tests/conftest.py` loads) and *reads* (by `fileStatusManager`,
`gitRoutes`, `syncDispatcher`) both resolve the directory through
`dictWorkflow["sProjectRepoPath"]` — no module hardcodes
`/workspace/.vaibify/test_markers`. Together with committing the
markers alongside the project, this makes test-verification state
survive a clone of the repository.

The conftest a step commits is a fixed loader, and the plugin it loads
is not committed at all. A published project commits its conftests, so
a conftest that carried the whole plugin -- stamped with the plugin's
generation -- was rewritten by every vaibify release that moved the
generation, and a reader's clone showed modified tracked files the
moment it connected. So `tests/conftest.py` is now a small loader
(`conftestManager.S_CONFTEST_LOADER_SOURCE`, stamped
`# vaibify-conftest-loader: 1`) whose bytes never change and which
the refresh treats as current forever. The plugin lives at
`<sProjectRepoPath>/.vaibify/pytestPlugin/markerPlugin.py`, beside a
`.gitignore` containing `*` that ignores the whole directory, itself
included, so git never lists either file and no file the author
committed is edited to hide them. The connect, poll and pre-run
refreshes (and the test generator) write the plugin through the
confined single-file write whenever its generation is stale, and
migrate any older whole-plugin conftest to the loader exactly once --
for a published project that is the author's one final commit. The
loader executes the plugin as though it were the conftest itself (its
`__file__`), so markers are written exactly as before; it refuses a
plugin that resolves outside the repository; and with no plugin
present -- a stranger running `pytest` without vaibify -- it does
nothing, and the tests pass or fail on their own merits.

A marker records tests, not just sessions. `dictRuns` holds one entry
per run that still stands behind a result (when it ran, its exit
status, and the hashes of the step's output and input files at that
moment). `dictTestFiles` holds, per test file, the node ids the last
whole-file collection found and each test's most recent outcome with
the run that produced it. A run records exactly the tests it ran, and a
test it did not run keeps its last outcome, so a narrowed `-k` run
never hides another test's failure and passes from separate runs
accumulate. A result counts as current only while the files its run
was obtained against still match (judged per run, from the same
snapshot the poll uses to judge every other file) and while its own
test file is no newer than the run. A declared data or plot file newer
than the run leaves it current only when the run recorded that file's
digest and the poll measured the same bytes; otherwise the result is
not current, and says `outputs-newer-than-run`. The plugin hashes
templated plot paths (`{sPlotDirectory}/fig.{sFigureType}`) with the
same variables the host fills, and a parity test holds its resolution
to `fileStatusManager.fsStepFileRepoRelative`.

`vaibify/gui/testMarkerContract.py` is the one definition of that
shape. Its writer half is transcribed verbatim into the generated
conftest, because a container cannot import vaibify, and its reader
half derives each category's state (failed, passed or untested, with
counts) once, for the poll, the fresh-clone bootstrap and the
dashboard alike. A marker written before runs existed reads as one run
called `legacy` plus category-level counts, so published archives keep
reading as they always did. The dashboard names the category it is
running in `VAIBIFY_TEST_CATEGORY`, so a collection failure is charged
to that category. A marker grows by roughly one node id per test; the
poll's batched read refuses a file over its ceiling, which makes that
one step unknown rather than failing the poll for every step.

This choice has two architectural consequences worth naming:

- **No workspace-root projects.** A `project.json` at `/workspace`
  (outside any enclosing git repo) cannot be reproduced and is not
  allowed. The `pipelineServer` surfaces this by stamping an empty
  `sProjectRepoPath`, at which point the four `/api/git/*` endpoints
  return the explicit "Workflow is not in a git repository" payload
  rather than silently reporting `bIsRepo: false` against `/workspace`.
- **Forward-compatible multi-project model.** The workflow-dict field
  is the anchor for a future project-selector UI: when the user
  switches active projects in a container, the cache key widens to
  `(sContainerId, sWorkflowPath)` and the badge scope re-scopes
  automatically — no changes to the git, badge, or manifest code.

The invariant `testGitRoutesAlwaysPassProjectRepoToContainerGit` in
`tests/testArchitecturalInvariants.py` guards the threading: every
`containerGit.*` call in `gitRoutes.py` must pass `sWorkspace`
explicitly. A silent fallback to the `/workspace` default would
reintroduce the all-gray-badges bug that motivated this design. A
companion invariant `testNoWorkspaceRootedMarkerHardcodeInSource`
bans the literal `/workspace/.vaibify/test_markers` in any module
under `vaibify/gui/` — enforcing that marker paths are always
resolved from the active project's `sProjectRepoPath`.

## project.json is a definition; the sidecar records what happened

`project.json` is compared byte-for-byte against its published copies
(GitHub and, at Level 3, the immutable Zenodo archive). Until
2026-08-27 it also carried what publishing *produced* — the deposit
id, the DOIs, the per-file last-pushed digests — so an archive that
uploaded the file then rewrote it, and the local copy could never
again match the copy it had just published. Re-archiving minted a new
deposit id and changed it again: a treadmill by construction, and a
second, quieter defect rode along — writing `dictSyncStatus` inside
the definition moved the semantic attestation fingerprint, so every
publish superseded verifications it had not touched.

The persistence split resolves both by sorting every field by *who
writes it*:

- **`project.json`** — what the researcher declares: steps, commands,
  variables, remote bindings (`sOverleafProjectId`,
  `dictRemotes.zenodo.listRecords`, `dictZenodoMetadata`).
- **`.vaibify/state.json`** — what this machine observed:
  verification results, run statistics (see `stateManager.py`;
  gitignored, per-machine).
- **`.vaibify/syncStatus.json`, section `dictProjectBookkeeping`** —
  what a push, archive, or verify produced: `dictSyncStatus`, the
  Zenodo publish record, `dictRemotes.overleaf.sLastPushCommit`,
  `dictRemotes.zenodo.sRecordId`/`sDoi`/`sService`,
  `dictRemotes.github.sCommittedSha`. Owned by
  `reproducibility/syncBookkeeping.py`, keyed by the workflow's
  repo-relative path (the state.json schema-v3 namespacing lesson),
  written under the same lock as the per-service verify caches that
  share the file, and deliberately outside the publication comparison
  scope.

The in-memory dict every route and the frontend sees is the *merged*
shape: load grafts the state and the bookkeeping back in, save splits
them out again. Sidecar values win over same-named keys still present
in a legacy fielded `project.json`, because restoring an old
definition from git must not roll back the record of what was
actually published; a legacy file migrates automatically on its first
save. The scope version (`publicationScope.I_PUBLICATION_SCOPE_VERSION`)
was bumped with the split: a cache written against the fielded shape
is evidence about bytes the definition no longer contains.
`tests/testProjectBookkeepingSidecar.py` pins the headline property —
serialize, publish, serialize again, and the definition's bytes are
identical.

## Single browser session per container

This section is normative: it is the single source of truth for the
container-access model. `docs/environmentsAndProjects.md` and `docs/install.md` describe
the user-facing surface and point here for the mechanism.

Vaibify's concurrency model is borrowed from JupyterHub, which solves
the same problem of long-lived servers that outlive the browser that
launched them. There are three tiers:

- **The hub** (`vaibify` with no subcommand) is the multi-container
  landing page. It is the analog of the JupyterHub *Hub*.
- **The single-container viewer** (`vaibify start --gui`, or directly
  via `vaibify gui`) is the per-project dashboard. Both the hub and the
  viewer are uvicorn servers built by `appFactory.fappCreateHubApplication`
  / `fappCreateApplication`. Only the `start --gui` viewer registers a
  `role=viewer` session slot, so those are the viewer rows that appear
  in `vaibify sessions`.
- **The per-container host flock** (`~/.vaibify/locks/<name>.lock`) is
  the cross-process layer that keeps two *different* hub or viewer
  processes from opening the same container; it is the analog of a
  *kernel*, reaped when its holder dies.

A hub or viewer runs in the foreground of its launching terminal.
Closing the browser tab does nothing. Closing the terminal window
sends the hub a hang-up, and the hub answers it with the same full
shutdown as Ctrl-C: `serverLaunch.ServerLoggingExitSignals` installs a
SIGHUP handler for exactly as long as uvicorn's own signal capture
lasts, points stdout and stderr at the null device first (a write to
a dead terminal raises, and a stray print would otherwise abort the
shutdown), and forwards to uvicorn's exit. A second Ctrl-C used to
turn into uvicorn's `force_exit`, which skips every lifespan shutdown
hook and so every terminal drain; it is now logged and ignored, and
SIGQUIT or SIGKILL is the hard stop. Note the limit: the lifespan
shutdown hooks have no overall timeout, and the terminal drains are
bounded at three seconds plus two per record. A hub killed outright
still leaves its session slot (`~/.vaibify/sessions/<pid>.slot`) and
its container flocks behind, and the mechanisms below keep that from
graying a container out forever.

### The lease is the access principal

The host flock excludes a *second process*, but it cannot distinguish
two browser tabs talking to the *same* hub process — both originate
from loopback, and each now carries its own per-bootstrap credential
(the shared session token was retired in the sweep-A rewrite). The
exclusivity principal that tells two tabs apart is the **lease**: a
per-claim, server-minted `secrets.token_urlsafe(32)` value
(`containerOwnership.fsMintLease`), bound to the browser session that
claimed it.

`POST /api/registry/{name}/claim` mints the lease and returns it to the
claiming tab, which stores it in its own `sessionStorage` (per-tab, and
surviving a reload). Every subsequent access — the connect handler and
the pipeline WebSocket — presents the lease
in the `X-Vaibify-Lease` header (a header, not a query parameter, so it
cannot land in a log). The per-session credential and the
loopback-origin check remain the *trust boundary* (CSRF / "a browser is
talking to this hub"); the lease is the *exclusivity* layer above it
("which browser session"). The lease is operational exclusivity for
honest researchers behind the loopback + shared-token boundary, not a
hard guarantee against a hostile in-page script.

### The owner-of-record map is the sole authority

A running hub keeps exactly one in-process authority,
`app.state.dictContainerOwners`, a map from container name to one
`OwnerRecord`. It replaces the two unreconciled gates of the old model
(a name-keyed flock plus the process-global `setAllowedContainers`
set). Claim, connect, and both WebSocket gates all consult this map and
nothing else.

#### Which control-plane routes are lease-enforced, and which are a deliberate residual

Not every state-mutating route is gated on the owning lease, and that is
intentional. The `container-owner` HTTP routes (the `{sContainerId}`
viewer routes) and the two routes that touch a live session's integrity —
`POST /api/connect/{sContainerId}` and `POST /api/registry/{name}/release`
— require the **session-bound** lease
(`containerOwnership.fbBrowserSessionOwnsLease`): a second browser session
replaying a *copied lease value* is refused, because connect would take
over the workflow and the container's agent session, and release would
drop the owner record. Connect enforces this in
`workflowRoutes._fnRequireOwningLeaseForConnect`; release enforces it in
`containerOwnership.fbReleaseOwnership`.

The name-keyed container-lifecycle routes — `start`, `stop`, `build`,
`settings`, and the ownership-*establishing* `claim` — are classified
`browser-hub` in `routeScope.DICT_CONTROL_PLANE_SCOPES` and are **not**
lease-enforced. This is a considered residual, not an oversight. The hub
is single-user, so the lease is live-session *coordination*, not an
authorization boundary against a hostile peer; the container picker
operates on these routes *before and across* claims, when no lease exists
yet; and safe owner-gating of `stop`/`settings` depended on the
ORPHANED_SESSION takeover lifecycle (a crashed owner's container must stay
stoppable). **That lifecycle has since landed**, and with it the
takeover path (`vaibify open`) that makes gating safe, so `stop` and
`settings` are now lease-enforced under the `container-lifecycle` scope:
the lease is required when the container is owned and the operation is
permitted when it is not, which keeps a crashed owner's container
stoppable without leaving it open to any tab. `build` and `claim`
remain `browser-hub` by decision — `build` is an image operation with
no owner, and `claim` is what *establishes* ownership, so neither can
require a lease it does not yet have.

`OwnerRecord` fields (in-process, dies with the hub process):

| Field                          | Meaning                                              |
|--------------------------------|------------------------------------------------------|
| `sLeaseId`                     | The lease that owns this container                   |
| `fileHandleLock`               | The held host flock from `containerLock`             |
| `iLiveConnectionCount`         | Every live WebSocket for this container (liveness for the reaper/watchdog) |
| `iLivePipelineConnectionCount` | Live *pipeline* WebSockets only (the one-live-pipeline budget) |
| `fLastSeenMonotonic`           | When the last live connection dropped; starts grace  |

The host flock holder payload (the persisted, cross-process artifact at
`~/.vaibify/locks/<name>.lock`) is the **normative holder-payload
table**:

| Field          | Meaning                                                    |
|----------------|------------------------------------------------------------|
| `iPid`         | PID of the holding hub/viewer process                      |
| `iPort`        | Port that process serves on                                |
| `sStartedIso`  | Holder's start time; the recycled-PID staleness anchor     |
| `sProjectName` | Container name the lock guards                             |

`sStartedIso` is load-bearing and must appear on every holder payload —
see "PID-reuse-proof staleness" below;
`testLockPayloadCarriesStartedIso` enforces it.

### Claim arbitration

`containerOwnership.ftClaim` replaces the old short-circuit (the
pre-refactor claim returned `bClaimed: True` whenever the container was
already locked, silently admitting a second same-hub tab). The arbiter
now has three outcomes:

1. **Unowned** → acquire the host flock, mint a lease, record the
   owner, return `200 {bClaimed: True, sLeaseId}`.
2. **Owned, same lease presented** → idempotent success, return the
   same lease. This is the reload path: a refreshed tab re-presents its
   `sessionStorage` lease and re-asserts ownership with no new mint and
   no self-lockout.
3. **Owned, no lease or a different lease** → `409
   {bClaimed: False, sMessage: "In use in another browser session",
   sStartedIso}`, *unless* the current owner is reapable
   (`iLiveConnectionCount == 0`, past the grace window, and no pipeline
   running), in which case the dead owner is released and the claim is
   granted fresh. The 409 never echoes the other owner's lease.

### One container, several projects

A container may hold several projects, each a repository under
`/workspace`, and the hub serves ONE of them per container at a time:
the one open in the dashboard. Everything that belongs to a project is
therefore located by that project, never by the container:

- **Run state and logs** live in `<project repo>/.vaibify/`
  (`pipelineState.fsStatePathFor`, `workflowManager.fsLogsDirectoryFor`).
  A run's writers derive the path from the state they write, so a run
  keeps writing to its own project if the researcher opens another one
  mid-run. The readers answer for the open project; with none open,
  for the project of the run the hub has in flight
  (`fsResolveRunStateProjectRepoPath`). A single container-wide file
  once let a run in one project light steps in another.
- **Agent actions** name their project. `vaibify-do` declares the
  directory holding `.vaibify/projects/` above where it runs, and the
  hub refuses a declared project that is not the open one, before the
  action runs: `409 project-mismatch` on HTTP
  (`serverMiddleware`), `runRefused`/`projectMismatch` on the pipeline
  socket. Every agent response names the project it was served
  against. An undeclared project (outside every project directory, or
  a `vaibify-do` baked into an older image) is served as before;
  refusing it would strand every existing container until a rebuild.
  `agentProjectScope.py` holds the rule. RUNS are the exception:
  `vaibify-do` declares its project when it opens the pipeline socket
  (`sAgentProject`), and a socket declaring a project other than the
  open one binds to that project's own workflow -- found by discovery,
  never composed from the declaration; refused by name when absent or
  ambiguous -- so an agent runs its own pipeline whichever project the
  dashboard shows. `get-pipeline-state` follows it through the hub's
  own record of that project's last run (`dictLastRunByProject`); the
  declared directory is a lookup key, never a path the hub opens.
  Every action that CHANGES a project's definition still requires it
  to be open, where the researcher sees it.
- **Work in flight carries its own project.** The open-project slot
  (`dictCtx["workflows"|"paths"][sContainerId]`) changes whenever the
  researcher switches projects, so anything that outlives a request —
  a save after an `await`, a poll, a run, its provenance commit, a
  Stop — takes its project from the workflow it holds, never from the
  slot. The loader stamps each workflow with the file it came from
  (`workflowManager.S_LOADED_FROM_KEY`, stripped on save). A save of a
  workflow read before a switch is refused (`409 project-switched`,
  before any carrier opens a journal record), and the stamp only ever
  refuses: it never chooses where a write lands. The file-change
  baseline records whose files it measured, a run's directory and
  provenance target come from the workflow it dispatched, Stop sweeps
  the running project's commands, and the reload detector reloads only
  the open project's file. The dashboard closes its pipeline socket on
  a switch, drops a poll answer whose `sServedWorkflowPath` is not the
  open project, and shows another project's live run
  (`dictOtherProjectRun`) rather than reading as idle.

**Several projects may run at once, after a warning.** A run's slot is
its PROJECT (`pipelineRunSlots`): two runs of one project are refused,
because they would write one run-state file and one set of outputs,
and the refusal names the project. A run beside OTHER projects' runs is
the researcher's decision, because they share the container's CPU and
memory: the hub answers an unacknowledged frame with
`runRefused`/`concurrentRun`, naming the running projects and the
container's real limits (`fdictReadContainerLimits` -- under a CPU
quota `nproc` still counts the VM's cores), the dashboard asks, and a
confirmed frame carries `bAcknowledgeConcurrentRun`. `vaibify-do`
acknowledges on the agent's behalf and prints the
`concurrentRunWarning` it gets back. The carrier still holds ONE
durable record per container: runs of different projects JOIN it as
members keyed by project (`commitCarrier.fdictLaunchDurableTask`,
`sJoinableKind`), so release, transfer, the reaper and the shutdown
drain keep reading one unit of live work, every other kind of durable
work still refuses to start beside it, and a transfer retags every
member and adopts every command the record has in flight. Each run's
commands export its marker (`VAIBIFY_RUN_ID`, via
`pipelineRunner.fsRunMarkerPrefix`), and Stop ends the OPEN project's
run by that marker alone; with no run to name (a hub restarted under
it) the command-name sweep spares every process carrying another live
run's marker. The dashboard shows how many OTHER projects are running.

One thing stays per CONTAINER, deliberately. The busy vetoes (release,
idle self-exit) ask `pipelineState.fbContainerHasLiveRun`, which
consults every project the hub knows is in the container: answering
from the open project alone would hand over or abandon a container in
the middle of another project's run.

Most in-process records that describe one project's state are keyed by
PROJECT as well as container: the Level 3 verification's no-verdict
reason, the environment deposit (keyed by container and project; the
progress calls name only the container and act on its one live
deposit), falsification runs, the dependency scan, the output checksum
cache, the lock verdict, the remote checks, the fetch throttle and the
push dedupe. Keyed by container alone, each showed one project's state
on another's page or erased another project's record.

The Level 3 verification registry (`verificationProgress.DICT_VERIFY_TASKS`)
is keyed by CONTAINER, deliberately: it holds only live work, because a
finished task evicts its own entry at once, and one verification holds a
container at a time. The status it carries names its project, and
readers compare that name before showing it.

What the rerun PRINTS is kept beside it, keyed by (container, project)
in `verificationProgress.DICT_LIVE_OUTPUT`: the step under way and the
last 200 lines of the throwaway container's output, each redacted and
capped, behind a threading lock because the rerun writes from its own
worker thread while the poll reads on the hub's loop. It is kept OUT of
the status dict, which is serialized raw and copied at settle. The
attestation poll returns it as `dictLiveOutput`, and the PROOF tab shows
it only under the run whose attempt id it carries. The rerun's
diagnostics collector forwards to a synchronous OR an `async` callback:
it used to await whatever it forwarded to, and the lanes that call from
a worker thread pass a synchronous one on purpose, so the
reproduce-a-published-project lane raised on the pipeline's first
event. The failing step's tail it keeps for the attestation is redacted
too, because that record is published.

### Starting a container is a server-owned reservation

Starting a container is not a request-scoped action. A pull can outlast
any HTTP timeout, the response can be lost, the button can be clicked
twice, and `docker run` does not name the container it is creating until
it returns — so a start that has to be killed leaves one the hub can only
guess at. `POST /api/containers/{sName}/start` therefore *reserves*:

- It arbitrates ownership through the same claim primitive a browser
  claim uses (host flock, journal quarantine, cross-hub refusal, and the
  one-container-per-session reverse index all in one place), then attaches
  a **`StartReservation`** to the owner record and answers `202` with a
  status-poll location — **never a lease**, because nothing is running yet
  for a lease to authorize.
- The reservation is an **orthogonal axis**, not a state: a record can be
  `ACTIVE` and starting, or `ORPHANED_SESSION` and starting. It holds only
  live execution state (stable id, the launch process handle, the journal
  record id, a heartbeat) — no session, lease, or generation copies, and
  no outcome.
- While it is live: a repeated start by the initiating session returns the
  same reservation (the idempotent recovery, never a second launch);
  another session is refused; `stop` and `settings` answer `409` "still
  starting"; a connect by the initiator gets a truthful pending refusal;
  and the record is never reapable, so the idle watchdog cannot free the
  flock under a running `docker create`.
- The Docker work is a **create-then-start pair under `Popen`**. The
  container carries `--label vaibify.reservation=<id>` and its id is
  written to the write-ahead journal *before* it is started, so cleanup
  removes exactly that incarnation and no other. Canceling escalates
  TERM → bounded wait → KILL and waits for the real exit; only then is the
  labeled container removed, the reservation compare-and-deleted, and the
  flock freed. If the daemon's answer is uncertain the container is
  **quarantined, never made claimable** — killing the CLI does not prove
  the daemon abandoned the request.
- Cancellation is a **distinct explicit operation**. A host transfer
  *adopts* a running start (retagging it as a mode-(c) durable task) and
  never doubles as a cancel.

The outcome lives in a bounded in-memory ledger that outlives the
reservation, with **two delivery paths**, because success and failure
authorize differently. **SUCCEEDED** is bound to the live owner record and
hands back a **freshly derived** lease, so a `vaibify open` successor can
collect a start its predecessor requested and a revoked session cannot.
**FAILED** has no owner left to authorize it — that is the case the ledger
exists for — so it is a bounded, session-bound retrieval entitlement,
rebound by a transfer, that yields the safe error and **no container
authority of any kind**. A new start after a failure must name the
reservation id it read, so a stale failure can never silently relaunch.

### The one-live-pipeline-connection invariant

Two tabs of one browser cannot both own a container: only the first
claim mints a lease and a foreign claim is refused. A *duplicate* tab
that copied the lease out of `sessionStorage` passes the idempotent
claim, so exclusivity for that case is enforced at the WebSocket gate —
but scoped to the **pipeline lane**. One legitimate session may hold
several sockets at once. Budgeting *all* sockets shipped the
Run-Step-always-refused bug: the terminal, which opened its socket on
project entry, held the single slot, every pipeline connection was
closed 4409, and the browser reported a healthy server as unreachable.

So the budget is: at most one live **pipeline** WebSocket per container
(`iLivePipelineConnectionCount`); sockets on any other lane are counted
in `iLiveConnectionCount` for liveness (the reaper and the idle watchdog
read it) but are never refused. The terminal is that lane's production
caller, which is exactly why the budget must never be extended back
over it. `fnIncrementLiveConnection` /
`fnDecrementLiveConnection` keep both counts, and a second concurrent
pipeline connection presenting the same lease is refused with 4409.

Every deliberate refusal (4003/4401/4403/4409) is sent **after** the
handshake is accepted (`fnCloseWithCode`): closing before `accept`
downgrades the refusal to an opaque HTTP 403, which a real browser can
only observe as close code 1006 — indistinguishable from a dead server.
The client treats 4xxx closes as final (no reconnect ladder) and
reports the true reason.

Run exclusivity itself does not ride on socket accounting: the message
loop refuses a dispatch while another pipeline action for the same
container is still live (`_fbRefuseWhilePipelineTaskLive`, answered
with a `runRefused` event). That guard holds for every lane — a
duplicated tab, a reconnected socket after a mid-run detach, and the
in-container `vaibify-do` agent (which is exempt from the connection
budget) — so two runs can never race inside one container.

### The shared authorization guard

`webSocketAuthorization.fbAuthorizeContainerSession` (and its
status-code form `fiContainerSessionRejectionCode`) is the one gate,
consumed verbatim by the pipeline WebSocket and the connect handler.
The terminal route consults it not at all: it is disabled and refuses
as its first statement, precisely so an unauthenticated dial-in cannot
reach a gate whose side effect is refreshing the owner's liveness. A loopback browser must clear, in order,
loopback origin (`4003` on failure), shared token (`4401`), and owning
lease (`4403`). A non-loopback connection is never a browser; it is
admitted only through the lease-exempt **agent lane**
(`fbCheckAgentToken`): the in-container `vaibify-do` machine credential
is a **per-container agent token** minted on the container's owner
record (`OwnerRecord.sAgentToken`) and written into that container's
`/tmp/vaibify-session.env` at connect. It authorizes only the container
whose owner minted it — never the hub-wide session token and never
another container's token — so an agent compromised in one container of
a multi-container hub cannot authenticate against another. The REST
`SessionTokenMiddleware` enforces the same per-container scoping by
matching the presented token against the owner of the container id named
in the request path; a request that names no container fails closed.

### Where the hub listens

`host.docker.internal` is not the same address everywhere. On macOS the
daemon runs in a virtual machine, and the VM forwards that name to the
host's loopback interface, so a hub bound to `127.0.0.1` answers a
container. On Linux there is no VM: Docker resolves `host-gateway` to
the IPv4 gateway of its default `bridge` network (`172.17.0.1` unless
the daemon was configured otherwise), a container's packet arrives on
the `docker0` interface, and a loopback-only socket refuses it. That
was every Linux hub until 2026-09-10 — the in-container agent lane had
never worked on Linux, and nothing noticed, because the dashboard
talks to the hub over loopback and an agent that cannot reach the
backend quietly improvises in the shell instead.

`cli/serverLaunch.fnRunServer` therefore binds the sockets itself and
hands them to uvicorn (which binds one address per server): loopback
always, and on Linux also the bridge gateway, read from the daemon
through `docker/bridgeGateway.fsResolveDockerBridgeGateway` rather than
hard-coded, so a renamed or renumbered default bridge still resolves.
The choice is deliberately narrow. macOS stays loopback-only, because
the second socket would be an exposure with no traffic behind it.
`0.0.0.0` is never used: the container's session file carries a bearer
token, and the gateway address is reachable from every container on
that daemon and from nothing beyond it, which bounds the exposure to
parties that already needed a per-container token. The Host-header
check treats a bridge-address request with no agent token exactly as it
treats a rebinding attack on loopback, so the wider bind opens no route
the token does not gate. A gateway the daemon cannot name — it was not
running when the hub started, or a `host-gateway-ip` override points
elsewhere — degrades to loopback only and is announced on the hub's
own startup output, because the silent version of that degrade is the
defect this section exists to record. `vaibify-do` distinguishes a
refused connection from a timeout for the same reason: a refusal means
the session file is correct and reconnecting cannot help.

### `bAgentSafe` is enforced, not advertised

Authorizing the agent lane answers *which container* an agent may act
on. It does not answer *what it may do there*, and for a long time
nothing did. `ffnAgentAction` attaches a name to a handler and changes
no behavior; `bAgentSafe` was consumed only by `vaibify/containerImage/vaibifyDo.py`
**inside** the container, which an agent bypasses with `curl`. Every
route the catalog marked researcher-only — `clean-outputs`,
`delete-step`, `declare-determinism`, `supervision/configure`,
`publish-to-zenodo` — was reachable by a compromised agent on its own
container. The exclusion set's own rationale, that "the supervised
party must never switch its own supervision on or off", was false.

`SessionTokenMiddleware` now resolves each request to its **route
template** (via the router's own matcher, so it cannot disagree with
dispatch) and refuses the agent lane for any route whose catalog
entries are all `bAgentSafe: False`, for anything in
`SET_INTENTIONALLY_EXCLUDED_PATHS`, and — **failing closed** — for any
state-mutating route carrying no catalog entry at all. Adding a route
and forgetting to register it now denies the agent rather than
silently admitting it.

Two limits are worth stating rather than discovering. The gate is
HTTP-only: `BaseHTTPMiddleware` never sees a `websocket` scope, so
WebSocket actions are outside it — every WS catalog entry is
agent-safe today and `testEveryWebSocketActionIsAgentSafe` fails CI if
a user-only one appears, but that is a tripwire, not enforcement. And
routes that read host state need their own refusal at the handler
(`routeContext.fnRejectAgentTokenLane`), because a host read is a
capability question the catalog alone cannot express. That includes
routes that read no file at all: `has-credential` asks the host
keyring whether a service token exists, which is one bit about the
researcher's own machine, and a GET is never state-mutating so the
catalog gate never sees it.

### The four release triggers

Ownership tracks the *live session*, never the process lifetime (the
old `setAllowedContainers` was append-only and leaked authorization for
the whole process life). A container is released by exactly four paths:

1. **Explicit release** — `POST /api/registry/{name}/release` with the
   matching lease, from the dashboard's close affordance. There is no
   unload beacon: `pagehide` fires on reload and navigation, not only
   on a real close, so treating it as release intent would drop a
   running container on a mere refresh. The handler stops polling and
   nothing else. `sessionLifecycle.ftReleaseExplicit` arbitrates —
   refusing with 409 while a run or a live agent holds the container —
   then frees the flock, drops the record, and stops the keep-alive.
2. **WebSocket-disconnect grace** — when the last live connection
   drops, `iLiveConnectionCount` falls to 0 and a bounded grace window
   opens. If no reconnect with the matching lease arrives, the idle
   sweep (`flistReapIdleOwnerships`) releases the owner and flock. The
   record is *retained* during grace, so a competing claim still gets
   409 — a brief network blip never evicts the owner.
3. **Claimed-but-never-connected reaper** — a crash before any
   WebSocket opened (count never rose above 0) is covered by the same
   sweep keyed on `iLiveConnectionCount == 0` past grace.
4. **Process teardown** — idle self-shutdown (below) or a manual quit
   sends SIGTERM, and uvicorn's graceful hooks release the flock and
   session slot.

The reaper is **never** allowed to release a container whose pipeline
is still running (`flistReapIdleOwnerships` takes a `fbPipelineRunning`
veto), so an in-flight run is never torn down — the dashboard's honesty
contract. Correctness rests entirely on triggers 2–4: no unload signal
is load-bearing, because none is sent. `pagehide` would in any case
never fire on a hard crash, which is why abandonment is decided by the
socket closing without a reconnect rather than by anything the
departing page claims about itself.

### A lapsed claim is recovered by the page, in one place

A claim whose browser has opened no socket lives on a presence window
(`F_CLAIM_PRESENCE_WINDOW_SECONDS`, thirty seconds), fed by the page's
own polling. Browsers throttle, freeze or discard a page they cannot
see, so a researcher who returns to an open project can find the hub no
longer holds the claim for it. Losing the claim does not revoke the
credential (the orphan trigger needs a socket that once existed), so it
is cured by claiming again.

The hub says which refusal this is. `routeScope.fiAuthorizeContainerHttp`
answers a valid browser session aimed at a container with no owner
record with `403` carrying `sRefusal: "claim-required"`
(`routeScope.S_REFUSAL_CLAIM_REQUIRED`, the same code `POST
/api/connect` has always used). A container held by another session, a
request with no credential and an agent-token mismatch keep the bare
`403`: the code is an invitation to claim, and offering it to a session
that cannot claim would send it into a refusal. Every refusal from that
authority is logged once at INFO with the container name, the first
eight characters of the session id and the reason, never the lease or
the credential.

The page recovers in `VaibifyApi`, once, for every request, and under
five rules that each exist because the alternative shipped or nearly
shipped:

- A request records, when it is **issued**, the container the page had
  selected (only if its URL names that container) and the view
  generation (`VaibifyApp.fiGetViewGeneration`, advanced on every
  screen change and project switch). An answer that arrives after the
  view changed is dropped silently: no claim, no retry, no notice.
- The cure is one claim per container name, however many pollers were
  refused: a second claim sent before the first one's lease is stored
  would be refused as another session's.
- When a project is open on the dashboard (a Blank Project included,
  connected without a workflow path) the claim is followed by a connect
  of it, because a reclaim mints a **new** agent token and only
  `/api/connect` writes it into the container. A recovery whose connect
  failed is **incomplete**, not recovered: the claim stands but the agent
  still holds the retired token, so the original request is not retried,
  and the notice says to open the project again.
- Every `POST /api/connect` for one container runs through one queue, so
  the workflow the hub caches is the one the researcher chose last. A
  slot is released as soon as its response arrives, a refusal included,
  and a recovery enqueues afresh. A recovery's connect composes its URL
  at the front of the queue and is skipped when the researcher has sent a
  connect of their own since it was scheduled.
- A request is retried at most once, and never while the Environments
  page is showing or a release is in progress: a poll the researcher's
  own release made fail must not take the claim back. A claim request
  already on the wire when the researcher leaves cannot be recalled, so
  when it lands after leaving the page releases it again.

A refusal whose claim is held by someone else shows the claim route's
own sentence, once per view, and the request is not retried.

### Leaving for the Environments page releases first

Leaving a project used to close the page's socket and then ask the hub
to release, unawaited. A release the hub refused (a run or an agent is
live), answered `bReleased: false`, or whose answer was lost left the
claim held by a session with no socket, which the hub revokes one
reconnect window later: every later request answered `401` and only
`vaibify open` recovered. So the order is now fixed.

1. The page's sockets are **marked** as expected to close, and the
   release is sent. A committed release closes the releasing session's
   sockets with `4401` before it answers, and the close and the answer
   travel on separate connections and arrive in either order, so the
   mark lives on the socket until its own close handler has run and is
   never cleared by the HTTP answer. A `4401` on an unmarked socket
   surfaces exactly as before.
2. The release's **outcome** decides. `released` goes on to the
   Environments page. `retained` (the hub refused with `409`) keeps the
   researcher where they are, with the hub's own sentence, which names
   the run or agent. An answer that does not settle the question
   (`bReleased: false`, a lost answer, a server error) is reconciled
   against the hub's own list (`GET /api/registry`,
   `bOwnedByThisSession`): still owned means nothing changed and the page
   stays; not owned means the release committed or the claim had already
   lapsed, and the page goes on. An unreachable hub says so and stays.

When the page stays, a marked socket that is still open is unmarked, and
one the hub already closed is replaced.

When the hub ends the session instead (a socket lost for a whole window
orphans it and revokes the credential), a `4401` close carries no reason,
so the page asks the hub for the one it recorded
(`/api/session/lifetime` answers the revoked credential's ending notice)
before it speaks: one sentence, naming what happened and `vaibify open`.

### Idle self-shutdown

Modeled on JupyterHub's `ServerApp.shutdown_no_activity_timeout`, both
the hub and the viewer run a watchdog (`_fnIdleShutdownWatchdogLoop`)
that self-`SIGTERM`s after a sustained idle period. SIGTERM -- not a
direct teardown -- is deliberate: it lets uvicorn run the existing
graceful-shutdown hooks that release the locks and the session slot,
so the path that frees a container is the same whether the user quits
manually or the watchdog fires.

The timeout is not a fixed constant. It is resolved at startup
(`_ffResolveIdleTimeoutSeconds`) across three precedence tiers — the
`VAIBIFY_HUB_IDLE_TIMEOUT_SECONDS` env override, then the stored
host-global Settings preference, then the launch default — and
published on `app.state.fIdleTimeoutSeconds`. The watchdog re-reads
that attribute every tick (`_ffCurrentIdleTimeout`), so the gear
menu's **Idle shutdown** control applies **live**: a change updates
`app.state` and the loop honors it on its next pass, no relaunch. The
**launch default is never** (`math.inf`, disabled) for a browser
launch and `1800` seconds only for a headless/remote launch (browser
suppressed via `VAIBIFY_SUPPRESS_BROWSER`) — a researcher at the
dashboard is never reaped, but an abandoned headless server still
retires. "Never" has no finite sentinel: `0` keeps its historical
"retire as soon as idle" meaning, and disabled is carried as
`math.inf`, which `_fbHubShouldSelfExit` treats as never-exit because
no finite idle span reaches it.

"Idle" is defined conservatively so a running pipeline is never
interrupted (the dashboard's honesty contract). The watchdog vetoes
shutdown when **any browser tab is connected** -- tracked by a live
WebSocket presence counter (`fnIncrementWebSocketCount` /
`fnDecrementWebSocketCount`) incremented right after a pipeline socket
is accepted and decremented in a `finally` -- or when
**any owned container is busy** (a pipeline is mid-run, per
`fileStatusManager._fbPipelineIsRunning`). The set of owned containers
is read from `dictContainerOwners.keys()`, the same owner-of-record
authority described above, so the busy veto can never lose track of a
held container and self-SIGTERM a hub mid-run. The busy check is rechecked
every tick, so a run that *starts between ticks* still blocks the next
decision. If Docker is unreachable when the busy check runs, the
container is treated as busy (fail-safe: keep the server alive rather
than risk killing a hub whose container is briefly unreachable). The
idle timeout is set well above the dashboard's poll and WebSocket-ping
intervals, so a single dropped signal never triggers a shutdown; only
sustained absence does -- the same guidance JupyterHub gives for its
cull timeouts.

### Quit: one busy question, a closed gate, then the question again

Quit (`hubQuit`) and the idle watchdog ask one predicate,
`serverLifespan.flistHubBusyReasons`. It returns every piece of work a
hub holds, in the researcher's words: a running pipeline in a held
container, live council work, a reproduction, a live containerization,
a live environment rename, and each carrier mutation or durable task
in flight, named by kind and container. An empty list means the hub
may stop without cutting anything off. Before the two shared it, each
veto lived inside the watchdog, so a second caller would have been a
second list that drifts from the first. A live WebSocket is a
watchdog-only veto, kept out of the predicate: the researcher who
clicks Quit is the open tab.

Asking the question once is not enough. A Quit spans this hub and
every hub it spawned (each a separate process), and work can start
between a check and the shutdown. So a Quit first closes an admission
gate (`mutationAdmission`) in every hub. It closes the children's
gates over each child's peer-authenticated host control socket
(`close-admissions`). It then waits a bounded time for already-admitted
work to settle (with the gates closed, those counts can only fall),
asks every hub the question again (`describe-busy`), and stops only on
an empty answer. While the gate is closed, a route answers a mutation
503 with the refusal `shutting-down`. The carrier itself refuses a run
over a socket that was already open, and a claim, a containerization
or a new WebSocket is refused before it takes a lock. Each says it is
refused because vaibify is shutting down, never that the container is
busy, because that would send the researcher to look for work that is
not there.

On any outcome but success, every gate the Quit closed is reopened
by its id. A child's gate carries a lease that the parent renews
until the child has exited. That way a parent that dies after closing
the gate cannot leave the child refusing work forever, and a lease
cannot lapse while the child shuts down. Children are found from the
`Popen` handles `POST /api/session/spawn` keeps, beside each one's
port, and are trusted only while alive and named by the live hub slot
for that port. Quit and its preflight refuse the in-container agent by
both of its signals. An agent must never end the hub it is talking to,
so the route is excluded from the agent catalog, and its CLI home is
`vaibify sessions stop`.

### Session lifetime: two windows, three tiers, one honest notice

A browser session is bounded by two windows, and they relate to a live
socket differently on purpose.

**Sliding idle** is refreshed by every request and **vetoed by a live
WebSocket**: a dashboard that only streams events is doing something,
and the socket layer never refreshes the credential's last-seen stamp,
so without the veto a streaming dashboard would be revoked under the
researcher.

**The absolute cap** is measured from the session's creation and fires
**regardless of socket liveness**. That asymmetry is the point, and it
is worth stating outside a docstring because it looks like an
oversight: the case the cap exists to bound is a forgotten-open tab,
which holds a live socket *by definition*, so a veto generalized to
both triggers would make the cap unreachable in exactly its target
case.

Both windows resolve across the same three tiers — the environment
override (`sessionLifecycle.S_ABSOLUTE_SESSION_CAP_ENV`,
`S_SLIDING_IDLE_ENV`), then the host-global Settings preference in
`~/.vaibify/preferences.json`, then the built-in default that
`F_ABSOLUTE_SESSION_CAP_SECONDS` and `F_SLIDING_IDLE_SECONDS` carry.
The environment tier wins because it is what the test lanes drive.
Resolution happens **at every evaluation**, not once at import: a
change needs no hub restart, and — the property that made it worth
doing — *raising* the cap rescues a session that has not expired yet,
which is what a researcher wants at the moment they notice the
warning. "Never" is its own named choice
(`preferencesStore.SET_NEVER_TOKENS`, carried as `math.inf`) rather
than a very large number, because a 30-day cap outlives every hub
process, so it would never fire while the dashboard still claimed a
bound existed.

**The cap's Settings tier had no control for most of its life**, and
that is worth recording because the failure it produced was invisible
from the code. The panel offered exactly one timeout, **Idle
shutdown**, which governs the hub PROCESS retiring itself and is vetoed
by an open dashboard. A researcher who wanted to stop being
disconnected set it to Never, was disconnected at twelve hours anyway,
and — the part that made it a reported bug rather than a
misunderstanding — was told by the expiry notice to "raise the session
cap in Settings", where no such control existed. The preference, the
route and the backend tests were all present; only the row was
missing. The panel now carries **Session lifetime** beside **Idle
shutdown**, both driven by one parameterized control so the pair cannot
drift into meaning different things by "never". Sliding idle remains
settable by environment and preference only, with no row: it is
refreshed by every request and vetoed by a live socket, so a dashboard
in use never approaches it.

**The cap's default and its notice were both the wrong shape**, and
they were wrong together. The default was twelve hours, which bounds a
researcher's working week rather than the unattended tab the cap exists
for — and reaching it ends the agent conversations the session was
holding, so the cost of the bound was days of context. The notice was a
fixed fifteen-minute lead, which is most of a one-hour cap and a
rounding error in a seven-day one: the same constant meant "plenty of
notice" and "no notice" depending on a number set elsewhere. The
default is now seven days, and the notice is three FRACTIONS of
whatever cap is in force (`T_EXPIRY_WARNING_FRACTIONS`), so it stays
proportional to the thing it warns about. Each warning carries a
renewal (`POST /api/session/renew`), because a warning whose only
remedy is "lose your tab" is a countdown rather than a warning. Two
properties hold the renewal honest: it grants nothing the researcher
could not already grant themselves by setting the cap to Never, and it
is reachable **only** from an explicit click — never a poll, never the
in-container agent, either of which would delete the cap while the
Settings control went on claiming one existed. Which band a session is
in is decided on the server and shipped in the payload; the dashboard
holds no copy of the thresholds, for the same reason the determinism
row renders its gate's verdict rather than re-deriving it.

**An expiry must leave a record of whether it was announced, and must
say what it ended.** A researcher's session once reached its cap with
the tab open and in use, and nothing afterwards could say whether the
warnings had been drawn, drawn in a tab nobody was looking at, or never
drawn at all. The hub log now carries the three facts needed to tell
those apart. The first lifetime read to answer a session with a new
band is logged, since that answer is what the page warns from. The page
reports drawing each warning, and closing one unrenewed, with whether
its tab was visible and its window focused
(`POST /api/session/expiry-warning`, which accepts only the server's
own bands and events, so nothing a page sends reaches the log as free
text). The expiry line names the highest band the session was ever
told, or that it was told none; a renewal names its session and the
control used. The same expiry ended a long job an in-container agent
had started from the dashboard's terminal, under a notice that said the
container's work was retained. That is true of pipeline runs, which the
hub runs and an orphan keeps, and false of anything started in a
terminal: the orphan closes the session's sockets, and a terminal whose
socket closes is drained, every process in its session stopped. The
warning, the after-the-fact notice, and the log line now say so, and the
in-container guide tells agents to make a long run a pipeline step, or
to tell the researcher before starting one from a terminal.

**Host-global settings live in the toolbar, not in the project panel.**
Both timeouts were rendered into the Steps panel's project gear, whose
renderer returns early with no open project — and Blank Project mode
does not render that panel at all. So the researcher whose
blank-project session had just timed out was the one researcher who
could not reach the control that prevents it. The toolbar gear
(`fnRenderHostSettings`) is rendered in every dashboard mode, and
`fnApplyToolbarVisibility` may never hide it.

The designed mitigation for the cap is the pre-expiry dashboard
warning (`fdictSessionExpiryView`). **It assumes an audience it
structurally may not have**: a cap started in the afternoon expires in
the small hours. So the hub also answers afterwards. Revocation
records the sentence and the wall-clock time on the session record
(`BrowserSessionRecord.sEndedMessage`), and the middleware's 401
carries it, so a returning researcher is told what ended their session
and what became of the container instead of meeting a bare
"Unauthorized" — which, before this, the dashboard rendered as "the
server has been restarted", a guess that is false in exactly the case
that produces most 401s. The notice is keyed on the credential the
caller already presents, so it discloses nothing.

### Sleep prevention follows the work, not the tab

The macOS `caffeinate` keep-alive used to have one lifetime: the
ownership record's. `containerOwnership._fnForceReleaseOwnership`
stops it, so the machine became sleepable a reconnect window plus a
reap grace after the browser went away. A dashboard-launched pipeline
survived that only because the reaper is vetoed while vaibify's own
`bRunning` flag is set — and that flag is vaibify's own bookkeeping,
not a process scan. Work vaibify did not launch (a job backgrounded in
a terminal, an exec an in-container agent started, or **any** exec at
all once the hub that launched it has been restarted) had no veto, so
the record was reaped, the keep-alive died, and the laptop slept with
the job still running. Under colima the VM suspends rather than dies,
so the run is *frozen*, not killed, and looks healthy until somebody
reads the timestamps.

`sleepPrevention` gives the keep-alive a second lane whose lifetime is
the work's. The session lane is unchanged and keyed by container name;
the **work lane** is keyed by `fsWorkLaneKeepAliveName` — a registry
name containing a character Docker forbids in a container name, so the
two lanes can never stop each other's process. The work lane is
asserted and withdrawn from observed evidence on every hub-watchdog
pass, immediately after the reaper, so a record dropped on one tick is
re-examined as *work* on the same tick.

The evidence is `DockerConnection.flistRunningExecIdentifiers`: does
the daemon report any exec session in this container still running?
**It is evidence of work, never proof of work's absence.** A `setsid`
descendant whose parent exec has exited is invisible to it, exactly as
it is invisible to `terminalContainment`'s process-group prover.
Vaibify cannot prove what runs inside a container and does not claim
to. What it does claim is bounded and true: while it sees a running
exec it keeps the machine awake, and when it sees none it stops paying
for a keep-alive it has no reason to hold. An unreadable daemon is
read as evidence *present* — the two errors are not symmetric, since
withdrawing a keep-alive under a multi-day job costs the job while
holding one nothing needs costs some battery.

Because the lane is derived from observation rather than from an
in-process record, a hub that crashed and restarted **re-establishes**
the keep-alive for work its predecessor launched. The corollary is
that a work-lane keep-alive can outlive its hub; the next hub's first
sweep is what withdraws it.

The session lane lives from a start **or a claim**. It used to start
only when vaibify started the container, so a hub that restarted and
claimed a running `neverSleep` container held nothing, and the work
lane skips owned containers by design: the machine stayed awake only
while some other container's leaked shells happened to hold a work
lane. A granted claim of a running container now starts the session
lane when the project's `neverSleep` is set and none is live
(`sleepPrevention.fnEnsureSessionLaneForClaim`, under the container's
mutation lock so two claims cannot both spawn). The liveness check is
what keeps a tab reload from churning a process and what lets the new
hub adopt a keep-alive a crashed one left. Saving `neverSleep` from the
dashboard starts or stops the lane of a held, running container at
once, and a reaper stops any session lane whose container is no longer
running.

Two more things the keep-alive registry can now say. Every
`caffeinate` vaibify launches is appended to a spawn ledger beside the
pid files (`~/.vaibify/caffeinate/spawnLedger.json`, keyed by pid,
holding the registry name and the instant the spawn returned, pruned
of dead pids on every append and read, capped as a backstop). A pid
file names the keep-alive a registry currently holds; the ledger is
what lets vaibify PROVE that a `caffeinate` no registry holds is one
it launched, by pid plus start clock, and not the researcher's own
`caffeinate -s`. The kill rule for any later removal is stricter than
liveness: a readable start clock matching the ledger AND a command
name of `caffeinate` (`keepAliveManager.fbCaffeinateIsProvablyOurs`),
because the liveness check answers "alive" when the clock is
unreadable, which is enough to leave a process alone and not enough
to kill it. And there is exactly one host probe for `caffeinate`:
`processLiveness.flistEnumerateProcessesNamed`, which the docker-status
sleep hint and the remnant scanner both read, so they cannot disagree
about what runs.

### What survives what (measured, 2026-08-29)

Run against a live daemon (colima) rather than reasoned about, because
neither reading the code nor reasoning settles it:

- **An in-container exec survives the death of the client holding its
  stream.** SIGKILL the process that called
  `exec_start(stream=True)`; the exec keeps running, reparented to the
  container's init, and keeps writing its output inside the container.
- **Its outcome remains recoverable.** `exec_inspect` on the exec id
  answers `Running` while it runs and settles with the real
  `ExitCode` afterwards, to a *different* client than the one that
  started it. This is why the durable-task launch journals the exec id
  **before** `exec_start`: the journaled id is a probeable handle, and
  the experiment is what makes that worth relying on. Every command a
  synchronous, lock-held or durable carrier admits is journaled the
  same way (`mutationAdmission.fdictBeginJournaledCommandExec`), never
  through the one-call `exec_run`. The carrier's own record names the
  hub as its holder, and the hub's worker finishing, or the hub
  exiting, says nothing about a command that worker started and gave
  up waiting on: only the command's own record, probed against the
  daemon, can.
- **What is lost is the stream, not the work.** Re-attaching with
  `exec_start` on an already-started exec yields no output. A hub that
  died mid-run can learn *that* and *how* its step finished; it cannot
  recover the lines it was not there to read.
- **A terminal-backgrounded job survives too** — both a plain `&` job
  and a `setsid` one — and so does the interactive shell itself. The
  `setsid` job reparents to the container's init and carries its own
  session id, which is precisely the descendant no process-group
  prover can see.
- **The daemon prunes finished execs** from a container's `ExecIDs`,
  so the list is a live set rather than an accumulating log. Each id
  is still confirmed through `exec_inspect`, because the pruning is
  observed behavior of one daemon while `Running` is a stated one.

The practical reading: **a hub restart does not stop a run.** It stops
vaibify *watching* the run. Anything that must survive a restart has
to be recoverable from the journal and the filesystem, never from the
hub's memory.

### PID-reuse-proof staleness

When a server dies uncleanly, its slot and lock files survive. The
slot and lock registries share one reaper
(`pidFileRegistry.fnReapStaleFilesIn`, with `containerLock` and
`sessionRegistry` supplying the per-schema staleness predicate) that
decides whether a leftover file belongs to a dead holder. A bare
`os.kill(pid, 0)` existence
check is **not** sufficient: after the holder exits, the kernel can
hand its PID to an unrelated process, and the existence check then
reports the stale claim as live forever. In the incident that
motivated this design, a recycled PID defeated both reapers, so a dead
hub's container lock was never cleared and the container read "in use"
indefinitely.

`processLiveness.fbIsProcessAliveSince(iPid, sClaimIso)` closes the
gap. Every slot and lock payload records its holder's start time
(`sStartedIso`). The check reads the live process's start time from
its elapsed time, `ps -o etime=` (POSIX, so present on macOS and
Linux, unlike `etimes`), subtracts it from now in UTC so no local time
zone enters the answer, and treats a process that started *after* the
recorded claim (beyond a small tolerance) as a recycled PID -- hence
dead and reapable. The probe degrades safely: an unreadable start
time, an absent claim, or a legacy payload without `sStartedIso` all
fall back to the bare PID-existence check, so a live genuine holder is
never reaped. No new dependency is introduced; the probe shells out to
`ps`, which is present on both platforms.

That fallback is safe only for LEAVING a process alone. A decision that
SENDS a signal asks `processLiveness.fbIsProcessProvenSince` instead,
which answers True only when the process exists, its start clock was
read, and the claim parses and predates it. An unreadable clock (a
`ps` that is missing, denied or slower than its timeout) or an
unrecorded launch time therefore refuses the keep-alive stop and the
Cancel of a host run, rather than authorizing a SIGTERM or SIGKILL of
whatever wears the number now.

The `vaibify sessions` CLI (see [Advanced Installation](install.md)) is the
host-side enumerator over these same files -- the analog of
`jupyter server list` / `jupyter server stop`.

### Two locks per name: who is using it, and who is changing it

The session lock, `~/.vaibify/locks/<name>.lock`, says which hub is
USING an environment. It was never the right tool for keeping two
operations that change what a name OWNS apart: CLI `vaibify start`
created and started a container under no lock at all, `destroy`
removed volumes under none, and a rename would have had nothing to
exclude them with. The lifecycle lock,
`~/.vaibify/lifecycleLocks/<name>.lock`
(`containerLock.ffileTakeLifecycleLock`), is held by every operation
that creates or removes the name's container, volumes or image tags,
or rewrites its registry entry: CLI and dashboard start and stop,
destroy and deletion, build, the pinned-image tag, conversion,
promotion, repair, the reconcile stop and rename. It is taken
non-blocking, so it cannot deadlock, and a refusal names the operation
in progress. Three properties hold it honest. It lives in its own
directory, because `<name>.lifecycle.lock` beside the session locks
would BE the session lock of an environment named `<name>.lifecycle`.
Its files are never unlinked: unlinking a file whose `flock` is held
lets another process lock a new inode at the same path, which is the
race the lock exists to close. And no container may mount it, or the
session locks, the pending journals or the registry (the bind-mount
denylist), because a container that could delete one would defeat the
operation it guards. `tests/testLifecycleLock.py` scans the package
for every call of a lifecycle primitive and fails on one not under the
lock, a helper all of whose callers hold it, or an allow-listed reason.

### Renaming an environment is one transaction

A name keys a container, two volumes, an image repository's tags, a
`vaibify.yml` field, several host files (`gui/environmentResources`,
the one list deletion reads too) and a registry entry. Docker can
rename none of the volumes, so a rename COPIES them, as root, in the
one disposable profile that runs as root (ruling D13; the
volume-copier entry in `disposableSpecification`), and verifies each
copy by a content manifest of every entry before the original goes.
The transaction (`gui/environmentRename`) follows the containerization
commit's precedent: both names' lifecycle locks and session flocks held
throughout; a durable journal of the original `vaibify.yml` bytes and
every Docker identity written before the first change
(`config/pendingRenames`); each new volume labeled with the
transaction id and each new tag pointed at a journaled image ID, so a
rollback removes only what this rename made; each host file's intent
journaled before it moves; then ONE registry write that renames the
entry and stamps it with the transaction. That write is the commit
point. Recovery, at hub startup and from `vaibify reconcile`, decides
committed-or-not from the registry alone and which files moved from
the filesystem; the journal's stage is for display, and nothing
branches on it. A state that is neither committed nor cleanly
uncommitted, or a `vaibify.yml` that is neither the original nor the
rename's rewrite, is left exactly as found and reported, because
guessing could lose data. A rename is refused on a daemon another
machine might share. `tests/testEnvironmentRename.py` injects a crash
on both sides of every step and bookkeeping write and requires one
complete environment, under one name, after recovery.

## The hub's reapers run on one cadence and record what they did

A *reaper* deletes garbage the hub can prove is garbage: a container
lock no process holds, a credential file no container mounts, a
shadow-rerun lock nothing flocks, a terminal whose owning hub is dead.
`vaibify/gui/remnantReapers.py` owns the registry. Each reaper is a
synchronous function of the route context that returns one shape,
`{iRemoved, sOutcome, sReason, sRemedy}`, where `sOutcome` is one of:

- `ran` — the reaper did its work; `iRemoved` counts what it deleted.
- `forbidden` — the reaper declined because it could not establish
  the proof it acts on (the daemon could not list mounts, say).
  `sReason` says what was missing and `sRemedy` what restores it.
  Declining is the SAFE direction: a sweep that proceeds with an empty
  protected set deletes files a live container still mounts.
- `failed` — the reaper raised. The exception is logged, the other
  reapers still run, and `sRemedy` names the log.

A pass runs every reaper in a worker thread, one after another (several
of them take the same flocks and journal lock), and records each
outcome in `app.state.dictReaperHealth`, with one INFO line per reaper.
The first pass is a task created by a startup hook, so it never delays
readiness; the loop repeats it every ten minutes, or at once when a
rescan is requested (`fnRequestRescan`). While a pass is in flight a
claim refused as busy carries a sentence saying so, because the busy
work it met may be exactly what the pass is ending.

Three startup sweeps stay AWAITED startup hooks rather than reapers on
the loop, because each must finish before the hub serves: the
stale-lock reap, the host-scratch sweep and the abandoned-spool sweep.
They run in a thread and record through the same registry, so the
health block covers them too.

The orphaned-terminal reaper is the stale-lock reap with Docker and a
terminator. A terminal record holds no hub pid; owner death is known
only from the container flock, and a FREE flock is proof of it (a hub
holds the flock while it owns the container, release drains terminals
first, and lock release keeps the flock while live records remain).
Under a free flock, between taking it and resolving the journal, the
pass rebuilds each Docker terminal record that learned its group and
ends it through `terminalContainment.fdictTerminateAndProveRecord`,
the one exit every terminal record has, so it settles on a proven
empty group or quarantines. Never inside the resolve: the journal's
write lock is not reentrant, and settling takes it again. A record
already quarantined, or one without a group, is left to
`vaibify reconcile`. The awaited startup reap keeps its Docker-less
call, and the registry poll never terminates anything.

**The scanner lists what the reapers cannot prove, and says how sure
it is.** `remnantScanner.fnRunRemnantScan` runs last in every pass
and classifies into three tiers, worded by the server and rendered
verbatim: *proven* (vaibify launched it, by pid plus start clock in
the keep-alive spawn ledger, or it is a plain fact such as a container
created without `--init`), *possibly* (an interactive session nobody
recorded, since its originator is unknown; a `caffeinate -s` not in
the ledger, since the docker-status hint tells researchers to start
one themselves), and *unknown* (a question the scan could not answer,
listed with nothing to remove). Two cross-checks keep a session
honest: the daemon's running TTY execs minus the journaled exec ids
must equal the session leaders found, or the container reports
"sessions could not be attributed" and lists none; and a container
whose records are still discovering their group, whose drain is in
flight, or whose flock another live hub holds lists nothing (peer-hub
safety: the other window owns whatever runs there). Every Docker read
is bounded by the memory sampler's deadline, and nothing here runs on
a request path. Removal (`routes/remnantRoutes.py`) re-verifies each
item's identity live, a session by pid and start clock, a keep-alive
by pid and start instant, a container by id and status, and acts only
through the named authorities; an item that no longer matches is
refused as already gone. An item id is a digest of category and
identity, so it survives a rescan that finds the same thing and dies
with the thing it named.

The shadow-rerun lane lock (`shadowRerun._fcontextHoldShadowLaneLock`)
is unlinked on release while its flock is still held, after an
inode re-check that mirrors the container lock's: a lock taken on an
inode that was unlinked between the open and the flock excludes
nobody, and two reruns would sweep each other's containers. A reaper
removes the backlog of empty shadow lock files nothing holds, taking
each one's flock before unlinking it, and leaves `state-*.lock` alone.

The record exists because of a reaper that did not run. The
credential-file sweep called `.containers.list` on a connection class
that has no such attribute, swallowed the `AttributeError`, and
silently did nothing for weeks while its unit test passed against a
fake shaped like the Docker SDK client. A reaper that cannot run must
now say why, and a reaper that is absent from the health block has
not been registered.

## Host mode: the same hub, a different substrate

A project is either **containerized** or **host**. A host project has
no image, no container and no volume: its pipeline runs directly on the
researcher's machine, in the directory they registered. It exists
because the image build ends most first encounters with vaibify before
they begin (see [Vibe Coding Scientific Software](vibeCoding.md) for the stance, which is
that the container remains the default and the destination).

Almost nothing above changes, and that is the design. The ownership
model — flock, lease, two-tab arbitration, orphan and expiry, transfer
— was already Docker-free and name-keyed, so it is reused whole. The
mutation boundary is reused whole. The journal is reused whole, with
one new record kind. What is swapped is the *substrate*, at exactly one
seam.

**The seam is the connection object.** `dictCtx["docker"]` holds a
`ConnectionRouter` that dispatches per call on the resource id every
call site already passes: a Docker container id routes to
`DockerConnection`, a registry name that names a host project routes to
`HostConnection` (`vaibify/host/hostConnection.py`), which implements
the same duck-typed surface against `subprocess` and `os.*`. The
router's twelve delegations are explicit rather than a dynamic
`__getattr__`, so the capability inventory can read them. A host-path
*fork* of the workflow manager was tried once (the withdrawn
`director` module) and abandoned: swap the connection, never fork the
path handling.

**Every host subprocess is gated and journaled, with no exceptions.**
The child is spawned suspended behind a stdin gate in its own session;
a `host-exec` journal record carrying its recycle-proof identity (PID,
process group, in-flight stamp) is persisted and identity-gated; only
then is the gate released. A crash at any point leaves an *identified*
record rather than a process nobody can name. This is the host
analogue of Docker's `exec_create → journal → exec_start` split, and it
is what makes the quiescence claim — "every process vaibify started has
exited" — sayable at all. The record carries a bounded operation label
(`pipeline-step:A03`, `git-status`), never command text, because the
journal's schema allowlist admits no commands.

**What that claim is NOT.** A command can `setsid` out of its process
group, and nothing in the journal can see it. Host mode therefore never
says "nothing is running"; it says what it can prove, in the quarantine
copy, in the Cancel confirmation, and in the CLI. This is the same
boundary the interactive terminal was withdrawn over.

**Cancel signals a recorded group, never a matched name.** The
container lane greps its own process table, which is safe there
because the whole table belongs to vaibify. On the host that same
sweep matches the researcher's editor. So the host lane signals only
process groups it journaled, and only while the recorded identity is
still *provable* — a PID that vanished may have been handed to
something else. An unprovable record is reported and routed to
reconciliation, never guessed at (`vaibify/host/hostCancellation.py`).

**Two quarantine exits, and they are not the same act.** A container's
break-glass stops the container first, so clearing the marker
afterwards rests on something proven; it refuses a host project by
name. A host project instead has `--terminate-recorded`, which signals
the journaled groups and re-runs the proof, and — for a marker too
damaged to parse — `--abandon-host-journal`, which proves nothing and
says so. Abandonment writes an attributable audit entry (project name
*and* canonical directory, marker sha256, UTC timestamp, host uid and
session) beside the journal, appended and fsynced **before** the marker
is unlinked and idempotent by marker hash, so "a marker abandoned with
no record of who abandoned it" is unreachable rather than unlikely.

**Four capabilities are given up by name.** PROOF Level 3 is defined
by a pinned image; Supervised attribution is only honest when vaibify
mediates every path to the files; the agent lane does not exist,
because on the host the agent *is* the user and `bAgentSafe` has no
discriminator left; and the Agent Council is refused, because it
grounds its claims by building a disposable container and proving it
gone, which a host project has none to create. Each is refused at its
own door with a message naming the mode, rather than degrading into a
misleading cascade.

**Which root, asked per resource.** `/workspace` was written as a
constant wherever code needed "the root this project's files live
under", because until host mode there was only one answer.
`vaibify/gui/projectRoots.py` asks the question instead, and answers
it twice over: `fsResolveProjectRoot` for a project's own files, and
`fsResolveScratchDirectory` for the ephemeral ones — the throwaway
program an introspection runs, the DOT source a diagram is rendered
from, the file a credential passes through. A container's scratch is
`/tmp`, disposable by construction; a host project's is a private
0700 directory under the diagnostics subtree, which is the only
ephemeral root its path guard admits. The container answer is passed
in at every call site rather than known here, so this module never
becomes a second authority on what those roots are.

**Which keyring: the host's, for both kinds of project.** Since
2026-10-29 a Zenodo token lives only in the researcher's own OS
keyring, in an active slot named for the project's registry identity
and the instance (`vaibify/config/zenodoTokenSlots.py`), which is where
Overleaf's token already went in both modes. Since the same date every
Overleaf operation runs on the host too: the push stages the figures
out through the confined reader and commits in process
(`overleafSync.ftPushFiguresToOverleaf`), and the pull clones on the
host and lands the sources through `fnWriteTreeViaTar`, so the
in-container `overleafSync.py` copy is no longer executed. Every Zenodo operation runs on the host
too (`syncDispatcher.ftResultArchiveToZenodo` streams the files out
through the confined reader), so the container keyring holds no token.
A token an older container still holds is moved out at connect by
`vaibify/gui/zenodoTokenMigration.py`: staged pending with a verified
read-back, deleted only once that is recorded, validated on the host,
and activated only by the researcher's decision.

**Paths.** Every direct path argument and working directory is
validated against exactly two roots — the project directory and the
project's `~/.vaibify/tmp/host-diagnostics/<digest>/` scratch subtree —
with symlinks resolved before containment is checked. It defends
against hostile wire input; it deliberately cannot see paths embedded
inside opaque workflow shell text, and the warning modal owns that
disclosure. Windows is refused outright: there the `bash -c` command
composition and the POSIX guards weaken silently rather than failing.

## Container mutations announce themselves

The section above says a container is owned by one session at a time
and that ownership can be handed over. That is only half a guarantee.
The other half is that a hand-over must not commit while the previous
owner's work is still running -- and until the 2026-08 migration,
nothing enforced it.

The concrete failure: "clean outputs" started a `rm` on a worker thread
that nothing tracked, and answered immediately. A hand-over arriving a
second later asked "is anything running in this container?", saw an
idle container because the delete was invisible, and committed. The new
owner then held a container quietly deleting the previous owner's
files, and neither session was told. On a single desktop this is not
two researchers fighting over a server; it is the in-container AI agent
and the dashboard acting at once, or a researcher reclaiming a
container after a reload.

**The carrier is the thing that makes work visible.** A route that
mutates a container opens an admission through
`vaibify/gui/commitCarrier.py` around each logical mutation, in one of
three shapes:

| Mode | Shape | Used when |
|---|---|---|
| (a) synchronous | linearized commit plus journal transition, inside the request | one bounded write, e.g. saving `project.json` |
| (b) lock-held | holds the container mutation lock for the worker's whole lifetime, and registers what it is doing | work that crosses a thread boundary or runs long -- a delete, a push, a test run |
| (c) durable | registers the work before the response returns | a background job the request does not wait for |

Mode (b) registers an operation kind and target, because an
`asyncio.Lock` knows only that it is held: a refusal that can only say
"busy" tells a researcher nothing. A run arriving while a mode-(b)
worker holds the drain is refused at dispatch and told which operation
holds it, rather than queued behind it -- and that refusal deliberately
does not offer the Kill button, because Kill stops a pipeline action
and does nothing to a carrier worker.

**A declaration authorizes nothing.** `routeScope.ffnDeclareCarrierMode`
stamps intent from a closed set (`typed-read`, `mode-a-synchronous`,
`mode-b-lock-held`, `mode-c-durable`, `lifecycle-transaction`,
`separate-authority`); a route may carry several, because a handler
that writes synchronously and then starts durable work is a real shape.
The stamp routes the request to a branch with **no** admission, so the
handler must open one per mutation. Forget one and the primitive raises
`MutationNotAdmittedError`. **That refusal is the proof** -- a
decorator that pre-admitted the handler would delete it, which is the
`bAgentSafe` mistake one level up.

Three rules follow from what the migration found, and each exists
because the obvious alternative was demonstrated wrong.

**A refusal is not an I/O error.** `MutationNotAdmittedError` and
`CommitRefusedError` derive from `ControlPlaneRefusalError(Exception)`,
not `PermissionError`. They used to subclass `PermissionError`, which
reads well and is an `OSError` -- so all 85 `except OSError` /
`except PermissionError` clauses in the package swallowed them,
including a dozen written to answer conservatively when a file cannot
be read. That is how a carrier refusal came to silently DOWNGRADE a
workflow's reproducibility badge.

**A carrier worker must not raise an expected refusal.** A worker that
raises poisons its journal record and quarantines the container until
`vaibify reconcile`. An expected 4xx or 502 -- a duplicate project
name, an unreachable git remote, a bad step index -- is carried back as
a value through `routeContext.fdictCarryARefusalBackInsteadOfRaising`
and re-raised outside, after the record settles. A genuinely
half-finished write still poisons, correctly: nobody knows what state
it left behind. Deciding which is which is done by reading the
failure paths, never by inferring from the shape.

**A typed read is exempt only inside its adapter.**
`DockerConnection._ftRunTypedRead` is the single grant point. It
takes an operation name from a fixed table plus a path or a flat
sequence of paths, and BUILDS the command; it never accepts one. That
distinction is what keeps the carve-out from becoming a general bypass.

**An upload is received before it is carried.** The streamed upload
(`vaibify/gui/routes/uploadRoutes.py`) is mode (b), and the order inside
it is the contract. The route class authenticates the researcher and
binds the request to the container's current owner, and every name and
path is checked, before the handler reads a body byte; the in-container
agent is refused here and keeps its repository-confined base64 route.
The body is then spooled to a private file under `~/.vaibify/tmp/uploads`
and hashed as it arrives, because the write-ahead journal records the
sha256 of the bytes it is about to write and a stream's hash is known
only when it has ended. A host project spools too, for the same reason;
only the spool's disk differs. The request is bound to its owner a
second time at the commit, since a spool can take minutes. The carrier
then records `file-write` with the expected and prior hashes and copies
the spool into place through the confined writer, so the lock is held
for the copy and never for the researcher's network. A file the upload
replaces that changed while the carrier waited is not replaced (the
prior hash is read again inside the worker). "Already exists" (409) and
"disk full" (507) are carried back as answers rather than raised: the
writer removed its temporary file and left the old one, so the
container's state is known and quarantining it would take a working
container out of service. The free-space check is an upfront check, not
a promise: for a container the destination is Docker's volume, inside a
virtual machine whose disk sits on the host's, and whether the two draw
on one pool cannot be read from outside. Downloads are the mirror image
and carry no carrier at all: a read mutates nothing, so
`downloadRoutes.py` streams from fixed read programs that run as the
container user and walk the path without following a link they were not
told to (`vaibify/docker/confinedRead.py`).

**Scope, stated so the record is not read as more than it is.** The
migration was scoped to the routes that mutate. 83 of 130
container-scoped routes are declared; the 46 read-only ones stay on the
legacy ambient admission by decision (2026-08-05), so
`SET_ROUTES_AWAITING_CARRIER_MODE` bottoms out at 46 rather than empty.
Read-only routes cannot cause the hand-over failure; declaring them
would have caught a *future* mistake where somebody adds a write to a
shared helper, which is worth having and was not worth the remaining
cost.

**Nothing here is verified by the ordinary route tests.** 27 test files
define a `fnWriteFile` mock and none of them consults the admission
gate, so "forget a carrier and the primitive raises loudly" is true of
the real `DockerConnection` and false of every route test -- a migrated
route with its carrier call deleted outright passed its whole test
file. `tests/testCarrierMigratedRoutes.py` is the verification path: a
double that calls the same gates, under the same primitive names, at
the same points the real connection calls them, recording the live
admission MODE at each. It asserts the mode, never merely that nothing
raised, because "no exception" is equally true of a route riding the
ambient mint.

## Python backend

The backend lives under `vaibify/gui/` and is organized into four
layers by responsibility. Run `python tools/listModules.py vaibify/gui`
for the current module list with `__all__` exports and docstring
summaries.

### Application layer

- `appFactory.py` — the FastAPI app factory: `fappCreateApplication()`
  builds the app, wires the lifespan hooks and registers the routes.
- `pipelineServer.py` — Pydantic models, shared utilities and WebSocket
  dispatch, and the re-exports the route modules import. Routes are
  delegated to the `routes/` package.
- `routeContext.py` — typed `RouteContext` wrapper for the `dictCtx`
  dict. Provides both attribute access (`dictCtx.docker`) and dict
  access (`dictCtx["docker"]`).
- `remnantReapers.py` — the registry of cleanup jobs, the pass that
  runs them on a cadence, and the record of what each one did. The
  scan runs last in every pass.
- `remnantScanner.py` — classifies what the reapers could not prove,
  with evidence and a tier, into the cached result the remnant routes
  read with no I/O.
- `cliShellContainment.py` — the `vaibify connect` and `vaibify verify`
  shells: wrapped, recorded on the host, ended with proof on exit, and
  reaped once their CLI is provably dead. A seam module beside
  `terminalContainment.py`.

### Route modules

Route modules live under `vaibify/gui/routes/`. Each file matching
`*Routes.py` exports an `fnRegisterAll(app, dictCtx)` function that
registers its endpoints on the FastAPI application at startup.
`routes/__init__.py` imports every route module eagerly so that import
errors surface at startup rather than on first request.

Two route modules deserve a mention because their names do not fully
give them away:

- `pipelineRoutes.py` — pipeline state, kill, clean, acknowledge,
  file-status polling, test markers. This is where the polling
  endpoint lives.
- `syncRoutes.py` — Overleaf, Zenodo, and GitHub push and pull; the
  thin HTTP layer over `syncDispatcher`.

Run `python tools/listModules.py vaibify/gui/routes` for the current
list and each module's public API.

### Domain modules

These carry the core execution logic:

- `pipelineRunner.py` — pipeline step execution orchestrator. Public
  API: `fiRunAllSteps`, `fiRunFromStep`, `fiRunSelectedSteps`,
  `fiVerifyOnly`, `fiRunAllTests`.
- `pipelineUtils.py` — deliberate leaf module with zero intra-package
  imports. Contains `fsShellQuote` and all `_fnEmit*` event helpers.
  Exists to break circular import cycles. Do not add imports from
  `vaibify.gui` to this file.
- `pipelineValidator.py` — preflight validation (directory exists,
  scripts exist).
- `pipelineLogger.py` — logging callbacks, log file writing, state
  updates during execution.
- `pipelineTestRunner.py` — test execution within pipeline runs
  (per-category, legacy format).
- `interactiveSteps.py` — interactive step pause/resume/complete
  protocol.
- `pipelineState.py` — pipeline state persistence to each project's
  `<project repo>/.vaibify/pipeline_state.json` (see "One container,
  several projects").
- `workflowManager.py` — project CRUD, variable resolution, step
  references, dependency graph. Uses `posixpath` because it operates
  on container paths. Its save path splits the merged in-memory dict
  three ways: the declared definition to `project.json`, per-machine
  runtime state to `.vaibify/state.json` (`stateManager.py`), and
  push/archive-produced bookkeeping to the `.vaibify/syncStatus.json`
  sidecar (`reproducibility/syncBookkeeping.py`) — see "project.json
  is a definition" below.
- `fileStatusManager.py` — file-status polling, mtime tracking, step
  invalidation, verification freshness. The formal verification state
  machine is documented in its module docstring.
- `testStatusManager.py` — test result recording, aggregate state
  computation, test file cleanup.
- `fileIntegrity.py` — SHA-256 script hashing, path normalization,
  change detection.
- `syncDispatcher.py` — sync operations (Overleaf, GitHub, Zenodo),
  DAG visualization, test marker commands.
- `scriptChangeEvidence.py` — whether a step's scripts are the ones its
  sign-off and its last run saw (see "A script is judged by its bytes
  once a sign-off has recorded them").
- `stepDependencyScan.py` — the scan for undeclared dependencies, its
  results in hub memory, and the flights that run it.
- `dependencyEdges.py` — what each poll tells the dashboard about every
  dependency edge.
- `testMarkerContract.py`, `testCommandCoverage.py`,
  `testCategoryVerdict.py` — the one reading of a test marker into
  category states, whether a declared command runs each test file, and
  the derivation the poll and a test run share.
- `supersededTests.py` — which earlier test files a regeneration
  replaces, and which of them may be removed. The delete itself is
  `vaibify/docker/confinedRemove.py`, the delete-side twin of the
  confined write.

### Test generation modules

Vaibify attempts to generate tests deterministically from data. The
following files control test generation:

- `testGenerator.py` — orchestrator for test generation. Re-exports
  all symbols from the five modules below.
- `testParser.py` — Python syntax validation, import repair, code
  extraction. Zero intra-package imports.
- `dataPreview.py` — file preview generation (numpy, HDF5, text).
- `conftestManager.py` — the fixed `conftest.py` loader, the marker
  plugin template it loads from `.vaibify/pytestPlugin/`, and the
  refresh that deploys both.
- `llmInvoker.py` — Claude API calls, prompt building, `CLAUDE.md`
  management.
- `templateManager.py` — template hashing, test code builders,
  template constants.
- `introspectionScript.py` — builds a self-contained Python script
  (as an f-string) that runs inside Docker containers to introspect
  data files. Intentionally duplicates format-handling logic from
  `dataLoaders.py` because container scripts cannot import from the
  host.
- `dataLoaders.py` — dispatch table mapping file extensions to loader
  functions. Used both at runtime and embedded in generated test code
  via `fsReadLoaderSource()`.

### Other modules

- `commandUtilities.py` — script path extraction from commands.
- `dependencyScanner.py` — code dependency analysis for scripts.
- `registryRoutes.py` — project registry API.
- `terminalSession.py` — PTY bridge for the terminal WebSocket.
  Constructed only by `routes/terminalRoutes.py`, after the ownership
  gate (see `AGENTS.md`, "The terminal serves containers, and costs
  the quiescence claim").
- `resourceMonitor.py` — container CPU and memory stats.
- `figureServer.py` — small utility; see source.
- `setupServer.py` — removed. The setup wizard is the single module
  `vaibify/install/setupServer.py`, which carries the same request
  guards as the dashboard (the loopback Host check, a per-browser
  credential redeemed from a one-time launch capability, and the
  security headers) and is bound to loopback alone.

## Dependency graph

```
pipelineUtils (leaf — zero intra-package imports)
commandUtilities (leaf)
pipelineState (leaf)
figureServer (leaf)
testParser (leaf)

workflowManager          <-- most modules depend on this
fileIntegrity            <-- pipelineRunner, fileStatusManager, syncDispatcher
pipelineValidator        <-- pipelineRunner (re-export)
pipelineLogger           <-- pipelineRunner (re-export)
pipelineTestRunner       <-- pipelineRunner (re-export, 1 deferred import back)
interactiveSteps         <-- pipelineRunner (re-export)

pipelineRunner           <-- pipelineServer, route modules
fileStatusManager        <-- pipelineServer (re-export)
testStatusManager        <-- pipelineServer (re-export)
syncDispatcher           <-- route modules

pipelineServer           <-- app entry point, imports everything
routes/*                 <-- imported by pipelineServer via routes/__init__.py
```

The `vaibify/gui/` graph above is acyclic at module load time. One
deferred import remains in it: `pipelineTestRunner` defers importing
`_ftRunCommandList` from `pipelineRunner` to avoid a cycle
(`pipelineRunner` eagerly re-exports `pipelineTestRunner`).

It is not true of the whole package. `vaibify/docker/__init__.py`
and `vaibify/docker/imageBuilder.py` import each other at load time:
`imageBuilder` takes `fnRunDockerCommand` from the package, so the
package imports `fbImageExists` from `imageBuilder` only after
defining that function. The late re-export at the foot of
`__init__.py` is what makes the cycle work; do not move it above the
definition. Function-local imports add many more edges than this
diagram shows.

## Re-export pattern

Several orchestrator modules re-export symbols from their extracted
child modules for backward compatibility:

- `pipelineRunner` re-exports symbols from `pipelineValidator`,
  `pipelineLogger`, `pipelineTestRunner`, `interactiveSteps`, and
  `pipelineUtils`. (`pipelineState` is imported as a namespace
  module, not re-exported symbol-by-symbol.)
- `pipelineServer` re-exports from `fileStatusManager` and
  `testStatusManager`, plus lazily via `__getattr__` from route modules.
- `testGenerator` re-exports from `testParser`, `dataPreview`,
  `conftestManager`, `llmInvoker`, and `templateManager`.
- `syncDispatcher` re-exports from `fileIntegrity`.

All modules declare `__all__` to make the public API explicit. Callers
should migrate toward importing from canonical modules directly; the
re-export shim exists for backward compatibility with the pre-refactor
layout.

## Verification state machine

Each project step carries a `dictVerification` dict. The formal state
machine is documented in `fileStatusManager.py`'s module docstring.
Key fields:

- `sUnitTest` — `untested | passed | failed`, set by the test runner.
- `sUser` — `untested | passed | failed`, set by the researcher
  clicking the UI badge.
- `sIntegrity`, `sQualitative`, `sQuantitative` — per-category test
  results.
- `bUpstreamModified` — `True` when an upstream step's outputs changed.
- `listModifiedFiles` — list of changed output paths, set by polling.
- `dictUserVerifiedScriptHashes` — the bytes of the step's command
  scripts as they were at the sign-off, recorded as evidence beside the
  attested outputs; see "A script is judged by its bytes once a
  sign-off has recorded them" below.

State transitions:

- Step executes → `sUser` resets to `untested`.
- Data file changes → `sUnitTest` resets to `untested`.
- Plot file newer than `sLastUserUpdate` → `sUser` resets to `untested`.
- Upstream changes → `bUpstreamModified = True`, `sUnitTest` →
  `untested`.

This state machine is load-bearing for the dashboard's honesty
guarantee: the GUI must always reflect the true state of the project.
See the relevant trap in [../AGENTS.md](https://github.com/RoryBarnes/Vaibify/blob/main/AGENTS.md).

## Two PROOF-level truth systems

The backend computes the reproducibility ladder (PROOF L1–L3) in two
deliberately different shapes, and misreading one as the other is the
most likely way to misjudge the dashboard:

1. **The scalar aggregate** — `levelGates.fiProofLevel` /
   `fbAtLeastLevelN`. Strictly additive over the whole project: L1
   requires every step's L1 blockers clear, L2 requires L1, L3
   requires L2. This is "what level is this project at," and it is
   what the PROOF chip in the dashboard header renders. (Historical
   note: an early boolean `bVaibified` predated the ladder and meant
   what `fiProofLevel >= 1` means now; the v4 project migration drops
   the key on load, which is the excision mechanism — do not remove
   the migration.)

2. **The independent cell projections** —
   `fdictComputeStepLevelStates` (per step) and
   `fdictComputeWorkflowScopeLevelStates` (the Project header row).
   Each cell answers "which requirements *at this scope and level*
   are satisfied," with no propagation between levels or scopes. A
   step can honestly read L1 partial + L3 attained; that is a
   feature (the researcher sees exactly which rung needs what), not
   a contradiction.

The corollary that trips readers: **the Project row is not a summary
row.** Its cells cover only the requirements that attach to no single
step — L1: the repository exists; L2: sync-verify freshness plus
the arXiv criteria (only when an arXiv submission is recorded — the
arXiv claim is opt-in); L3: the envelope artifacts (pinned Dockerfile,
dependency lock, environment snapshot, reproduce script, attestation,
binary declarations) plus the published-envelope pair — the envelope
matches the GitHub mirror AND is present in the Zenodo archive
(2026-08-26, superseding a same-day GitHub-only ruling: GitHub is not
an archive, and within v1.0's closed world of two remotes "the
envelope is in the permanent archive" reduces to "the envelope is in
Zenodo"). The Zenodo verify consults every DECLARED record
(`dictRemotes.zenodo.listRecords` plus the primary), because Zenodo's
own GitHub integration archives code releases as separate records; a
file agrees with Zenodo when ANY declared record serves its bytes.
Deposits are immutable, so the Zenodo conjunct makes Level 3 a
release-time property — red through most of a project's life, green
at publication moments — which is judged correct: "reproducible"
describes a published artifact, not a state the working tree drifts
through. A Project-row L1 check above red step rows is
therefore a consistent display: the project-scope L1 requirement is
met while per-step L1 work remains, and the chip — the aggregate —
still says Level 0. The cell tooltips state this scoping.

Honesty floors inside the cell projection: a stale sync cache never
renders attained; a step to which no L3 criterion applies
(no declared paths, scripts, binary invocations, or randomness flag)
renders "not-applicable", never a vacuous attained; and per-step L3
counts every applicable criterion — the dominant-glyph design of the
blocker list does not flatten five failures into a 4-of-5 partial,
because the dominant entry carries `listFailingCriteria`.

"unknown" ranks BELOW "partial" (2026-08-25). It used to short-circuit
ahead of the counts, so one unknowable requirement erased every
requirement that was positively satisfied — a researcher whose GitHub
mirror had verified and whose Zenodo deposit never had was shown "?"
and read it as a lost result. Nothing was lost by moving it: the
never-attained floor above comes from the arithmetic, not from that
short-circuit, because `iSatisfied` counts only `bMet is True` and so
an unknown requirement already forces `iSatisfied < iTotal`. What the
short-circuit uniquely did was suppress known credit. "unknown" now
means what it says — nothing at this level is known to be satisfied
and something is unknowable — and the ⓘ breakdown distinguishes the
three marks per requirement (check / ⚠ / hollow circle = not
verifiable right now), so an orange cell never hides which of its
requirements is merely unchecked.

A step with no recorded activity splits on material evidence: when
none of its declared outputs exist on disk it renders "not-started"
(hollow circle — nothing yet); when at least one declared output is
on disk it renders "unassessed" (gray filled circle — material
present, assessment not begun). The discriminator is the poll's
`dictMaxMtimeByStep`, which has an entry only for steps whose
declared outputs were found in the container, so hours of compute
performed outside the dashboard stay visible as progress. The
"unassessed" state asserts only existence, never quality — it sits
below "none" on the ladder and never stamps a high-water mark.

## Level 3 grades a rerun; it does not demand identical bytes

Level 3 used to mean "a clean rerun in the archived image reproduces
every byte". That claim was true only on processors like the author's:
an archived image pins the software, but NumPy's bundled OpenBLAS picks
its kernel for the processor it finds, NumPy dispatches its vectorized
math the same way, and the thread count follows the cores. So the
claim is now an assessment (design D1). Integrity is exact -- every
published input unchanged before and after the rerun -- and agreement
is graded per output: byte-identical, or the author's published
comparisons passing over it. Byte identity is reported whenever it
holds and is never the criterion.

Three properties keep the assessment honest, and each is a way to turn
it back into a claim nobody earned:

* **One file grades both lanes.** The procedure (`rerunProcedure`) and
  the frozen policy (`comparisonPolicyV1`) render into
  `.vaibify/rerunAssessment.py`, which `reproduce.sh` runs and the
  dashboard's shadow lane renders afresh and runs; the bytes are the
  same for the same policy and workflow. A reproduction grades under
  the RECORDED policy, with vaibify's own copy of it, never the
  repository's: a published file is a thing the author could edit. A
  later fix is a new policy version, and an attestation made under an
  older one reads as history, true about what it checked.
* **Evidence is the tests' own JUnit reports**, each bound to its step,
  test file and command identity, with every planned command accounted
  for. A missing report, a skip and a command that never ran are named,
  never read as passes; a structural check can fail an output but never
  establishes agreement. The precedence that turns outcomes into a
  verdict is a table in the policy, worst first, so no later reader
  re-derives it.
* **The execution profile is frozen in the envelope.** The determinism
  question has one answer (`sRepeatabilityAnswer`, "speed" or
  "across"), and the server records the newest profile for it
  (`sExecutionProfile`). A rerun replays the envelope's recorded
  `dictExecutionProfile` rather than looking the answer up again. The
  processor is read FIRST, in a process that loads no math library, so
  the instruction floor is applied only where the processor can honor
  it; a probe then loads NumPy under exactly the settings the steps
  get. Every key a profile may set is on a closed allowlist, checked in
  Python and again in `reproduce.sh`'s own shell before anything is
  exported.

Production provenance (`outputProvenance`) is what lets a difference be
explained rather than guessed: each section that completes records the
outputs it wrote and the context it ran under, and only a completed
section relabels anything.

## Determinism was three questions (superseded)

The single question above replaced this ruling on 2026-10-17. The
history is kept because its two rules survived it: answering is the
criterion, and an answer lives in its own key rather than being
inferred from a value. The legacy keys are kept in old workflows and
read by nothing that grades.

Until 2026-08-30 the L3 determinism gate was an OR: any one of a BLAS
waiver, a pinned OpenMP thread count, or an Intel MKL mode satisfied
it. A project could therefore attest at Level 3 having answered a third
of the question — and the three are independent, since pinning a thread
count says nothing about whether last-digit variance is acceptable. The
researcher's ruling made them three requirements, each with its own row
and its own marker.

**Answering is the criterion, never a particular answer.** "I do not
accept last-digit differences", "the thread count is not fixed" and
"this project does not use Intel MKL" are complete, passing answers;
only silence fails. This is the Personal AI Configuration rule applied
to a second domain, and for the same reason: a gate that demanded the
permissive answer would push researchers toward waiving rather than
declaring, which inverts what it is for.

**Answers are recorded as their own keys, not inferred from values.**
`bAcceptBlasVariance: false` is what the old form wrote whenever it was
submitted with nothing ticked, so it means "unanswered" and "declined"
at once. Values cannot express consideration; only an answer key can.
An answer naming a pinned value must also CARRY that value — "threads
are fixed" with no count is half an answer and a rerun could not act on
it.

**The migration promotes only unambiguous legacy values** (schema v13).
A literal `true` waiver, a pinned thread count and a set MKL mode can
each only have come from a researcher choosing, so they become answers;
a `false` waiver does not, because promoting it would attest a claim
that may never have been made. Projects that pinned everything keep
their credit; projects that leaned on the OR find the remaining
questions open, which is the intended and honest cost of the ruling.
The legacy value keys are kept — they are what a rerun acts on, and
`vaibify reproduce` carries the block forward verbatim.

`workflowMigrations` spells the key names as literals because it may
import only leaf modules, so the relationship to the gate's constants
is PINNED by a test rather than trusted. A migrator writing an answer
key the gate does not read would promote nothing while reporting
success.

The researcher-facing wording lives beside the gate in
`LIST_DETERMINISM_QUESTIONS` and travels to the frontend on the poll.
It carries no schema keys: the previous copy showed
`bAcceptBlasVariance` to a scientist as if it were a word and left BLAS
undefined entirely, which is what made the section unusable.

## A requirement row shows the gate's verdict, never its own

A researcher declared their project had nothing non-deterministic, the
Reproducibility-rules row went green, and the Level 3 verification then
refused to start over that same requirement (reported 2026-08-30). Four
components, four different answers:

* The declare form submits `bAcceptBlasVariance: Boolean(checked)` with
  a null thread count, so pressing Declare with nothing ticked writes
  `{"bAcceptBlasVariance": false}` — a block that EXISTS and asserts
  nothing. `false` is not a waiver; it records that the researcher does
  *not* accept BLAS variance.
* The row painted green for any NON-EMPTY block, which that is.
* `fbWorkflowDeclaresDeterminism` — the gate — requires the waiver to be
  `True`, or a pinned `dOmpNumThreads`, or an `sMklCbwr`. It correctly
  refused.
* The audit reported "Workflow has no dictDeterminism block", which was
  false.

The repair is structural rather than a corrected predicate. The poll
now ships `bDeterminismDeclared` — the gate's own verdict — plus
`listDeterminismIssues`, and the row renders them. **A mirrored
predicate in JavaScript is a second authority on a question that has
one**, and this is what two authorities look like once they drift: not
a crash, but a screen that contradicts the machinery behind it while
every component is internally consistent. The same reasoning governs
the slug-contract mirror in `scriptUtilities.js`, which is allowed to
exist only because it is display-only and the backend enforces.

Two smaller rules fell out of the same session. A reason must describe
the shape the workflow is actually in — "no block" and "a block that
pins nothing" are different states and were reported identically, so a
researcher went looking for something they had just created. And a
refusal names its cause: `POST .../level3/verify` used to answer "open
the tab to see gaps" while holding the failing verifier list in the
frame that raised, which is the shape of refusal this product exists to
abolish.

## A script is judged by its bytes once a sign-off has recorded them

A sign-off attested output bytes and nothing about the scripts that
made them, so the only script rule the poll had was a clock: a script
whose mtime was later than the sign-off made the step read modified,
with the remedy "re-run". When the re-run reproduced the same outputs
the remedy could not work. The outputs matched the sign-off and left
the comparison, the script was still newer than the sign-off, and only
a new sign-off or a matching manifest cleared the step.

The rule lives in `scriptChangeEvidence.py`, and it rests on two
records, both in the per-machine `.vaibify/state.json`:

* **The sign-off's.** `stepRoutes._fnRecordUserVerifiedHashes` stores
  `dictUserVerifiedScriptHashes` at the same moment as the output
  baseline, hashed on the server and never taken from the client. It is
  a separate key on purpose: the key set of `dictUserVerifiedHashes` is
  itself compared, so a script filed there would become a covered file.
  A script that cannot be hashed is left out and the sign-off proceeds,
  because the record is evidence about the scripts, not what the
  researcher attested. No poll writes this key. A sign-off made before
  it existed has none and keeps the clock rule until the step is signed
  again.
* **The run's.** A run vaibify performs hashes the scripts of the
  sections it is about to execute before the first command, and hashes
  them again at the end. The record in the step's run statistics
  (`dictScriptHashes`) is kept per script. A script the run executed
  gets the bytes the run started from, when the run exits 0. A script
  it did not execute keeps the entry an earlier run gave it, so a
  plots-only run does not erase what a full run recorded for the data
  script. A script whose bytes moved during the run is listed in
  `listScriptsChangedDuringRun`, because the outputs of that run came
  from the earlier version and their newer timestamps would otherwise
  vouch for the edit. A run that fails drops the entries of the scripts
  it was to execute, and no others: it may have rewritten part of
  their outputs, and it cannot say which of its sections ran. The
  attestation rerun changes nothing, since it runs a shadow copy, and
  neither does an interactive step, whose commands vaibify does not
  execute: its statistics are written with no record and the stored
  one is kept.

Only a run writes the run's record. The step-update route accepts a
whole `dictRunStats` block from the browser, so
`workflowManager.fnUpdateStep`, which every client update passes
through, keeps the stored record whatever the update carries
(`pipelineUtils.fdictCarryRunScriptRecord`). A client could otherwise
plant a record, and an edited script that never ran would read as run;
or the page's own copy of the block, taken before a run finished,
would overwrite the record that run wrote. The forced run's reset of
the statistics keeps the record for the same reason.

For a `passed` sign-off that holds a script record, each script the
content rule can judge is then judged by content. It can judge a script
the record holds, or one whose hash this poll measured:

| Script now | Verdict |
|---|---|
| the recorded bytes | no claim, whatever its timestamp |
| recorded, and a hash this poll did not measure | no claim: only evidence of change counts |
| other bytes, which that script's last successful run started from | no claim; the content rule on the outputs decides |
| other bytes, edited during that run | the step awaits a re-run |
| other bytes, with an output of its own kind older than the script | the step awaits a re-run |
| other bytes, and the step declares no output of its kind | the step awaits a run from vaibify |
| other bytes, and none of the above | no claim: absence of evidence is not a change |

"Its own kind" is a data file for a data script and a figure for a
plot script, and never the other. A plots-only run redraws the figure
without running the data script, so a figure newer than an edited data
script is no evidence that the script ran. When the step declares no
output of the script's kind, no file can show it ran, and the run's
own record is the only evidence there is; without one the step awaits
a run from vaibify.

Every other script keeps the timestamp rule: one outside the
repository, or one the record does not hold and the poll could not
hash. The timestamp rule is skipped per script, for exactly the
scripts the content rule judged (`fsetScriptsJudgedByContent`). It was
once skipped for every script of a sign-off that held a record, even
an empty one, and a script nothing could hash was then watched by
nothing as soon as the step was signed off again.

So identical outputs after a re-run leave nothing stale, and different
outputs make the sign-off stale by the rule that already existed. The
status entry names what it found (`listScriptsAwaitingRerun`, each with
its evidence, and `listScriptsChangedSinceSignOff`), the Level 1 gate
reads those, and both ride its cache key with the rest of the script
status. The sentences follow the evidence. `script-stale` names the
script and says whether it changed after the outputs were made, while
the step was running, or with no record of the step running it; for
timestamp rows that name no script it names the files and what they
are newer than. A stale sign-off names the recorded script that
changed.

Both sentences ship beside what they describe, because a step shows
one blocker and any other can outrank these. The stale sign-off's is
`sStaleReason` in `dictSignOffByStep`. The script-stale one is
`sScriptStaleHint` on the step's script status
(`levelGates.fdictScriptStatusWithHints`, worded by the function that
words the blocker), and the page shows it and composes none. A
sentence written in the page once said "you edited this step's script"
whenever the status read modified, which is false of a stale data
file.

Five things not to undo:

* **The manifest shortcut never clears this verdict.** It exists so a
  fresh clone, where every mtime is "now", does not flag every step.
  Outputs that still match the manifest are exactly what an un-run
  script change leaves behind, so a verdict resting on content evidence
  is exempt from it in the status entry and in
  `levelGates._fbStepScriptStale`. Separately,
  `hashStaleness.fbStepHashesMatchManifest` now compares the step's
  scripts too: a script the manifest pins whose bytes differ suppresses
  nothing, and a script the manifest does not list changes nothing, so
  a manifest written before scripts were pinned reads as it did.
* **The poll pays nothing extra.** The scripts to judge join the poll's
  one hash request (`flistScriptPathsToHash`), and the rule reads every
  hash and time from that snapshot. It adds no container read of its
  own, and must not gain one per step.
* **The records move with the step.** Both are keyed by repo-relative
  path, so the rename cascade re-keys the sign-off's with the other
  verification maps and the run's in `_fnMoveRunScriptRecord`.
* **An output of the other kind is never evidence.** Do not restore a
  fallback from "no output of this kind" to "every declared output":
  that is how a plots-only run cleared a data script that never ran.
* **Nothing but a run writes the run's record.** Not a client update,
  not a statistics write that ran none of the step's commands, not the
  forced run's reset.

What the rule cannot see is stated in the user guide, because that is
where a researcher meets it: scripts a command does not name, and a
run made outside vaibify, which leaves no record and is known only by
the file times it moved.
`tests/testScriptChangeAgainstSignOff.py`,
`tests/testSignOffRecordsItsScripts.py`,
`tests/testRunRecordsItsScripts.py` and
`tests/testRunScriptRecordIsNeverTakenFromAClient.py` hold it.

## The dependency scan rescans itself, one flight at a time

The scan for undeclared dependencies ran when a project was opened and
when asked, and a scan is evidence only for the script bytes it read.
Any script edited during a session therefore left its step reading
"dependency scan not current", a state that ranks below the staleness
and test blockers, so it surfaced only after those had been cleared.
The remedy was a rescan, which involves no judgment, and the button
that offered it was built on a row the Level 1 section never drew.

A rescan is now the hub's job (`stepDependencyScan.py`). Each
not-current state carries a cause, and only one of them starts a scan:

* `changed` — a script's bytes, or the declarations the scan matched
  against, are known to differ. `fdictRescanChangedSteps`, called once
  per poll with the blockers that poll computed, rescans those steps
  and merges the result into the scan on file.
* `unreadable` and `scan-failed` — unknowns that a retry would only
  repeat. Retrying them on every poll is a storm, so they wait for the
  researcher's **Scan again**, `vaibify do rescan-dependencies`, or the
  next time the project is opened, and the row says why. An unreadable
  script was once reported as changed; nothing had been compared, so it
  is now reported as unread.
* `outside-repository` — a command names a script the project
  repository does not hold. The scan does not read it, nothing rooted
  on the repository could hash it, and no rescan changes that, so the
  row names the script and offers no **Scan again**: the remedy is to
  move the script into the repository or name one inside it. The
  command is part of what a scan read, so changing it reads `changed`
  and clears the state without a request.

A step the scan on file has never covered joins the same rescan. A step
added to an open project carries no scan and so makes no dependency
claim, which means no blocker will ever name it; once a scan of the
Project file has landed, `fdictRescanChangedSteps` asks for every step
that has an id and no scan. Each step a scan covers is recorded, scanned
or failed, so none is asked for twice.

A script is filed under its path inside the project repository, taken
from where the scan read it, because that is the root the gate hashes
it from. Keyed relative to the directory the repository sits in, a
script that a command named by absolute path was hashed at a path that
does not exist, read `changed` for good, and was rescanned every time
the spacing allowed. The poll's snapshot answers only for paths it
sampled in advance, so it hashes exactly the scripts the scans on record
read (`dependencyFindings.flistScannedScriptPaths`, the list the gate
itself asks for). A script the snapshot left out read `unreadable` for
good, and its own list named little beyond the Python scripts of data
and plot commands, so a shell script or a setup command's script was
one.

This is the one place a poll starts container reads, and four things
keep it honest:

* **The poll awaits none of them.** The scan is a background task kept
  referenced; the poll only reports whether one is running.
* **One flight per Project file.** Connect, the manual route and the
  poll all open a flight through one function. The poll starts none
  while one is in the air, and connect opens its flight when it
  schedules the scan rather than inside the task, because the poll that
  follows a connect runs before that task has run a line.
* **A late result does not land.** Each flight takes a token, and a
  finished scan stores its result and clears the running flag only if
  its token is still the newest for that file. Tokens come from one
  counter for the life of the process: the flight records are swept
  with their container's other caches, and a counter kept in the record
  restarted with it, handing the next scan the token of one still in
  the air. A scan that reads as
  abandoned (`F_SCAN_ABANDONED_AFTER_SECONDS`, evaluated when the flag
  is read, since a scan that never returns cannot clear it) stops
  holding the place of the next one, and returns later to find nothing
  left to write. The result is filed under the Project file it read
  and lands on the workflow object the container holds when the scan
  finishes, which may have been reloaded since it started.
* **Automatic scans are spaced** (`I_SECONDS_BETWEEN_AUTOMATIC_SCANS`).
  The spacing is a storm guard for a defect that would leave a step
  reading `changed` after a scan of it completed, not a performance
  budget.

"Scanning" is said only while a scan is in flight, and the sentence
names the project rather than the step, because a flight covers the
steps that had changed when it started. The gate's own hint never
claims a scan is running: the gate cannot know.
`tests/testDependencyScanRescansItself.py`,
`tests/testDependencyScanSaysWhyItIsNotCurrent.py` and
`tests/testDependencyScanKeysScriptsByRepoPath.py` are the guards, and
`tests/browser/testUndeclaredDependenciesRowOnScreen.py` reads the row
where a researcher would.

## A test file no command runs is named, and a run answers for its own runs

A test category counts every category-named file present in the step's
`tests/` folder (`testMarkerContract`), while the dashboard runs only
the commands the step declares. A file left beside its regenerated
successor was run by no command, so its recorded results went out of
date and held the category at untested. The blocker said "never run …
run tests", which was false twice, and the badge showed passed after
each run and untested on the next poll.

The repairs, none of which changed the category rule itself:

* **Coverage is proved or it is not asserted**
  (`testCommandCoverage.py`). For each present test file the step's
  commands are read with `shlex`: `declared` when a pytest command
  names the file, a selector of it, a directory that contains it, or no
  path at all; `not-declared` when every command is a pytest invocation
  the module fully understands and none covers the file; `unknown`
  otherwise. Only `not-declared` earns the definite sentence, which
  says what was checked: "none of the step's test commands names it".
  The parser this replaced split on spaces, so `pytest tests/` covered
  nothing and a quoted absolute path was missed, and either would have
  made that sentence a lie. A command is understood only when its
  words are the arguments pytest receives, and the shell is not
  emulated. A glob, a brace list, a variable, a tilde, a second line, a
  comment, `@file`, a `PYTEST_` assignment before the command, and
  `-o`, `-c`, `--rootdir` or `-p name` each make the command not
  understood, so its files read `unknown`. The first version read
  `tests/test_*.py` and `$PWD/tests` as literal paths that matched no
  file and called files undeclared that pytest collected. A relative
  path is placed from the step directory by spelling, so
  `../StepOne/tests` is the step's own tests folder. The module reads
  commands and nothing else: a pytest configuration file, a plugin or
  a `PYTEST_ADDOPTS` already in the environment can run a file no
  command names, which is why the sentence says "names" and not
  "runs".
* **The state names the file.** `fdictCategoryStatesFromMarker` adds
  `listUndeclaredFiles` and `listCoverageUnknownFiles`, listing only
  files whose own results are not passing, and the server writes the
  sentence (`sUnrunFilesNote`). The tier row draws it. The Level 1
  gate reads the same names from a transient step annotation
  (`dictUnrunTestFiles`, never saved) written wherever the category
  states are applied, so the hint an agent reads names the file as
  well.
* **A file that will hold the category back is warned about before it
  does.** A file proven undeclared whose last results still pass holds
  nothing back, and for a while the state said nothing of it. It is a
  problem in waiting: when the step's outputs change its results go
  out of date and no command renews them. It is listed apart
  (`listUndeclaredPassingFiles`) with the hub's sentence
  (`sUndeclaredPassingNote`), which the tier row draws as a note and
  the step's ⚠ column lists in orange. Three things keep the warning
  from becoming a verdict. It is never in the two lists above, never
  in the gate's annotation and feeds no blocker, so the category still
  passes and the step keeps Level 1 with every requirement met. It is
  said only of a file proven undeclared; one whose coverage could not
  be read is said nothing of while it passes. And the hub leaves it
  out, list and sentence, for a category the step does not count
  (`_fbCategoryDemandsAResult`, the fold's own predicate): the poll
  ignores the marker for a category declared not applicable, so "will
  stop being current" would be false there. The page judges none of
  this; it draws what the hub sent.
* **A run answers for its own runs** (`testCategoryVerdict.py`). The
  page used to paint each category from its command's exit status. A
  route that has just run tests now reads the marker's run ids before
  and after, derives the category states for the runs it made with the
  poll's own function, applies them, and answers with them; the exit
  status sets a category only where the marker does not speak for it.
  A route holds no hash verdicts, so a present file that a command
  names, with no result from that request, reads untested in its
  answer. That can understate for one poll and never overstates. All
  four entry points behave alike: a step's tests, one category, a test
  saved and run, and the `testResult` event of a pipeline run, which
  carries the verdict without writing to the step, since the page
  applies the event and the poll owns the saved state.
* **A run makes no claim about a file it could not have run.** The
  repair above went too far in one case. A file whose coverage is
  anything but `declared`, with recorded results from an earlier run,
  is one the request did not execute and was not obliged to. Whether
  its results still stand is a judgment of currency, and currency has
  one judge, the poll's snapshot (`hashStaleness`). The run read the
  file as untested all the same, said its category "cannot pass",
  saved that, and cost a step holding Level 1 its level until two
  polls had put it back: every statement in between was false. Such a
  category is now left to the poll
  (`_fsetCategoriesTheRunCannotJudge`, over
  `testMarkerContract.flistFilesRestingOnOtherRuns`), and so is one
  whose only results are an old-format marker's counts from an
  earlier run, which name no file at all. The answer
  carries no state for it, so the page keeps the notes the poll sent;
  no exit status writes over it; the step holds the value it had
  before the run, and the aggregate is folded from that. A failure
  among the run's own tests is the exception, because failed beats
  every other state in the fold: the axis reads failed, and the notes
  still wait for the poll. Two alternatives were rejected. Handing the
  route the poll's hash verdicts would make a second judge of
  currency, from a cache the pipeline runner does not hold and that an
  agent's run may find arbitrarily old. Counting the earlier results
  as current would paint a pass for the poll to take back. The cost is
  that the kept value is as old as the last poll (`knownDebt.md`).

Two rules complete the repair that made a run answer for its own
runs, both found by review after it shipped. **The hub's verdict is
stored as given.** Every answer and every event carries
`dictTestAxes`, the hub's own value for each test axis, and the page
stores those and derives none. Before, the page
painted a category the marker was silent on from its result, and a
result can only say passed or failed: a category whose standards file
the hub had refused was `error` on the hub and `failed` on the page,
which then saved `failed` over it. An axis the hub left at `error` is
kept by the non-mutating derivation behind the pipeline event as well,
and by the page even for an event that carries no axes. **An exit
status alone never writes a pass after a saved test's run.** One file
ran; its exit status proves a failure and nothing more. Where the
marker gives no verdict for it (its name puts it in no category, or
the run recorded no result for that category), the aggregate is what
the category axes fold to, a step with no category keeps the value it
held, and the answer carries the hub's sentence saying that no marker
verdict exists (`fdictApplyVerdictOfSavedTest`). A whole-step run of a
step that declares no categories is still judged by its exit status,
which is all such a step has.

Two things a researcher saw after pressing Replace Tests came from the
same seam, the page acting on a run before the hub had spoken, and
both were older than the repairs above.

**A test run's answer carries what the route saved, and the page sends
nothing back.** A run moves the workflow: the route stores each
category's output in the step and saves it. The page kept the
fingerprint it had read before the run and sent the verdict back to the
hub with it, and the hub refused that save as a stale edit, after every
run. The researcher was told that the project had changed and that
their edit should be re-applied; they had made none. Each of the three
routes now answers with the fingerprints of the workflow as it left it
(`_fdictFingerprintsAsSaved` in `routes/testRoutes.py`), the page
adopts them, and it no longer re-sends a verdict the hub has recorded.
The compare-and-swap on the step route is unchanged, so a competing
edit is still refused and still said to be one. A pipeline run's
`testResult` event is different and unchanged: the runner writes
nothing to the step, so the page still saves what that event carries.

**"External" is the hub's word.** The marker records every pytest
session, whoever started it, and the page announced as external any
run the poll named that it had not announced before. A poll can read
the marker while the hub's own run is still going, before the hub's
answer has reached the page, so the dashboard's own run was announced
as someone else's. The hub now keeps which runs it started
(`hubStartedTestRuns.py`): every entry point that runs tests reads the
marker's run ids before and after, and between the two readings a run
id the marker gains is the hub's, which is what lets a poll that lands
mid-run answer correctly. The poll says it of each step's newest run
(`bHubStarted`), and the page announces only a run the hub did not
start. That memory is the hub's alone and ends with it. A run an agent
asks the hub for is the hub's; one typed at a terminal is not.

`tests/testTestCommandCoverage.py`,
`tests/testATestFileNoCommandRunsIsNamed.py`,
`tests/testAnUnnamedTestFileThatStillPassesIsWarnedAbout.py`,
`tests/testATestRunAnswersForItsOwnRuns.py`,
`tests/testAPipelineTestEventCarriesTheMarkersVerdict.py` and
`tests/browser/testATestRunNeverPaintsWhatThePollTakesBack.py` hold
the three; `tests/testATestRunAnswersWithWhatItSaved.py`,
`tests/testTheHubSaysWhichTestRunsItStarted.py`,
`tests/browser/testATestRunIsFollowedByNoRefusedSave.py` and
`tests/browser/testAnExternalRunIsAppliedByCategoryAndAnnouncedOnce.py`
hold the two that follow them.

## A regeneration retires the pair it replaces, and nothing else

The file that started the trouble above was left by vaibify itself:
regenerating a category wrote `test_<category>_<step>.py` and repointed
the declaration at it, without looking at the file the declaration had
named before. A regeneration now retires what it replaces
(`supersededTests.py`), and the definition of "replaces" is narrow on
purpose. Two pairs qualify, each a test file with the standards file
its name pairs with: the pair the step declared for the category before
the regeneration, and the unsuffixed pair an older generator wrote. A
renamed step is the first case, because the rename cascade moves the
directory in the declaration while the file keeps the old step's
suffix.

Unedited does not mean obsolete, so nothing else goes. Another
generated file of the category may be a benchmark the researcher added,
and it is left for the row above to name if nothing runs it. Within the
two pairs, a file is removed only when it is vaibify's own unedited
output; one that was edited, cannot be read, or whose standards file
cannot be identified is kept and named in the generation's notice.
Present is not absent: a test file or a standards file that exists and
holds nothing is a file, and keeps its pair like any other that is not
vaibify's output. Reading both as an empty string once scheduled a
test for deletion beside an empty standards file. Force overwrite
widens none of this: the code never receives the flag.

The delete is checked twice, and the second check is made by the
program that deletes (`vaibify/docker/confinedRemove.py`). The plan is
made after the replacement is written and before the declaration is
repointed, and records the digest of each file it judged. The first
version of the removal re-read each file by its path and then ran
`rm`, guarded by a test that neither the tests folder nor the file was
a symbolic link. That guard said nothing of the folders above them:
with the step folder swapped for a link, the delete landed in whatever
folder the link led to. A path string names a directory and an entry
in two separate decisions, so the check and the delete now share one
directory instead. A fixed program opens the project repository once,
walks every component down to the tests folder with `O_NOFOLLOW`
against the descriptor it holds (the confined writer's own walk),
takes a regular file only, re-hashes it through that descriptor
against the plan's digest, and unlinks by name against the same
descriptor, a pair whole or not at all. The request travels as JSON on
standard input, so no path is ever program or shell text.

The program also refuses to unlink a file that IS the replacement just
written, by device and inode. Spelling cannot decide that: a declared
name that differs from the replacement's only in case is the
replacement on a case-insensitive file system, and the first version,
comparing strings, deleted the file it had just written there. Such a
name is not an earlier file, so nothing is reported for it.

The program reports what it did with each file, and the kept list is
built from that report: a file the report does not account for was not
removed. It runs through the connection's stdin-fed program primitive
on whichever leg serves the project (a host project with the hub's own
interpreter), under the route's mode-(a) admission
(`_fnRemoveFilesTheGenerationRetired`), as one exec that also carries
the files of a category that became N/A. Those are confined by the
same walk and file-type check but carry no digest, because the
generator's plan records none; see `knownDebt.md`. A Python without
directory-relative access removes nothing and says so. The logic sits
at the route, not in the deterministic writer, so the model-written
path gets it too. `tests/testConfinedRemove.py`,
`tests/testARegenerationRetiresWhatItReplaces.py` and
`tests/testRetiredTestsGoUnderTheirOwnAdmission.py` hold it.

## One judgment per dependency edge, for the flag and for the badge

The Dependencies badge was computed in the page, by a rule the server
never had: an edge failed when the upstream step's test files were
newer than this step's outputs. The server's rule for the same edge
(`fbReconcileUpstreamFlags`) flags a step only when an upstream file it
reads is newer and is not proven to be the bytes the step consumed. So
regenerating an upstream step's tests, with its data untouched, failed
every step below it on screen while the Level 1 gate reported nothing
wrong. This is the failure the section above on requirement rows
describes, met again in a badge: a mirrored predicate in the page is a
second authority.

The edge now has one judgment, `fileStatusManager._fsJudgeUpstreamEdge`
(`current`, `stale`, or `unknown` when the step has no output to
compare). For a step with a measured output, `bUpstreamModified` is
"any edge is stale" from that function. A step with no measured output
is not judged at all: its edges read `unknown` and its flag is left as
it stood, set perhaps by an earlier comparison or by the invalidation
that follows an upstream change. There the flag and the edge can
differ, so the sentence for such an edge says the step has no output to
compare and, when the flag still stands, that the step is flagged for a
re-run all the same. Every poll ships each edge of the server's own
graph as `dictDependencyEdgesByStep` (`dependencyEdges.py`): the
verdict, the server's sentence for a stale or an unjudged edge, and the
upstream step's standing read off the Level 1 cell that poll computed.
The page draws them and judges none. Before the first verdict arrives
it lists the steps the commands name with nothing known about any of
them, so no badge reads passed or failed on the page's own say.

The sentence says which of three facts holds of a file, because
"differs" is false of two of them: its bytes differ from what the step
used, the step has no record of having used it, or it could not be
read. No rule changed on the server; a step with no consumed-digest
record keeps the time comparison it had.
`tests/testDependencyEdgesAreJudgedOnce.py` asserts that, for a step
that has run, an edge is stale exactly when the flag is set, and that a
step with no output keeps its flag while its edge says so;
`tests/browser/testDependenciesBadgeDrawsTheHubsVerdict.py` asserts
that the page shows the hub's answer.

## A batched container probe is split to fit one exec argument

Both probes behind the per-file badges hand their whole path list to
the daemon inside ONE argument — `flistContainerPathsExist` embeds it
as a Python literal in the typed-read program,
`fdictComputeBlobShasInContainer` appends it as a here-string, and a
here-string is part of the command string like everything else. Linux
caps a single argument at `MAX_ARG_STRLEN` (128 KB), so a batch large
enough stops working.

Measured against a real daemon on 2026-08-30, with paths the length a
parameter sweep produces:

| probe | fails at | how it fails |
| --- | --- | --- |
| `flistContainerPathsExist` | 1,845 paths × 59 B (~106 KB) | **raises** `argument list too long` |
| `fdictComputeBlobShasInContainer` | 2,562 paths × 47 B (~117 KB) | **silently** answers `{}` |

Neither failure is survivable where it lands. The raise happens inside
a carrier worker, so it reaches `_fnSettleAfterFailedWorker`, poisons
the journal record and **quarantines the container** — opening such a
project would cost the researcher their container. The silent one is
worse in a different direction: every badge downstream is computed
from an empty hash map and rendered as fact.

`docker/execArgumentBudget.py` is the one place that decides where to
split, so a second caller cannot re-derive a different budget and
rediscover the wall on a project with slightly longer paths. The
budget is 64 KB against a measured failure at ~106 KB — deliberately
not the kernel's 128 KB, because the paths are rendered into a program
whose template and quoting the splitter does not measure, and a budget
that only just fits is one that fails on the next project. The cost is
one extra exec per batch: 6,000 paths answer in 0.79 s (existence) and
1.05 s (hashes), where before they did not answer at all.

Two properties are load-bearing. The split preserves ORDER, because
the existence probe zips its answers back onto the paths that produced
them and a reordering reports one file's state under another file's
name. And a failed batch collapses the WHOLE blob-sha answer to `{}`
rather than returning the batches that worked: a partial map is
indistinguishable from "those files could not be read", which is the
reading that put wrong badges on screen to begin with.

The scale this applies to is the DECLARED canonical set — `.vaibify/**`,
the root configs, and every step's `saOutputDataFiles` and
`saPlotFiles` — not every file in the repository.

## A remote's files are grouped by what to do about them

A flat file list does not survive that same scale. Measured the same
day: a thousand files across two expanded remote rows built 1.8 MB of
HTML and 12,161 DOM nodes on every render, and the researcher had to
scroll past every matching file to reach the four that differed.

The remote stays the OUTER grouping and the disposition groups sit
inside it. Two reasons, and the second is the one that settles it: the
question a researcher brings to this block is "is my data published to
Zenodo", so disposition-first would split one remote's answer across
three places — the fragmentation the L2/L3 scope split deliberately
removed. And a file's disposition is per-remote anyway (the same file
can be synced to GitHub and unknown to Zenodo), so there is no global
bucket to sort into.

Order is by what the researcher must DO: *Differs from the published
copy*, *Not on the remote*, *Not checked yet* — all open — then
*Matching* and *Not compared by vaibify*, closed, because those are the
groups that grow. Each group states its count whether open or closed:
a hidden count is worse than a long list, because a researcher cannot
tell "nothing matches" from "I am not looking at the matches". Each
open group renders at most 50 rows and SAYS what it is not showing;
silent truncation reads as a complete list, which is the same lie as an
omitted file. A badge state the disposition list does not know about
still renders, under its own raw name, so the group counts can never
disagree with the row's own total.

The Set behind the toggles records a flip AWAY from each group's
default rather than the open state itself, so the defaults keep
applying to groups the researcher has never touched — including ones
that did not exist when they last looked.

Measured after the change, same fixture and a realistic 2%-drifted
mix: at 1,000 files the row builds 47 KB and 417 nodes in 0.2 ms,
against 1.8 MB and 12,161 nodes in 21 ms before.

## A configured remote pulses until its own check answers

Reopening a project after a day away turned the Published-copies
badges orange. Nothing was wrong: `levelGates.F_MAX_STALE_HOURS` is
24, so any verify older than that reads as stale even when it was
clean. That is a black-box status change with nothing visibly behind
it, which is the experience vaibify exists to prevent. The rejected
fix was to widen the staleness window, which would only move the
surprise; the rejected variant after that was to re-check only when
the cache had already aged, which keeps the first paint of every
session a claim made from day-old evidence.

**What happens instead.** The dashboard renders immediately, and on
entering a project — and again on WebSocket reconnect — it asks every
CONFIGURED remote again. Each badge pulses until its own check
answers, and each settles independently. Showing a cached green on
open presents day-old evidence as current fact; pulsing-until-known is
the more honest rendering, not merely the friendlier one, and it is
why the pulse is unconditional rather than reserved for stale caches.

The cost is small and was measured before the design was accepted: the
local half of a verify — hashing every published path in the container
— is fractions of a second even for a few dozen paths. The network
round-trip is what takes time, and that is the part the pulse is
covering.

**Three parts, and the split is the design.**

* `POST /api/workflow/{id}/remotes/refresh`
  (`routes/remoteRefreshRoutes.py`) starts the checks and returns at
  once. It runs them as one carrier mode-(c) durable task, sequential
  over the configured services, because each rewrites the same
  `syncStatus.json` under one admission.
* `reproducibility/remoteCheckState.py` holds the in-process record of
  where each check has got to: CHECKING, SETTLED, or UNCHECKABLE with
  a reason. Per hub process and deliberately not persisted — it
  answers "is vaibify asking right now", which stops being true when
  the process ends.
* The file-status poll REPORTS that record as `dictRemoteChecks` and
  nothing more. The check cannot live in the poll:
  `_fdictBuildWorkflowEnvelopeDetail` is built with no extra container
  execs and no network I/O, and a poll that reached four remotes every
  few seconds would be a different product.

**Four properties, each of which is a way this could become a lie.**

*Never red on a failed check.* An unreachable remote is a missing
answer, not a divergence — and the divergence color on a Level 2 row
is the most expensive false accusation the dashboard can make. The
check settles to UNCHECKABLE with the reason, the light keeps whatever
the last completed verify earned, and the cached record on disk is
untouched (`scheduledReverify.fdictAttemptOneVerify` writes only on
success; nothing in the refresh lane may add a write of its own).

*A remote with no configuration never pulses.* Services are selected
by `scheduledReverify.flistSelectConfiguredServices`, the same
predicate the scheduled loop skips on, so a service the loop would
never verify is one whose badge never waits for it. A service absent
from `dictRemoteChecks` renders exactly as it did before this existed.

*A running check moves nothing.* It has compared nothing yet, so it
must not paint a pass or a failure in either direction. Only the pulse
changes.

*A pulse cannot outlive what it waits for.* A launch the carrier
refuses (the container is already busy) settles every badge at once,
naming what is busy. And a check that never returns ages out —
evaluated when the state is READ, never on a timer, because a hung
worker cannot be relied on to clear its own flag. The animation reuses
the run lights' `@keyframes pulse` (opacity 1 → 0.4 → 1); a true blink
at this size and rate would breach WCAG 2.3.1.

**The accepted residual.** A verify holds the container drain across
its network round-trip, so a Run Step clicked in the first seconds
after opening a project is refused — but immediately and by name
(`_fsDescribeBlockingMutationWork`), never a mystery wait. The real
fix is to hold the drain only for the container-touching parts (the
local hash and the `syncStatus` write) and fetch the remote outside
it, which would also improve the manual "Verify now". That was
deliberately not done speculatively.

## What a reader can retrieve

Level 2 says the work is published, which is a claim about what a
READER can retrieve. The paper's Level 2 table lists "GitHub repository
is public" and "Zenodo archive is public" beside the two "files match"
rows, and until 2026-10-30 nothing checked either. The GitHub hash fetch
sends the researcher's token, so a private repository whose files
matched reached Level 2. A restricted Zenodo record answers a reader
200 with an empty file list, so a lone one read "every file diverged,
publish a new deposit" (an immutable version that left the record
restricted), while an open record beside a restricted extra one passed
outright under any-record-agrees merging.

**Asked as a reader asks.** The verify observes access with requests
that carry no credentials (`scheduledReverify.fdictVerifyRemoteService`):

* GitHub: after the authenticated hash fetch,
  `githubMirror.fdictProbePublicAccess` sends one anonymous
  `GET /repos/{owner}/{repo}` through a request builder that takes no
  token. A 200 whose `private` is exactly false and whose `full_name` is
  the bound repository is public; 404 and 451 are not public, each with
  its remedy; anything else is uncheckable. A 403 or 429 sets an
  in-process deadline in GitHub's documented order (`retry-after`, then
  the reset when the count is spent, then a minute), and until it passes
  every probe raises at once. It never sleeps and never retries: the
  anonymous budget is shared by the network address, and the probe runs
  in a verify worker.
* Zenodo: `zenodoClient.fdictObserveRecord` fetches each declared record
  ONCE, through the one tokenless client `_fclientAnonymous`, and the
  comparison and the attestation read both consume those observations.
  The attestation reader used to fetch every record again through a
  path that re-raised 401, 403 and 404, so a record Zenodo would not
  serve aborted the verify before its verdict was saved.

**The Zenodo precedence is a table, not an order.** Every record is
observed before any is judged. Any record known not to be public makes
the archive not public, and the record is written with every
per-record verdict and `bComparisonWithheld: true`: nothing is hashed,
because comparing an archive a reader cannot fully open would claim
divergence without bytes. Every record public compares as before.
Anything else (some record unchecked, none known closed) raises and
writes nothing. A known restriction therefore survives a sibling's 429,
in either declared order.

**Evidence names the remote it is about.** Each GitHub and Zenodo record
carries `dictRemoteIdentity`: owner, repository and branch for GitHub,
the endpoint and the sorted declared record ids for Zenodo. Records used
to store only the commit for GitHub and only "some DOI" for Zenodo, so a
renamed repository, a switched branch or a newly declared record kept
Level 2 on evidence about something else.
`levelGates._fsDescribeUncoveredRemote` compares a GitHub record with
the host-held push binding, the record of where the copy actually
landed. A declared `dictRemotes.github` must also agree with that
binding, under the verify's own rule. The branch compared is the one the
NEXT verify would read: the binding's, else the declared one, else the
verify's default (`scheduledReverify.S_DEFAULT_GITHUB_BRANCH`). An
omitted branch is never a wildcard, because removing a declared branch
moves the next verify to the default. It never reads `.git/config`:
the poll cannot, and the next verify refuses an `origin` that disagrees.

**Two authorities, and everything reads them.**
`levelGates.fdictDescribePublicAccess` answers public, not-public or
unknown; `fdictDescribePublishedCopy` answers matched, differs or
unknown, and the sync predicates are True exactly when it answers
matched. Both answer unknown, naming why, for no record, a stale one,
one about another remote, and (for access) one written before the
question existed. Any record written before 2026-10-30 is one, so such
a project reads below Level 2 until its next successful check. The
scalar gate, the gaps dict, the blockers (`github-repository-not-public`,
`zenodo-archive-not-public`, and the stale blocker carrying the
authority's reason), the poll's `dictWorkflowEnvelopeDetail`, the PROOF
tab and Published copies all render these answers. None re-derives
them. Being public and matching are separate requirements, so the header
charges a private repository with a diverged file twice, while an
unknown record is charged once: by its stale blocker, or, when the record
names its remote but never asked what a reader is served (so nothing else
blocks), by a stale blocker the access side emits with the access reason.

**Every lane settles the badge.** The open-time refresh, the scheduled
pass and Verify now each mark the poll's per-project check state,
SETTLED or UNCHECKABLE with the reason, under the container ID with the
project's repository. Verify now's badge reason is its error response's
own detail, which is what `vaibify do verify-remote` prints. An
uncheckable result never writes the record; a Zenodo record known not to
be public is a result, not a failure.

**Out of scope.** Whether a reader can retrieve the Level 3 environment
image deposit is not checked here. Sandbox records are publicly
readable, so they pass this check; their permanence stays with Level
3's `an-archive-is-a-sandbox-deposit`.

## The archive is a checkpoint

**Symmetric gates, asymmetric roles.** GitHub and Zenodo face the same
two Level 2 questions: is the copy public, and do its files match. Their
roles differ. GitHub is the living copy, and should track the working
tree. Zenodo is a checkpoint: it lags the working tree by design, its
versions are immutable, and it is the only copy with a preservation
commitment. So the archive carries the evidence of what was met when it
was made, and a lagging archive is never "fixed" by minting versions to
chase the working tree.

**A deposit cannot contain its own verification, so it is a pair.** Every
project archive (the promotion included; never the environment image)
publishes a **checkpoint** version whose receipt records the state at
archiving and the exact bytes uploaded. Once a verify establishes Level
2, a **completion** version follows: it inherits the checkpoint's files,
checked by key, MD5 and size, and replaces only the receipt with one
saying what was established, and against which records. Because the
Zenodo verify accepts a file from any declared record, the completion
claims "met against the declared record set" and says separately whether
the checkpoint alone holds every Level 2 file. No version is ever minted
to say "not met". The completion runs automatically when the
post-publish verify's single new observation attains Level 2, is
coherent and drew no warning; otherwise the Zenodo row offers it, through
the user-only `archive-completion` route.

**The receipt** (`.vaibify/proofReceipt.json`, schema version 1) is built
by pure builders in `proofReceipt` from ONE observation: the gate, the
gaps, both authorities per service, the blockers, the header cell, the
verify records and every arXiv answer, evaluated once at one pinned
instant (`levelGates.fcontextPinnedEvaluation`), over one container
snapshot or over live reads that are replayed at the end to prove nothing
changed. An observation is never a mixture, and says which it is; only a
coherent one may authorize a completion. Requirement states come from
the gate's own answers through the Level 2 catalog (`proofCatalog`), and
each authority's own answer is kept verbatim as evidence. The receipt is
serialized once; those bytes are uploaded, checked in the draft, and
written into the repository only after the version is published, by a
narrow backend write to two constant paths (the caller-supplied write
keeps refusing `.vaibify`). It is committed with the canonical files and
never compared, one of the "committed, never compared" category in
`publicationScope`.

**The journal.** The completion is the first project-side journal
writer: a `completion` lane in `archivePromotion`. Its receipt's bytes
are stored in `.vaibify/pendingReceipts/` before the intent is recorded;
its inventory is exact, the receipt included, and on this lane an
unlisted file is a non-match too, so a version still holding the
checkpoint's receipt never reads published. A draft whose only missing
file is the receipt may be resumed, because the stored bytes survive;
the project and image lanes still offer only discard on a partial
upload. Adoption records the version and restores the repository
receipt; it never reaches the image adopter.

**The guarantee is narrower than "levels never drop".** Completion
changes no compared content: the inherited files are identical by
checksum, and the receipt is never compared. But publishing the
completion changes the declared record, so the Zenodo copy reads unknown
until a verify of the new record succeeds, and the row says
"verification pending" until then, with the reason when that verify
fails.

## The memory watch reports kills it can prove, and says what it cannot

A container that reaches its memory limit has a process killed by the
kernel with SIGKILL, and the victim cannot report it. The memory watch
(`vaibify/gui/containerMemoryWatch.py` for the record and its words,
`containerMemorySampler.py` for the Docker side, and
`vaibify/docker/cgroupMemory.py` for the parser) exists so that the
dashboard says so.

**The sampler is its own lifespan loop, not part of the poll.** The
file-status poll does not run in Blank Project mode and pauses while a
pipeline runs — the moments memory is most likely to run out. The
sampler visits every container in `dictContainerOwners` (host projects
excepted) every 15 seconds: one daemon inspect for the container's
state, then one typed read (`S_TYPED_READ_CGROUP_MEMORY`) of its
memory cgroup. The read is bounded by `asyncio.wait_for` around
`asyncio.to_thread`. That pattern is forbidden for the carrier's
WORKERS, because abandoning the wait does not stop a thread that is
writing; this thread only reads, so abandoning it is safe, and a
container whose previous read is still out gets a `timeout` rather than
a second thread.

**Current measurement and incident history are separate fields of one
record, keyed by container name.** `dictCurrent` is the latest
measurement and becomes unknown whenever a read fails. `listIncidents`
only grows: a failed read never removes an incident, and a container
recreated under the same name (a new Docker id) gets a fresh baseline
for its kernel counters while the old container's incidents stay,
each labeled with the id it happened in. The route resolves the URL's
Docker id to the owner-map name exactly as the authorization did, so
it answers without touching Docker.

**Staleness is judged when the record is read.** A measurement older
than three sample intervals reads unknown. Deciding that on the
sampler's schedule would let a stopped sampler leave a "fresh" flag
behind — the failure the remote-badge timeout was built around.

**The sentences claim only what the counters prove.** `memory.events`
holds totals. A kill is reported for the interval between two samples
in which `oom_kill` rose; the container's own limit is mentioned only
when `oom` rose in the same interval; nothing ever says the limit was
not involved; and the victim is never named (see `docs/knownDebt.md`).
"Near the limit" uses the cAdvisor working set (usage minus
`inactive_file`) with hysteresis — entered at 85%, left below 80% —
and is not a promise of warning, because memory can reach the limit
between samples.

**Kills are logged outside the host-incident ring.** A log record
carrying `extra={"sContainerId": ...}` enters
`hostIncidents`, whose latest entry the stale-heartbeat reconcile
copies into a run's `sFailureCauseHost` with no time correlation. An
out-of-memory kill logged that way would be reported as a dead
runner's cause whether or not it was, so the watch logs without it.

**A stopped container's evidence is read before it is removed.** Every
start removes a stopped container of the same name, and that removal
destroys Docker's `State.OOMKilled`. Both removal paths
(`startReservation._fnClearStoppedIncarnation` and
`commandStart.fnClearStoppedContainerBeforeLaunch`) inspect first; a
failed inspect is logged and never blocks the removal.

## L3 tier 5 runs in a shadow container

The Level 3 attestation claims two independent things: that the
workflow ran again, and that what it produced is byte-identical to what
`MANIFEST.sha256` pins. Until 2026-08-28 the first half was performed
**inside the researcher's own project container**, and that was wrong
in two ways — only one of which was about safety.

The safety one is plain: the rerun overwrote the researcher's real
outputs. Attesting reproducibility should not cost someone their
working tree, and a researcher who declines that trade simply never
attests.

The epistemic one is why `shadowRerun` exists at all. `reproduce.sh` —
the artifact the envelope publishes, and the thing a third party will
actually run — pulls the **pinned image digest** and executes the
workflow in a container made from it. A rerun in the live project
container instead exercises whatever that container has *become*:
packages installed during a debugging session, files left by an
interactive step, an image tag repointed months ago. It can therefore
pass where `reproduce.sh` would fail, and an attestation that certifies
a procedure nobody published is worse than no attestation.

So the shadow container is not a sandbox that happens to be safer. It
is the closest thing the hub can build to *the reproduction a stranger
would perform*: a fresh container from the digest `environment.json`
records, carrying a copy of the repository and nothing else, on no
network, destroyed with proof when the comparison is done.

**What it still does not establish**, stated here because the honest
boundary is the point of the whole ladder. The shadow runs on the
researcher's own daemon, from an image already in their local store,
over a repository copied out of their container rather than cloned from
a published mirror. It cannot detect a digest unreachable from a fresh
host, an artifact that exists only locally, or a dependency the lock
file omits — those are what tiers 1 through 4 are for. What it adds is
that the *execution* half of the claim is made in an environment the
researcher did not shape by hand.

### Three trees, and the comparison must read the right one

`tests/testRerunVerifiesWhatItRan.py` builds all three as genuinely
distinct directories, because a comparison rooted on the wrong one
finds every entry clean and certifies a reproduction nobody observed:

| tree | written by | read by |
| --- | --- | --- |
| the researcher's host clone | nobody, during tier 5 | tiers 1–4 |
| the live project container's repo | nobody, since the shadow lane | the archive export that SEEDS the shadow |
| the shadow container's copy | the rerun | the post-rerun re-hash |

`shadowRerun` builds the comparison adapter itself, rooted on the
shadow, and never accepts one from a caller. The parameter it *does*
take from a caller, `filesRepoLive`, is named for what it is: the
source of the image pin, not the comparison root.

### The posture, and the one bound that does not exist

The create specification in `docker/disposableSpecification.py` fixes
private PID and IPC namespaces, all capabilities dropped,
no-new-privileges, no devices, no host mounts, the unprivileged
container user, no network, and hard memory / CPU / PID bounds. None of
those change what a workflow can *compute*; they bound what a
compromised one can reach.

The root filesystem is deliberately **writable**, unlike the Agent
Council's runner, which passes `bReadOnlyRootFilesystem=True` through
the same seam. `reproduce.sh`'s own `docker run` carries an ordinary
writable root, so a read-only shadow would refuse workflows the attested
procedure accepts — a false divergence, which is worse than the mutation
it prevents, because the researcher is blocked by vaibify's extra
constraint and no message can say so.

The writable surface has **no hard size limit**, and that is a decision
rather than an oversight. A tmpfs would give one and it would be the
wrong one: tmpfs pages are charged to the container's memory cgroup, so
a workflow writing more output than the memory limit would die of an
out-of-memory kill reported as a disk problem, and a bound small enough
to be safe would refuse ordinary scientific output. `reproduce.sh` is
unbounded the same way.

### The admission is not optional plumbing

The rerun drives the ordinary `DockerConnection`, whose every exec asks
the mutation gate whether *this container id* is admitted. On the
dashboard lane the work happens inside a mode-(c) durable carrier opened
for the **researcher's project container**, whose admission names a
different id. Without an admission of its own, every step of every rerun
raises `MutationNotAdmittedError` from inside a background task — which
is exactly what the first draft of this lane did.

`commitCarrier.ftOpenDisposableContainerAdmission` is the seam. A
disposable container has no owner record, no lease and no journal, so
there is no revalidator to write — there is no second party whose claim
could change. What remains, and is the whole reason to route through the
carrier at all, is that the admission names **one** container: a rerun
cannot reach back into the project container it was seeded from, and the
project's admission never reaches the shadow.
`tests/testShadowContainerAdmission.py` asserts both directions, with
the two identities kept distinct throughout.

### The seed is coherence-pinned

`get_archive` walks a directory without freezing it, so anything
writing inside the container while it walks — an agent mid-task, a
terminal command, a running step — leaves the archive holding a mixture
of two moments. For an attestation that is fiction: the claim describes
a tree that never existed on disk.

The usual symptom is not a false pass but a baffling one. A torn *input*
file makes the rerun compute something different, the hashes diverge,
and the researcher reasonably concludes their workflow is
non-deterministic. Vaibify exists so nobody is ever in that position, so
`coherentExport` refuses instead, naming the file.

The check has two halves and **neither implies the other**:

| tear | archive vs before-observation | before vs after observation |
| --- | --- | --- |
| written after the walk passed it | agrees | **differs** |
| written and written back mid-walk | **differs** | agrees |

So both are kept, and a falsification entry exists per half: delete
either and exactly one test survives.

The observation covers every path git can enumerate — tracked,
untracked and ignored alike — with each path's type and its git blob
identity computed over the raw worktree bytes (byte-identical to
`git hash-object --no-filters`, cross-checked against git *inside the
container* by the live lane). A symlink records its readlink target
instead, because hashing reads through a link.

`.git/` is exempt, because git does not enumerate its own internals and
no manifest pins anything there. That exemption is deliberately narrow:
matching `.git` rather than `.git/` would swallow `.gitignore` and
`.gitattributes`. Any other unobserved member is refused rather than
exempted — a checked-out submodule is the case that produces one, and
naming it beats silently exporting files nothing verified.

It costs a full hash of the repository twice in the container plus once
host-side per member. An attestation that already takes minutes can
afford it; a claim about a tree nobody checked cannot.

### The researcher is told before the copy is taken

The reproduction is the one part of vaibify a researcher cannot watch —
it copies their project and re-runs the workflow somewhere they have no
window onto. The dashboard therefore raises a modal before the request
is sent, saying that a copy is about to be made and to make sure
nothing is writing inside the container; the CLI prints the same notice
rather than prompting, so unattended runs still work.

Neither is the safety mechanism — the export refuses a torn copy with or
without them. They exist so that a researcher who meets that refusal was
already told what causes it. The browser test asserts the ordering (no
POST before the confirm) rather than the wording, because the phrasing
will be edited and a test pinned to a sentence gets rewritten rather
than consulted.

### Shared with the Agent Council, deliberately

`docker/disposableContainer.py`, `docker/disposableSpecification.py` and
`docker/daemonCapacity.py` were extracted from the Agent Council's
container gateway so the two lanes share one lifecycle rather than
maintaining two that drift. The council brings the policy layer this one
deliberately omits — admission quotas, per-provider accounting, the
idle-watchdog veto. What the council gateway actually shares today is
narrower than that sentence once promised: it imports
`disposableSpecification` (the out-of-memory judgment) and does NOT
wrap `disposableContainer` or `daemonCapacity`, so it still runs its own
create-and-destroy lifecycle. Folding it onto `disposableContainer` is
unfinished work, not a description of the code. The
ledger here records reservations and their outcomes and nothing else,
because those policies belong to whoever is spending the resource, not
to the daemon lane.

### The second seed: a staged snapshot of a published project

The shadow has one seed today: `coherentExport` over a RUNNING project
container. "Reproduce a published project" adds a second, and it is
an input adapter to the same lane rather than a new kind of container.
`reproductionSource` stages the source -- a clone URL or a clean local
clone -- as an exact snapshot of ONE commit, validates it strictly as
reproduction-ready, and exports it as the tar shape
`fbufferRepackArchiveStamped` already accepts. Everything after the
seed is the existing lane.

Three properties are fixed here so the later phases inherit them
rather than re-decide them. **A reproduction is of a commit**: a URL
is cloned in full, a local clone is refused unless `git status` is
empty and is then materialized by cloning the repository, never by
copying its tree. **Validation refuses rather than warns**, naming the
first of six rules that failed, because the lane grades somebody
else's project -- and the six rules are the ones a rerun depends on,
deliberately not the author's Level 3 gate, whose attestation and
published copies are claims the reproduction exists to check. **A report reads
source facts from exactly one function**, `fdictDescribeStagedSource`,
whose record is written redacted at staging time -- kind, commit,
remote URL with userinfo stripped, workflow name, never a host path --
because a reproduction report is the reproducer's artifact, never an
attestation, never written into any repository, and possibly
deposited publicly one day.

The image acquisition chain (registry pull, then the Zenodo deposit,
then a copy already on the daemon) lives in `imageAcquisition` and
mirrors the shell chain in `reproduce.sh` link for link rather than
re-deriving it; `tests/testImageAcquisition.py` drives both lanes
against one tarball and one envelope. The three links that touch the
daemon -- pull, load, inspect -- are SDK calls in
`disposableContainer`, the SDK authority for disposable work, so the
chain module acquires neither a subprocess nor a client of its own.
The platform is three facts kept apart by name: the envelope's
required platform (requested of the pull and of the create; staging
refuses an envelope that records none, because the source names its
environment and there is no picker), the platform of the image the
chain actually obtained (differing always refuses), and the daemon's
own architecture, asked of the daemon (differing is emulation,
refused without `--allow-emulation` and recorded with it).

`shadowRerun.fdictRerunAndVerifyFromSnapshot` is the second seed. It
takes the snapshot archive and the acquisition's answer, requests the
platform on the create specification, writes the loaded-from-archive
marker into the shadow under the shadow's own admission before any
step runs, and hands everything else to the lane the first seed uses.
The image reference comes from the acquisition, never re-read from
the envelope, because a deposit-loaded image answers to its ID alone.

The **reproduction report** (`reproductionReport`) is why the lane
can serve a stranger at all. An attestation is the author's claim
about their own project and is written into it; a report is a
stranger's record of what happened when they tried, written under the
reproducer's own home with its own schema and retention, apart from
the staging scratch that is deleted after every run. `levelGates`
never imports it, and a test pins that. Its verdicts are the
comparison policy's own words, imported rather than retyped, plus "no
verdict" for a run that never reached one; "reproduced" and "diverged"
survive only so a report written by the byte-only verifier still reads
as what it said. The word "attested" appears nowhere on this lane, because
vaibify offers no publishing, depositing, pushing or attesting action
on a reproduction.

The dashboard's one-shot job (`reproductionRoutes`,
`reproductionProgress`) is a third caller of the same seams, not a
third derivation. Its two mutating routes carry the browser-hub
credential and refuse the agent lane -- staging reads and writes host
state, the run spends the daemon -- and are declared
`separate-authority`, because the only container the job ever touches
is the shadow that `shadowRerun` creates, admits and destroys itself.
The job record is its own (keyed by job, holding the staged snapshot's
live lock for exactly the job's life, consumed once) rather than the
deposit registry's, which is keyed by a container the job does not
have; the frontend borrows the deposit row's visual shape only. The
phases a client sees are the ones an event actually reported -- the
acquisition chain's and the pipeline's -- with the comparison and the
teardown, which the rerun seam performs with no event of their own,
reported together as `finishing` rather than invented from a timer.

## The environment archive

A registry digest names bytes somebody else is storing. `reproduce.sh`
opens with `docker pull`, and the moment the registry stops serving
that digest — a deleted tag, a retired registry, an account that
lapsed — the reproduction dies at step one with the environment
irrecoverable. Depositing a `docker save` of the pinned image into
Zenodo puts it under an actual preservation commitment, and the
reproduce script falls back to it. The fallback is the second link of
the script's pull chain, after the registry pull and before the copy
already on the reproducing host; that last link is survivable for the
author alone and says so. Only the archive is a Level 3 criterion
(`image-not-archived`). A registry copy is reported on the PROOF tab as
an optional row and gates nothing: Docker Hub and GHCR are commercial
services with no preservation commitment, so — like Overleaf and arXiv
— they are integrations of convenience rather than rungs.

The scope is deliberately bounded: preserve a **runnable** environment,
not a **rebuildable** one. Guix/Nix-style full-source reconstruction
was considered and declined as out of scope. What the deposit contains
is the C compiler as a binary, the exact `libm` that produced the
numbers, kernel headers, the interpreter, and every installed package;
what it does not contain is the kernel (containers use the host's),
source for anything compiled, or the project itself, which lives in a
runtime volume and is deposited separately.

### Three tiers: environment, tools, agents

An image is built in three tiers, and only the first is pinned. The
**environment** is the base Dockerfile and the environment overlays
(`imageBuilder.T_BASE_OVERLAY_NAMES`). The **tools** tier,
`Dockerfile.tools`, holds vaibify's own files: the startup script,
`vaibify-do`, the isolation check, the in-container skills and docs and
the four helpers. The **agents** tier holds the coding agents and the
prerequisites installed for them. The tools used to sit in the base
stage, so updating vaibify meant rebuilding the environment, and the
day's apt snapshot then reinstalled packages too; neither Level 3 lane
runs them (the shadow starts `/bin/sh`, `reproduce.sh` passes
`--entrypoint bash`).

The tools stage is always built (`flistBuildChainOverlays`; the feature
set `flistDetermineOverlays` an author's pin is compared against never
names it). The environment keeps its `ENTRYPOINT` with a stub that runs
its arguments, so an archived environment still runs on its own; the
tools stage installs the real script over it. The tools stage is `COPY`
and nothing else, with no `USER`, `SHELL` or `RUN`, because it is also
stacked on an author's pinned image vaibify did not build: such an
image need not set `CONTAINER_USER` or carry a shell, and a stage that
switched to root and back by that variable changed its user. The
executable bits come from the staged context, which `COPY` preserves.
Two labels let the tier
be told apart: the tools stage records `vaibify-tools-sha256`, a
fingerprint of `Dockerfile.tools` and every file it copies (the recipe
label hashes Dockerfile texts only, so it cannot see an edit to
`vaibify-do`), and every stage above it names the tools stage in
`vaibify-tools-image-id`. The layer check grants the tools stage, and
no other, one closed exception: it may add or overwrite exactly the
paths in `agentLayerSeparation.T_VAIBIFY_TOOL_PATHS`, which an
environment built before the tier holds old copies of. **Update vaibify
tools** restacks the tools and the image's own agents on the
environment it runs, by image ID, so the pin and Level 3 stand.

### Staged builds and the pinned-environment tag

A Rebuild builds beside the running container under staged tags
(`<name>:next-*`, final `<name>:next`), so `:latest`, `:base` and the
overlay tags go on describing the image the container runs; a failed
build changes nothing. It holds a per-name **staging lock** rather than
the lifecycle lock, so start, stop and claim stay available, while the
operations that rewrite the name's tags (rename, delete, convert,
promote, acquire, switch, reconcile, repair, another build) refuse with
"A rebuild of '<name>' is in progress." Each lock's taker checks the
other, so neither order of arrival lets them interleave. The build
writes nothing on the host; the switch, a separate route refused while
a run is live and while the container exists, moves the staged tags
onto the live ones by image ID (`:latest` last), records the build
arguments and a floating base's digest for the project's own directory,
and prunes. The image a Level 3 envelope pins is tagged
`<name>:pinned-environment` when the envelope is written and before
every build or switch prunes, because a rebuild untags the old
environment and BuildKit images record no parent: without the tag a
prune deleted the pinned image (measured).

### The archive is the agent-free environment

Nor does it contain the coding agents. They write code and compute
nothing, so a reproduction must not need them — and a public deposit
that carried one vendor's agent would tie a result to that vendor.
The envelope therefore pins the build stage below the first coding
agent, and everything that follows the pin (the shadow rerun,
`reproduce.sh`, the deposit, a reader's acquisition) runs that image.

Three mechanisms make the pin findable and the claim checkable.
**Truthful stage labels**: `fnBuildImage` stamps each stage with the
overlays IT holds and the recipe fingerprint of ITS prefix, where it
used to stamp the whole chain's list on every stage (so the agent-free
`:base` claimed agents it did not hold). Canonical order puts every
environment overlay before every agent-side one, so the environment is
always a prefix of the chain, which a test pins. **The environment
label**: an agent or prerequisite stage carries
`vaibify-environment-image-id` naming the agent-free stage's image ID,
and every other stage carries it EMPTY, so a stage built FROM another
vaibify image cannot inherit that image's value.
`environmentSnapshot.fsResolveEnvironmentImageId` follows it only after
confirming the named image's layers are a prefix of the running
image's; a label the daemon cannot vouch for pins NOTHING (with
`sUnpinnedReason`), because falling back to the running image would
publish the agents while every record said otherwise. Currency reads a
pin on the environment below the live image as `sRelation: "derived"`,
the note obtained images already used; the rebuild-drift warning and
the exported Dockerfile compare and compose from the environment too.
**The layer check**: `reproducibility/agentLayerSeparation` streams
`docker save` of the agents' image, names each blob by the sha256 of
its uncompressed bytes (the diff ID `docker image inspect` lists —
the containerd store compresses layers and writes the manifest last),
and applies five rules to the layers above the environment: no
overwrite or removal, no shadowed command, nothing added where a
program searches, startup files gain only `PATH` prepends, settings
unchanged but for `PATH`. It runs before a deposit saves a byte and
before a reader's stacked agents are tagged, and an unrun check
refuses, since it established nothing.

Two limits are stated rather than hidden. The rules enumerate the
search mechanisms vaibify knows; a pass is evidence, and the Level 3
rerun — which regenerates the outputs in the agent-free image — is the
proof. And agents update themselves at container start, writing into
the home directory at run time where no image check reaches; the
agent-free pin is why that cannot touch a verification.

### One row, two blocks, and the L3 half never reads the L2 answer

| Block | Criterion | Passes on |
|---|---|---|
| L2 | the question was **answered** | archived, referenced, or declined |
| L3 | a matching archive **exists** | archived and verified |

Blocking Level 2 on the question is deliberate: it forces the decision
at the one moment the image certainly still exists. A warning beside an
optional button gets read by nobody.

The Level 3 gate asks one thing — is there an archive that matches? A
decline is simply an absent archive, so declining is a decision rather
than a lock: change the answer, deposit, and the level opens with
nothing to undo. The one direction that IS sound is the other:
`fbImageArchiveQuestionSettled` reads the deposit record, because
having deposited is having decided, evidenced more strongly than a
recorded answer. The lineage note a changed image leaves behind counts
too: a rebuild does not unanswer the question, and reading only the
record put a Level 2 blocker in front of every project returning to
Level 3, where it silenced the arrow pointing at the new deposit.

This is the third requirement on the ladder where declining passes,
after Personal AI Configuration and the determinism block, so the
shared representation was extracted rather than written a third time:
`answeredQuestion.py` owns the shape, and all three are its consumers.

### Two records, in two files, and they are not the same thing

`project.json` carries the researcher's ANSWER under
`dictImageArchive`. `.vaibify/environment.json` carries the DEPOSIT
RECORD under `dictContainer.dictImageArchive`. The record re-states the
digest and the architecture it covers rather than leaning on adjacency,
because the envelope is regenerated whenever a workflow crosses Level 1
and a record carried forward on adjacency alone would describe an image
nobody deposited.

When the image changes, the record is dropped but a lineage note,
`dictContainer.dictImageArchiveLineage` (the old version DOI, concept DOI
and service), is kept. No gate reads it. Where the next deposit goes
is the researcher's explicit choice, never the project's Zenodo
setting: `archiveDepositPlan` offers a new VERSION of that record (only
on the Zenodo that holds it, because Zenodo cannot version across
services), a new permanent record, or a new sandbox record, and
recommends continuing a permanent record and otherwise a new permanent
one. The poll ships that plan, the Environment archive row renders its
options and pre-selects none, and the deposit route resolves the
chosen option through the same module, so the destination the row
names is the one the upload uses. A new-version draft inherits the
previous image, so it is also checked for files vaibify did not send
before it is published.

Three hazards are structural, each a plausible simplification that
breaks the feature silently:

- **The version DOI, never the concept DOI.** Zenodo's concept DOI
  always resolves to the *newest* version, so recording it would
  quietly repoint every earlier paper at whatever image was deposited
  last. The link still resolves and nothing errors.
- **Architecture is recorded, never inferred.** Normally a matching
  digest implies a matching platform — but a **manifest list** digest
  spans several platforms and pins none of them.
- **The binding is the tarball hash, not the image store's digest.**
  The containerd store preserves the registry manifest digest through
  `docker save` and the classic store does not (measured), so a check
  written against either behaves differently on a laptop than in CI.

A second hash rides beside the first. `sTarballSha256` covers the bytes
uploaded, so a downloader can verify what they fetched;
`sImageStreamSha256` covers `docker save`'s uncompressed output, so the
attestation-time re-check compares the IMAGE rather than the
compressor. zstd and gzip give different bytes for one image, and so
can two builds of one codec, which would report an identical image as
diverged.

### The deposit runs on the host, with the host's token

`docker save` talks to the daemon, so only the hub can produce the
tarball, and since 2026-10-29 the Zenodo token lives only on the host
too (`vaibify/gui/zenodoTokenAccess.py` reads the project's active
slot), so nothing crosses the container boundary for this deposit at
all. The typed read of the container keyring
(`DockerConnection.fsFetchKeyringSecret`) remains for one purpose: the
migration that moves a token an older container still holds out of
it. The token is held in a local for the length of one upload, and
written to no file and no log.

The deposit is a mode-(c) durable task and reports progress, because a
silent multi-minute upload reads as a hang. Its route is
`bAgentSafe: False`, and that one is a security decision rather than a
preference: publishing to Zenodo under the researcher's credentials is
outward-facing and irreversible.

### Unchecked is never red, and closed is not the same red

Red means *diverged* — a claim about the deposit. A comparison nobody
could make is UNCHECKED, and the row says so rather than sending a
researcher to fix a deposit that may be perfectly good. CLOSED (the
researcher declined and the image is gone, so Level 3 is unreachable
for this result) shares the color and differs in SHAPE, because the
remedies are opposite — "fix your deposit" versus "nothing can be
done" — and shape is the channel that survives color blindness.
Closing the door needs positive evidence of absence: the presence probe
is three-state and only a probe that positively answered "no" may
report CLOSED.

### The attestation re-check can be vacuous, and must say so

At attestation time the local image is re-saved and its content hash
compared with the deposit's. If the image was obtained BY LOADING the
deposit, that comparison is a download against itself: it matches
always and proves nothing. `reproduce.sh`'s fallback writes
`.vaibify/image_loaded_from_archive` when it takes that path — a file
beside the envelope rather than a field inside it, because the envelope
is pinned in `MANIFEST.sha256` and the script ends by verifying that
manifest — and the re-check reports VACUOUS rather than passed. Same
shape as rooting a rerun's comparison on the shadow rather than the
live repository.

### The deposit is found by NAME, and no redirect is followed on trust

`.vaibify/environment.json` is a file in a cloned repository, so
nothing read from it may be fetched as a URL. The deposit record names
WHICH Zenodo holds it (`sZenodoService`, the client's own service key);
readers map that name through the client's host table — the only place
a Zenodo host is spelled — and refuse any other value. A record written
before the field existed is classified by DOI prefix: `10.5072/` is
DataCite's test prefix and therefore the sandbox. Nothing in a sandbox
DOI says "sandbox", and a classifier that looked for the word sent
every sandbox deposit to production Zenodo, where the record 404s and
the fallback composed a download URL from a DataCite error page.
`reproduce.sh` renders its own service table FROM the client's, so the
two lanes cannot disagree about a host.

And no redirect is followed before its target host is checked.
`requests` with `allow_redirects=True` and `curl -L` have both
contacted the redirected host by the time the final URL is readable, so
both lanes follow by hand: send without following, read `Location`
(`%{redirect_url}` in shell), check its origin against the table, and
only then send the next request, for a bounded number of hops
(`zenodoClient.fresponseGetWithinAllowlist`; `fnFetchWithinAllowlist`
in the script). This covers the record fetch, the file download — the
record's `files[].links.self` is validated the same way — and the
doi.org fallback, which is admitted as the START of a hop chain only
for a record with no service. `tests/testImageAcquisition.py` stands
up a decoy loopback server and asserts it receives NO request;
`tests/testReproduceScriptGenerator.py` does the same for the shell
through real `bash`. Measured on 2026-09-11: both Zenodo instances
answer their record API and file links directly, so the allowlist is
the two API hosts plus the resolver, and the loop exists for the day
that changes.

The download is also bounded, in both lanes, by the size the envelope
records (2026-09-12). A permitted host that is merely broken can
answer with an endless body, and the script used to write all of it
to disk before the hash check said no. Now `fnFetchWithinAllowlist`
takes the ceiling and hands it to `curl --max-filesize`, the bytes
that landed are measured against the record before they are hashed,
and the Python client refuses to grow past the same figure. A record
that carries no size is refused rather than fetched without a
ceiling: normal staging never produces one, so its absence is a
malformed envelope, not a legacy to accommodate.

### A verification produces a FILE, not a sentence

"N of N hashes matched" is vaibify asserting it worked. Since
2026-09-11 the rerun keeps every observed hash — the comparison used to
compute them all and return only the mismatched paths — and renders
them into `REPRODUCED.sha256` at the repository root, in
`MANIFEST.sha256`'s own format: exactly one header line, then the same
paths in the same order, so line N of one file is the same path as line
N of the other and `diff` works from a terminal. A file the shadow did
not produce is a `# MISSING  <path>` comment at the SAME position, never
a fabricated hash and never an omitted line; every other line is a line
`sha256sum -c` accepts over the shadow tree. Carried (human-made)
outputs are hashed and listed like every other entry — what marks them
as given rather than graded is the record beside the file and the
viewer, never the file. Provenance (which image, obtained how, on which
platform, with which epoch) lives in that record too, so the manifest
carries hashes and repo-relative paths only: it is committed and
published.

The per-file outcome list (`listFileOutcomes`, one
`{sPath, sExpected, sObserved, sStatus}` per frozen manifest entry) is
the AUTHORITY: every count, every path list and the rendered file are
derived from it, and nothing is re-hashed after the shadow is destroyed
or re-read from a manifest the rerun may have mutated. The write order
is load-bearing and shared by both lanes
(`reproductionRecord.flistWriteVerificationOutcome`): the timestamped
copy under `.vaibify/reproducedManifests/`, then the root file, THEN the
record that names it — so a record can never point at a manifest that
was not written. None of those paths is ever pinned by the manifest; a
reproduced manifest inside the manifest would grade itself. The
dashboard's two viewers render the pinned and the reproduced manifest
side by side, read-only, with line colors taken from the record's
verdict — never from JavaScript comparing hashes, which would be a
second authority on a question that has one.

### A clone carrying someone else's attestation records a reproduction

An attestation is the author's claim about their own project. A
researcher who obtained the author's environment and clicked Verify has
REPRODUCED the result, or failed to — they have not attested, and
overwriting `.vaibify/l3_attestation.json` in their clone would put two
people's claims under one name (a push to a fork would publish the
stranger's run as the author's). The trigger is git evidence in the
repository, never a host-side record of how the image was obtained: the
attestation is tracked at HEAD and its last COMMITTER differs from the
receiving repository's configured identity — the committer, because a
rebase preserves someone else's author and re-stamps the committer; an
unconfigured identity counts as foreign. It is a conservative heuristic
about who last committed one file, and the record says so. Both lanes
ask through a git runner bound to the repository that will RECEIVE the
record (the container's checkout through the exec seam; the CLI's
`--repo` through the host runner), and the readiness answer carries the
verdict so the confirm dialog names the record BEFORE the copy. The
reproduction record is the reproduction REPORT's schema under
`.vaibify/reproductions/`, read on the attestation GET only — never on
the file-status poll, whose snapshot adapter cannot enumerate a
directory. The Level 3 cell keeps reading the author's attestation.
No git operation is ever made on a reproduction record (ruled
2026-10-12): the dashboard lane stages and commits the author's
attestation, but a reader's record and reproduced manifest stay
untracked files in their clone, because a commit in somebody else's
repository on the reader's behalf needs an identity the reader never
gave, and the record is the reader's to publish or not. For the same
reason a reader's verification writes only the dated copy under
`.vaibify/reproducedManifests/`, which their record names, and never
the root `REPRODUCED.sha256`: in their clone that is the author's
committed file, and a diverged attempt used to overwrite it.

The question is three-state, and the third state refuses
(2026-09-12). A review found that a committer git could not read was
answered "not foreign": a missing executable or a transient exec
failure would have written an attestation over somebody else's
tracked one — the exact outcome the record exists to prevent. Either
guess is wrong in a way nothing can undo (the other direction files
the author's own verification as a stranger's), so an unanswerable
question raises `RecordKindUndeterminedError`, both lanes ask it
BEFORE the rerun and refuse by name, and readiness answers
`undetermined` so the confirm dialog says so before the researcher
consents. Each step is settled by git's own exit code, measured
rather than assumed: `rev-parse --verify --quiet HEAD` exits 1 in a
repository with no commits and 128 outside one (and a runner that
chains `cd` exits 1 for a missing directory, so exit 1 is believed
only after `--is-inside-work-tree` answers `true`); `ls-tree` exits 0
with empty output for an untracked path; `config` exits 1 for an
unset key.

The same question guards the MANIFEST (2026-09-13). A clone reaches
Level 1 the moment its reader approves the steps, and the envelope
refresh that fires on that crossing regenerated `MANIFEST.sha256`,
`requirements.lock` and `environment.json` from the reader's own run —
silently, "regardless of bAutoArchive", best-effort — after which
"Check Files Against Manifest" hashed the reader's outputs against a
manifest computed from the reader's outputs and passed. A researcher
found it on a clone whose three data files differed from the author's
in their last digits and whose check reported all twenty-four matched.
The manifest is the author's claim about their bytes, so
`gitEvidence.fsManifestOwnershipForRepoFiles` — the tracked-file
question above asked of `MANIFEST.sha256`, through one runner built
from the repo-files adapter so host and container lanes ask the same
way — now sits behind EVERY writer of it: the Level 1 refresh and the
two re-pins (after `reproduce.sh`, after an archive record) skip a
manifest that is not OWN and say so in the log; Regenerate refuses a
FOREIGN manifest with an action the page turns into a question in the
server's words and retries with `bReplaceForeignManifest`, because an
author replacing a collaborator's manifest is a legitimate act that
must be a decision; and UNDETERMINED is refused without an action,
consent or not — a consent to a question nobody answered is not one.
The manifest check answers which manifest it read
(`sManifestOwnership`, `bManifestDiffersFromHead`), and a clean count
against a manifest that differs from HEAD is rendered as a warning
naming `git diff HEAD -- MANIFEST.sha256`, never as "all match".
`tests/testForeignManifestGuard.py` drives every writer through a real
git.

### Containerizing from the author's pinned image

A rebuild from the Dockerfile produces a different digest and cannot
reproduce the author's bytes. Since 2026-09-11 the Containerize wizard
offers, on a clone whose envelope pins an image by content digest, to
OBTAIN that image through the published chain — registry, then the
archived deposit, then a copy on this daemon (`imageAcquisition`) —
instead of building. The option is named for what it does, "Use the
author's pinned image", because rule 6 accepts an absent deposit and
the chain's first link is the registry.

The conversion is a WHITELIST, not a merge
(`pinnedEnvironmentConversion.fdictOverlayRuntimeFieldsOnly`): only
runtime fields — the docker-run flags and environment variables the
researcher controls — are written onto the clone's `vaibify.yml`;
every base-defining field stays exactly as the author committed it,
and the agent INSTALL keys are not written at all until the overlays
exist. The registry entry gains `dictImageSource` with the CANDIDATE
overlay baseline captured before anything rewrites the file, because
after that (and after a hub restart) the author's original feature
set exists nowhere else on this host.

The acquisition (`docker/pinnedImageAcquisition`) is an ordered lane
and the order is the contract: re-check the clone, obtain, PROVE the
baseline, stack the DIFFERENTIAL overlays, tag by ID, describe, commit.
The baseline is proven against the image — its own `vaibify-overlays`
label first (which must EQUAL the candidate, additions requested or
not; a recipe that disagrees with its image is the defect the
Dockerfile-provenance row exists to catch), else a recomputed recipe
fingerprint over this vaibify's shipped texts — and never taken from a
comment line in a cloned repository. Unproven never fails open: with no
additions the base runs as obtained; with additions the acquisition
fails before anything is tagged. Overlays are stacked on the obtained
image ID on the pinned platform and labeled
`vaibify.pinnedBaseImageId`, so a derived image reads as derived and is
never reported as the pin. The origin record
(`config/imageOrigins`, `~/.vaibify/imageOrigins/<project>.json`, 0600)
is written LAST and is the launch guard's admission: for an
archive-source project a start refuses, naming the cause and both
remedies, when the record is absent or STALE — the tag no longer
resolves to the recorded image, or the running image is neither the
base nor labeled as derived from it — and never falls back to
whatever occupies `<projectName>:latest`. Every start requests the
recorded platform, and a switched daemon whose architecture differs
from the obtained platform refuses rather than emulating something
nobody consented to (emulation is consented twice: the entry and the
per-attempt body).

The record has exactly three ending transitions: switching to
building (which clears `dictImageSource` and the record in ONE locked
registry mutation), un-registration, and rename. Stop is not one. A
plain `/build` on an archive-source project answers 409 naming the
switch. At connect the identity capture records `dictDerivation`, and
the currency assessment gains a fourth answer: the running image IS
the base (`bPinnedImageIsLive` true, `sRelation: "base"`) or is derived
(`sRelation: "derived"`, a note rather than a warning, never reported
as the pin). Regenerating the envelope is refused for an obtained
environment through one predicate, `fbEnvironmentWasObtained`, so the
ruling is cheap to flip. The shadow rerun creates its container from
the record's BASE id on the obtained platform — never the overlay
result the researcher sits in — and carries the archive-loaded marker,
so the deposit re-check reads vacuous exactly as it does for a
`reproduce.sh` clone.

A review of the lane (2026-09-12) found four holes, and their shapes
are worth keeping. The overlays label is a SET rendered in canonical
order, never the build order: the supported case — the author's image
holds `claude`, the clone adds `gemini` — stacks `node` and then
`gemini`, and a label written as `claude,node,gemini` is refused by
the label's own parser, so the derived image could never again be
acquired as a pin. Build order and set membership are different facts
and only the second is recorded. An unproven baseline with nothing to
add answers `None`, not an empty proven set, because the differential
resolver subtracts the proven set from the author's config and an
empty one would re-stack the author's own agents onto the image that
already holds them. The refusal an unproven baseline gives when
something MUST be stacked names its recovery, and the acquire route
carries it (`bWithoutAdditions` drops the added agents from the entry
before obtaining) — a remedy that is only a sentence is a dead end.
And both transitions that rewrite what the project's name resolves to
(re-obtain, switch-to-building) are refused by the server while the
container still exists, asked of the daemon rather than believed from
the page, because the page's stop can fail and the old container would
otherwise keep running under a tag, entry and origin record that
describe another image; the page's stop now returns its outcome and
every transition after a stop reads it.

The transition also runs FORWARD (2026-09-13). Before this, a clone
containerized by building — the wizard's default until the same day,
so the state a researcher reached by pressing Next — had no way to the
author's image except un-registering, restoring `vaibify.yml` by hand,
re-adding the directory as a host project and containerizing again.
`POST /api/containers/{sName}/switch-to-pinned-image` is the inverse
of switch-to-building under the same guards (human lane, container
gone by the daemon's word, no live build): it restores the author's
image-defining fields into `vaibify.yml` from the copy committed at
HEAD (`fnRestoreAuthorBaseFieldsFromGit` — the build's overlay was a
merge that replaced them; the runtime keys and the agent auto-update
switches keep the working copy's values, and an uncommitted config
refuses by name rather than "restoring" the build's own file), reads
the agents the built image carried BEFORE that restore so they become
the additions, writes `dictImageSource` (`fnSwitchProjectToObtaining`,
which refuses a host or already-obtained entry), and hands the page
the acquire lane; the origin record stays the acquisition's to write,
so between the switch and a successful acquire the project reads as
obtained-not-yet, which the launch guard refuses to start. The tile
offers it on `bPinnedImageObtainable`, answered per listing from the
clone's envelope by the wizard's own validator and never from the
daemon. The same two facts — built, and the pin obtainable — are
grafted onto the Level 3 readiness answer, because on a built clone
the package mismatch and the Dockerfile-provenance mismatch have that
one cause and the remedies they otherwise name ("add them to
vaibify.yml", "re-export the Dockerfile") would rewrite the AUTHOR's
committed files to describe a build the author never made; both the
route's 409 and the pre-flight modal name the switch instead, once.
The wizard's Environment page now pre-selects the pinned image when
the envelope says it can be obtained, and an explicit choice either
way is never overridden by a re-render.

### The deposit download resumes, retries, and can be canceled

The archived image is the one artifact in the chain that is large
(hundreds of megabytes to gigabytes) and comes from a service vaibify
does not control. Until 2026-10-13 it was fetched in one request with a
60-second read timeout and no retry; a connection that dropped at 507
of 733 MB deleted the bytes, the next click started from zero, and the
researcher saw a toast quoting a Python exception. Three modules under
`vaibify/reproducibility/` now own that download, split along the
seams that change for different reasons:

- `downloadPartial` owns the bytes ON DISK. Every acquisition has a
  directory of its own under `~/.vaibify/imageArchive/` holding the
  `.part` file, a `download.json` SIDECAR (which deposit, how many
  bytes are DURABLE, the high-water mark, when the last byte landed,
  what the download was for) and a `lock` the owning process holds
  with `flock` for the acquisition's life. **The lock is what tells a
  download somebody gave up on from one that was interrupted.** Cancel
  and Stay in host mode delete the directory while the lock is held;
  a crash, a power cut or a killed hub release the lock without
  deleting anything, so a partial whose lock is FREE was interrupted
  and is offered for resume, and one whose lock is HELD is a live
  download no other process touches. A new acquisition of the same
  tarball (matched by the sidecar's sha256) ADOPTS an interrupted
  partial: it takes the lock, truncates the part to the sidecar's
  durable count, and continues. A verified file is renamed to its final
  name and kept until the daemon has loaded it, so a daemon that was
  down costs a retry and never a second download.
- `rangedHttpTransport` owns the SOCKET. `requests` decodes any
  `Content-Encoding` the server chooses (so byte offsets would stop
  meaning bytes of the file), bounds each socket wait but never a DNS
  lookup, and buries the socket a blocked read waits on four private
  attributes deep. The transport sends `Range: bytes=<onDisk>-` and
  `Accept-Encoding: identity`, reads the body raw in 64 KiB blocks,
  checks every hop's origin against the Zenodo allowlist BEFORE
  connecting (the same discipline as the record fetch), and resolves
  and connects on a bounded pool of at most four worker threads
  carrying attempt tokens, so a lookup the operating system will not
  interrupt is abandoned rather than waited for and a late socket is
  closed on arrival. Cancel shuts the live socket down from the
  canceling thread, which is what wakes a read blocked on a stalled
  connection.
- `resumableDownload` owns the POLICY. A `206` is checked field by
  field (start equals the bytes on disk, total equals the envelope's
  size, body as long as the part named) and a shorter part than asked
  for is accepted; a `200` to a ranged request restarts from zero and
  says so; a differing total means the deposit changed and nothing can
  be resumed. Transient failures (a drop, a stall, an incomplete body,
  429 and the 5xx gateway answers) are retried with exponential backoff
  and full jitter, honoring `Retry-After`; **progress means the bytes on
  disk passed their previous high-water mark**, so a server that drops
  after the same prefix every time spends the budget of six attempts
  instead of resetting it, and the download then stops with the partial
  KEPT for the researcher's decision. Other 4xx answers, a web page
  where the file should be, a compressed transfer and a TLS failure are
  never retried. Progress is COMPUTED WHEN READ from the counters the
  worker stamps, so a poll during a stall reads "no data for 45 s"
  without the worker having to wake. Every 32 MiB the part is synced
  and the sidecar rewritten through `config/durableFile`, which syncs
  the bytes (with `F_FULLFSYNC` on macOS), renames, and syncs the
  directory; the registry writer uses the same helper.

**Every connection to Zenodo is given the same, long patience, and
finding the file is retried like fetching it.** Zenodo is routinely
slow to complete a TLS handshake, and in both `requests` and the ranged
transport the connect timeout bounds the handshake too, so the ten
seconds the chain once allowed read a slow Zenodo as an unreachable one
and refused a deposit before its download had begun. One pair of
constants in `zenodoClient` (`F_CONNECT_TIMEOUT_SECONDS`,
`F_READ_TIMEOUT_SECONDS`) is read by the client, the transport, the
download's stall detector and the chain. Asking Zenodo where the
deposit's file is -- the record fetch, then the DOI-follow -- is now a
STAGE of its own with its own budget: a try that got no answer (the
connection never opened, stalled or dropped, a 429, a 5xx, or a DOI hop
that landed on one) is repeated after a jittered wait until the budget
is spent, and any other answer is final at once. Each try runs on a
worker the caller abandons on Cancel, because `requests` cannot be
interrupted inside a handshake and a try may now take minutes. A spent
budget refuses with its own failure class (`zenodo-unreachable`) and
KEEPS the partial, so a resumed download no longer loses its bytes to a
server that was merely slow. The chain stamps each stage on the
download control as it begins (`resumableDownload.fnEnterStage`:
registry, locating, downloading, loading, local, preparing), with the
attempt, the last failure, the next try and the stage's deadline, and
the poll derives the timers when it reads them.

The chain's final sha256 check against the envelope is unchanged and
remains the only authority on the bytes, so resume can cost time, never
correctness; a resumed file that hashes wrong is thrown away and
downloaded once more from zero. `zenodoClient` passes an explicit no-op
auth on every request so `requests` never consults `~/.netrc`, whose
entry for `zenodo.org` would otherwise be sent on every public read and
would REPLACE the Bearer token on every upload. Every refusal the chain
raises carries `dictFailure` — the failure class, whether the partial
was kept, the byte counts — for the dashboard to offer the right next
step. `tests/testResumableDownload.py` drives all of it against a real
misbehaving loopback server (`tests/depositFaultServer.py`), including a
child process killed with SIGKILL mid-stream whose partial is then
adopted.

### Convert and obtain converts nothing until the image is in hand

Until 2026-10-13 "Convert and obtain" converted first: the registry
entry became a container, the clone's `vaibify.yml` gained the runtime
fields, the wizard's answers were written into the entry, and only then
did the browser start the download. A download that failed left a
project that was a container in name and nothing else -- it could not
start, could not be built, and nothing turned it back. The ruling is
that a host project is not converted until the image is in hand, and
three modules carry it:

- `config/pendingConversions` is the durable RECORD
  (`~/.vaibify/pendingConversions/<hostName>.json`, written through
  `durableFile`): the wizard's answers, the image source the clone's
  envelope implied, the trust answer, the seed paths, and where the
  acquisition has got to. While the record exists the registry entry
  and the clone's files are untouched and the host project stays
  usable; its tile carries the hub's state as a chip.
- `gui/conversionLifecycle` OWNS the containerization. The acquisition
  runs on a thread the hub owns -- never a browser tab, so closing the
  tab or the browser is not a signal and a reopened tab re-attaches
  from the tile -- and the record moves through `obtaining`, `waiting`
  (the download stopped and wants a decision: Try again resumes the
  partial with a fresh budget, Stay in host mode deletes it), `ready`
  (the image is staged under `<newName>:vaibify-staging`), and the
  derived `interrupted` (the record says obtaining or committing but no
  worker in this hub holds it: the hub died, and the partial's free lock
  lets Resume adopt it). A LIVE containerization vetoes the idle
  self-exit beside the council's and the reproduction's vetoes; a
  waiting one does not. `pinnedImageAcquisition.fdictObtainAndStage`
  is the lane's steps 1-5 with every write to the registry and to
  `vaibify.yml` removed: a pending containerization runs them against
  the staging tag, and the re-obtain of an existing container runs them
  against `:latest` and commits as before.
- The COMMIT is one transaction with one switch point. Two `flock`s are
  taken in a fixed order -- the source project, then the destination
  name -- so two commits cannot deadlock and two host projects cannot
  race for one container name (with the same pinned image they would
  share an image ID, so "untag only what points at our image" could not
  tell them apart). Every recheck runs before the first write, because
  the host project stayed editable during the download: still the same
  host entry, the name still free, the envelope still pinning the same
  image, `vaibify.yml` still parsing, the staging tag still resolving to
  the staged image, and nobody holding the project (an open project
  answers "Image ready. Close the project to finish containerizing",
  with Finish). A JOURNAL -- a random transaction id, the image ids, the
  `vaibify.yml` bytes as found at commit time -- is recorded durably
  before the first write. Then, in order and each durable before the
  next: tag `<newName>:latest` by image id (inert: host mode never reads
  it); rewrite `vaibify.yml`; write the origin record carrying the
  transaction id (inert until the entry is a container); ONE atomic
  registry write that sets mode, name, image source, trust and seed
  together (`fnConvertProjectToContainer` gained the seed for exactly
  this); drop the staging tag and the record. Recovery at hub start
  takes the commit locks non-blocking -- a held lock is a commit in
  progress, possibly in another hub, and is left alone -- and then
  rolls an entry still in host mode BACK, removing only this
  transaction's artifacts (the config bytes, an origin record bearing
  its id, a `:latest` tag no registry entry holds that points at its
  image), or an entry already converted FORWARD. Because the switch is
  one write, those are the only two states.

The routes (`routes/conversionRoutes`) are a browser's window onto the
record: read, retry, commit, cancel, and the way back
(`/api/registry/{sName}/return-to-host-mode`) for an entry 0.1.0
stranded, which restores `vaibify.yml` from git HEAD when the
conversion's edits are its only changes and otherwise returns both
files for the researcher to decide (`gui/hostModeReturn`). All are
researcher-only. The failure every lane shows comes from one table
(`gui/acquisitionFailure`): a sentence, what is held on disk and what
each button does to it, whether trying again can help, and the
technical text collapsed; the registry's expected miss on an archived
image is stated last, without Docker's words. The frontend's
`scriptAcquisitionWindow.js` renders exactly that record on every poll,
and while the work is live its title and sentence come from the stage
the chain stamped, never from the byte counts: those read zero both
before a download starts and after a registry served the image without
one, and a window that inferred from them once said "the download
finished" over a lookup that had not yet reached Zenodo.
`tests/testConversionLifecycle.py` drives the worker, the commit, a
crash injected after each write, lock-holding child processes and the
name race; `tests/browser/testTheContainerizingWindowFollowsTheHub.py`
drives the window.

### A folder copied in from the researcher's directory is never cloned over

A conversion that copies files in writes the project's folder from the
hub's seed, just after the container starts. The image's entrypoint
clones, at the same moment, every repository its baked
`/etc/vaibify/container.conf` names, and the build put the project's
own repository there as a `reference` entry -- into the same folder.
The seed writes `.git` last, so on the first start the clone met a
half-copied folder (`clone-unknown: destination path ... already
exists`), and on every later start the entrypoint pulled the author's
branch onto the researcher's copy. A pinned image cannot be changed, so
the start changes what the entrypoint reads: the conversion records
`bWorkspaceSeeded` in the same registry write as the seed, and
`containerManager.flistBuildRunArgs` reads the image's own list out of
a container that is created and never started, removes the `reference`
entries cloned or moved into that folder
(`containerConfig.fsRemoveReferenceClonesOfDirectory`, which reads each
line the way the entrypoint's `read -r` does), and mounts the result
read-only over the baked file. Every entrypoint version reads that
path, so it works for images built before this existed. Four things
not to undo:

- **The list is the IMAGE's, not one regenerated from `vaibify.yml`.**
  The author may have edited the file after building; the image's
  list is what its environment was made with, and every other line is
  kept byte for byte.
- **Only `reference` entries are removed.** Any other method also
  installs the package, and removing one would remove the install
  without a word; such an entry keeps today's behavior.
- **The read refuses a link.** It takes `docker cp`'s tar stream and
  accepts one regular file, because an image may make the path a
  symlink and a copy to a host path would be followed on the host
  (`tests/testSeededFolderRepositoryListLive.py` shows the daemon
  sends the link as a link).
- **A failed read refuses the start.** Starting anyway would let the
  clone race the copy, which is the one thing the read prevents. The
  one exception is the daemon's own answer that the image has no such
  file: an author's image need not be built by vaibify, and one without
  a list clones nothing, so it starts with nothing mounted. Any other
  failure, or a reworded answer, refuses (found by
  `tests/testQuickStartJourneyThroughRoutesLive.py`, whose author image
  is a plain Python image).

A restricted launch replaces the entrypoint, so nothing reads the list
and nothing is mounted. A project converted before the marker existed
carries none, and keeps the baked list until it is converted again.

### A stopped download is a decision, and an interrupted one is an asset

Three surfaces answer the same three questions about a download that
is not progressing -- what happened, what is held, what next -- from
the same records, and none of them deletes bytes on its own.

**Check connection reports observations, never verdicts.**
`reproducibility/connectionCheck.py` runs three probes over the
download's own transport: reach the DOI resolver, under a short bound
of its own; connect to the recorded service and request the file from
the current offset (the service's front page before the file has been
located); and read at most 1 MiB for at most 15 s. The resolver goes
FIRST because the service probe waits as long as the download does for
a slow handshake, and run second the resolver -- the probe that tells
"offline" from "Zenodo is unreachable" -- was the one the budget ran
out on. The whole check is bounded by 45 s through the download's own
Cancel path -- a timer requests cancel at the
deadline, which shuts the live socket -- so a hanging connection or a
stalled read returns at once rather than at the socket timeout. The cap
is on the bytes READ, so a server that ignores `Range` cannot stream
the file into a check. The report says what was reached and how fast,
then what might explain it ("Slow starts like this often mean Zenodo is
busy"), and never a diagnosis the probes cannot establish. The GET
(`routes/connectionCheckRoutes.py`) names the download by its directory
id and reads the sidecar vaibify wrote; no URL comes from the caller.

**A reproduction whose download stops waits with its snapshot.** The
reproduction job used to fail on any acquisition refusal and release
its clone, so "try again" meant staging again. It now enters
`waiting-download` (`gui/reproductionProgress.py`) for a retryable
failure: the snapshot and its lock are kept, the job keeps counting
against the staging limits and the staged retention, and the card shows
the shared failure record. Retry is a claim of its own
(`fbClaimJobForRetry`), distinct from the one-time run claim, so a
retry can only re-enter the download and never start a second
scientific rerun. Close is the researcher giving up and deletes the
snapshot AND the partial; the sweep that expires a waiting job deletes
only the snapshot. A final refusal (the deposit is gone) still fails the
job, and an unexpected exception is reported by its type in a plain
sentence, never with its text, because that text can carry a host path.

**Interrupted downloads are listed under the leftovers glyph, by what
the lock proves.** `remnantScanner.flistClassifyInterruptedDownloads`
reads every directory under the image archive: a free lock with a
readable sidecar is an interrupted download (proven, with what it was
for, how far it got, when the last byte arrived, a Resume into the
owning project's window, and a confirmed Delete); a held lock is a live
download in another hub or terminal (unknown, no action); a directory
with no readable sidecar cannot be resumed (Delete only); and a v0.1.0
`tmp*` scratch directory carries no lock, so it is listed with the
warning that an older vaibify may still be using it and deleted only on
an explicit Delete. This hub's own live downloads are not leftovers.
The removal route re-checks the lock by taking it, so a download that
started since the scan is reported as live rather than deleted out from
under it. The one automatic deletion is a project removed from the
registry, which cancels its pending containerization and the partial
with it. `tests/testConnectionCheck.py`, `tests/testReproductionRoutes.py`,
`tests/testRemnantScanner.py` and `tests/testRemnantRoutes.py` are the
kill-confirmed guards.

### One image, N papers

One image record per image digest; one science record per publication;
the science record references the image record. One image used for N
papers is one large upload plus N small ones, not N+1 uploads: Zenodo
versions are self-contained and carry no files forward, which is why
this is two records rather than two versions of one. The "use an
existing record" answer is the normal path for papers 2..N, and it is
verified rather than trusted — vaibify stamps a machine-readable
fingerprint into the deposit's description, and a record it cannot read
that fingerprint out of is refused.

### A deposit is not an archive until somebody promises to keep it

Zenodo's sandbox and its production instance are **separate systems,
and nothing transfers between them**. The sandbox mints test DOIs
under DataCite's `10.5072/` prefix, authenticates with its own token,
and — in Zenodo's own words — may be cleaned at any time. So a project
can hold a deposit whose bytes match the envelope exactly, in a place
that has promised nothing. That is why permanence is a criterion of
its own (`an-archive-is-a-sandbox-deposit`) rather than a stricter
reading of the archive criteria: the bytes really do match, and what a
sandbox deposit withholds is the *credit*, not the comparison. The
rebuild-attestation row keeps saying the rerun happened; the two
archive rows keep their computed color and gain a warning beside it.

`reproducibility/archivePermanence.py` answers the one question, in
three states and never a boolean. `unknown` renders exactly as today
and passes every gate, which is what makes abstaining free: a wrong
`sandbox` costs a researcher a warning they did not need, and a wrong
`permanent` costs them the warning the feature exists to show. The
classifier therefore believes `zenodoClient.fsServiceForDoi`'s
*sandbox* answer and requires independent positive evidence for the
permanent one — that function is total by design, because its caller
must pick a host, so deferring to it wholesale would turn "this string
is not recognizably a sandbox DOI" into "this deposit is permanently
archived".

**Making an archive permanent means depositing again.** There is no
migration to perform, so "Make Permanent" re-deposits on zenodo.org
under a production token and records the new DOI; the sandbox record
stays where it is until Zenodo clears it, which vaibify neither causes
nor observes. The environment archive copies bytes (a fresh `docker
save`, or — only when the image is *positively absent* from the daemon
— the sandbox tarball, downloaded and hash-checked against the record).
The project deposit does not: it is a new production release of the
current publication union, which is a different thing from a byte copy
whenever a local file has changed, and the confirmation says so.

### Three questions about "which Zenodo", and three answers

Reading the wrong one is invisible until something moves, because for
a project that has never changed instance they all agree:

| Question | Authority | Storage |
|---|---|---|
| Where does the recorded primary deposit live? | `dictRemotes.zenodo.sService` | the sync sidecar (produced) |
| Where should the next project publish go? | top-level `sZenodoService` | `project.json` (declaration) |
| Where does the environment deposit live? | that record's own `sZenodoService` | `environment.json` |

A promotion advances only the first, by publishing. It never writes a
declaration on the researcher's behalf: top-level `sZenodoService` is
compared by Level 2 and is shared with *every* declared record, so
flipping it would stale the deposit just minted and send retained
sandbox records to a host that has never heard of them — aborting the
whole Zenodo verify over a promotion that had nothing to do with them.

The consequence is a guard: Zenodo's `newversion` flow asks ONE
instance for a new version of a record it holds, so a publish whose
recorded deposit and declared target disagree is refused locally and by
name, rather than sent out to come back as a bare 404. Both remedies
it names have a button on the Zenodo row, labeled with the site each
acts on, because a refusal pointing at a remedy that does not exist is
worse than no refusal at all. `publish-where-the-record-is` sets the
declaration to the instance holding the record -- the researcher's
explicit choice, writing what the Zenodo settings dialog writes -- so
the next publish is a new version and the chain is kept.
`start-new-concept` retires the recorded identifiers into a superseded
note so the next publish creates a fresh, unlinked record.

### The promotion is bracketed, because a lost DOI cannot be guessed

A promotion mints a permanent DOI in the middle of a long upload. So
intent is written to the sidecar before anything starts, and the
deposit id is made durable the moment the draft exists — *before* the
first byte goes up, not after the publish returns. The record carries
each file's SHA-256, MD5 and size, because Zenodo reports a
deposition file's checksum as MD5 and reconciliation has to compare in
the vocabulary the archive speaks.

Recovery never decides what happened; it asks. Seven outcomes, each
offering only its own actions, and the pair that matters most is
`gone` versus `unknown`: a positive 404 is an answer and licenses a
discard, an unreadable Zenodo is not one and keeps the record. Every
mutating action additionally re-checks that the remote deposit's
description names this promotion — without that, a writable local file
would be the only thing binding a mutation of a public archive to the
intent that started it.

### A deposit is finished when the archive agrees, not when the upload returns

Everything before that point is vaibify reporting on vaibify. The
digest in the record is what the local file hashed to, and a truncated
upload, a dropped byte range, or a stored object that is not the one
sent would leave that record saying exactly what it says now — with
the L2/L3 cells green over an archive that cannot satisfy them.

So both deposit lanes ask the draft what it holds and compare, on the
deposit key, the checksum and the size together. The name alone is
meaningless, because a Zenodo deposit is flat; the size alone would
pass a same-length substitution. It costs one small request rather
than a re-download, because Zenodo computes each file's **MD5
server-side** as the bucket receives it — which is also why the
records carry an MD5 beside their SHA-256. MD5 is the vocabulary the
archive speaks, not the integrity claim; the claim stays SHA-256, and
a checksum the comparison cannot parse reads as *unchecked*, never as
mismatched, so a format change at Zenodo cannot turn verification into
an outage.

**Before the publish, and the ordering is the whole safety property.**
Verifying afterwards would mean failing with a DOI already minted: an
orphan the researcher owns, that vaibify refused to record, and that
nothing can clean up, because a published record cannot be discarded.
Checked in front of the publish, the same disagreement costs a
discardable draft and mints nothing.

What this does *not* prove is retrievability — that the file can still
be fetched and arrives intact. That needs a real download and takes
minutes; conflating the two would let a seconds-long check wear a
claim it has not earned.

The two lanes run on opposite sides of the container wall: the
environment archive uploads from the host, the project deposit from a
script inside the container. They share one implementation because
`zenodoClient` is the only module staged on both sides — two copies of
this comparison would announce their divergence as a deposit that
passed on one lane and failed on the other. The lanes differ in one
check only: the project deposit also refuses a draft serving a file it
did not upload, because `newversion` *inherits* the parent's file list
and a clear that quietly did not happen publishes this version's files
mixed with the last one's while every per-file comparison still
passes. A fresh draft cannot reach that state, so the environment lane
does not ask.


### Most of the ladder is order-free, and the exceptions were never said

A researcher can declare their binaries, answer the determinism
questions and pin a Dockerfile in any sequence; nothing they do undoes
anything else. A handful of remedies are not like that. Regenerating
`MANIFEST.sha256` before `reproduce.sh` pins the hash of the script
about to be replaced, and publishing to Zenodo before attesting puts
an attestation in the archive that does not cover the archived
manifest — which, because deposits are immutable, costs a whole new
version to correct.

Vaibify always *knew* this: it falls out of `flistManifestPathsToPin`,
of the manifest digest `fbL3AttestationCurrent` compares against, and
of `fbAttestationIsPubliclyArchived`. It was stated only as prose,
ten times over, inside `_DICT_L3_REMEDIATION_HINTS` ("push the current
envelope, **then** click Verify now") — a concept the domain kept
naming that the code had no representation for.
`reproducibility/levelOrdering.py` is that representation.

**An edge means one thing: doing the later one first gets UNDONE by
doing the earlier one.** Not "more logical first", not "cheaper
first" — undone. That is the only claim worth interrupting a
researcher with, and it is why there is no edge from the rebuild
attestation to the GitHub mirror: pushing before attesting costs a
second push, which is a nuisance, not a retraction.

**It answers one row, never a plan.** A rendered N-step path has N
ways to be subtly wrong and reads authoritatively while being so; one
answer is wrong in one way, and the researcher finds out in seconds
because they do the thing and nothing improves. So the dashboard shows
a single "Do this next" arrow, and the row it names carries the
reason.

The arrow rides the banner of the **section** holding that row, not
the Project banner (researcher's ruling, 2026-09-14): Artifacts is
where the work is, and the marker travels to Published copies and
then Attestation as the answer moves down the ladder — on the project
banner it would have been a fixed label about a moving target. (The
publication criteria lived in a separate "Published envelope" section
until 2026-09-16, when they became the Level 3 cells of the merged
Published-copies rows; the ordering graph still speaks the criteria's
own keys, `envelopeMirror` and `envelopeArchive`, and the frontend
homes them onto the merged rows through one alias map.) Only
the section whose own rows contain the target may render it, so the
arrow cannot point outside the section it sits on. It also sits inside
a banner whose handler toggles that section, which makes its position
in the delegated-click registry load-bearing: the dispatcher returns
on its first match, so an entry after `.requirement-group-header`
collapses the section over the row it just named.

**Silence is the usual answer and is information.** Two situations
produce it: no edge has both ends live (every remaining blocker is
independent), or more than one root remains (two chains, so there is
no single next step and pointing at one would imply the other is not
ready). The fork at the end of the ladder resolves itself this way —
once the attestation is current, the GitHub and Zenodo envelope rows
are genuinely independent and the arrow disappears exactly when order
stops mattering. An arrow on the wrong row is worse than no arrow,
because it carries more authority than the row it points at.

**The arrow speaks only inside the endgame, including on a return.**
Outstanding Level 2 work silences it (2026-09-16): below Level 2,
publishing is the next step, and a blocked publish row would be the
dashboard refusing the remedy. A 2026-09-28 extension that let the
arrow sequence the endgame for a project *returning* to Level 3 was
withdrawn on 2026-09-29, because it grayed out the push a researcher
needed; a returning project climbs like any other.

The order ships in the poll payload. Re-deriving it in JavaScript
would be a second authority on a question that has one — the mistake
the determinism row made. The arrow's own verdicts must also agree
with what the rows render, which lives in a route module
`levelOrdering` may not import; a test pins the two together, because
that exact drift has already happened once.


## The Replay axis (AI provenance)

The PROOF ladder measures the state of the artifact; the Replay axis
measures the provenance of the process — which AI models did the
work, under what standing instructions, and whether the development
dialogue is preserved. States, each requiring the ones below it:
**untracked → declared** (every model used is declared; vendor +
model ID + date range; open-weights models add weights source and
revision hash; undeclared is the criterion's only failing state and
gates L2) **→ recorded** (the opt-in Prompt Record is enabled and
its first capture reviewed) **→ supervised** (the attribution
watchdog is on: every detected change to a **declared** path during a
watched interval — the outputs, scripts, markers, test sources,
inputs and binaries the poll already stats, not the whole repository
— must attribute to a recorded action channel: pipeline dispatch,
editor save, context write, or an open terminal session, the last
treated as an interval rather than an instant so ordinary work
mid-session does not read as unattributed. Attribution is judged
against the change's own mtime, within a 60-second window bounded at
both ends, so a future-dated event cannot vouch for everything that
follows it. Unattributed changes and manifest drift across hub
downtime become permanent, hash-chained flags that
`gui/attributionLog.py` never removes. Granularity is the window and
the channel, not the file path, and terminal *content* is not yet
captured — both limits are stated in the UI). The verdicts live in
`reproducibility/replayGate.py`; the machine-captured stamp
(`.vaibify/ai_provenance.json` — declared models, SHA-256 of both
standing prompt files, live network-isolation probe, an explicit
trust-base statement) is built by `aiProvenanceStamp.py` +
`gui/aiProvenanceCapture.py`, kept current by a poll side-effect,
and folded into the L3 attestation record (schema v2).

**The instruction stack and the personal layer.** (The dashboard
calls layer 4 **Personal AI Configuration**; `personalLayer` /
`dictPersonalLayer` remain its identifiers, wire path and persisted
key, because renaming a stored schema key would strand every existing
project.) The instructions
governing an AI agent stack in four layers: (1) the harness system
prompt (proprietary — declared via the model ID, unarchivable), (2)
the vaibify-generated container context, (3) the project's own
context file (captured by the project-context feature above), and
(4) the researcher's *personal layer* — private host-side agent
configuration (global instruction file, personal skills, memory,
hooks). Layer 4 is accounted for by a declaration in
`dictAiProvenance.dictPersonalLayer`: one of three statuses —
`none`, `declared-private`, `included` — where *answering the
question* is the L2 criterion (`fbWorkflowDeclaresPersonalLayer`,
gating exactly like the model declaration) and disclosure is never
required. `declared-private` may carry optional **hash
commitments** (`{sLabel, sSha256, iByteCount, sDeclaredIso}`):
the backend hashes a host file and persists only those four fields —
the host path is never stored, logged, or echoed (a missing-file
error names the basename at most). A commitment reveals nothing
about content, but prevents retroactive sanitization: a later
release of the files can be checked against the recorded digests.
The hash route is browser-only twice over — excluded from the
agent-action catalog *and* rejected at the route for requests
presenting the per-container agent token — because an
agent-invokable variant would be a hash oracle over host files.
The declaration route is user-only in the catalog, like the other
L2 consent moments.

**Epistemic contract.** The whole layer is *declared +
tamper-evident*, never proven complete — the same trust model as the
other L2 declarations. Tamper evidence: capture records are
hash-chained and pin their session files' content hashes; the poll
rewrites a hand-edited stamp. Completeness is not provable (no
mechanism can show that no prompt happened off the record), so
coverage intervals make the monitored windows explicit and the UI
renders gaps as gaps. The attestation's trust-base statement names
what is assumed rather than recorded: the host kernel, the Docker
daemon, and the hub, with no host-root bypass.

**Prompt Record threat model.** Captured transcripts land inside a
public (or to-be-public) repository, so the landing zone is the
threat: sanitization happens at capture, never at publish.
`gui/transcriptSanitizer.py` layers exact-value redaction of every
vaibify session secret, detect-secrets' pattern catalog (its two
entropy plugins are excluded — via `scan_line` they carry no usable
threshold and flag ordinary words; verified empirically), a
vendor-token-prefix rule, and a guarded Shannon-entropy supplement
(32+ characters, letters and digits, ≥ 4.5 bits/char) that leaves
code identifiers and git hashes intact. An agent transcript is JSONL,
so a record is redacted as JSON rather than as raw text: the raw line
is scanned for context (detect-secrets' keyword rule needs the key
beside its value), but replacements happen inside the DECODED strings,
which are then re-encoded. Scanning raw text let a record's escapes
hide secrets -- the `n` of a `\n` escape joined the token after it,
so the vendor-prefix rule never saw `ghp_` at a word boundary, and an
escaped quote defeated the keyword rule for `password = "..."` --
and a replacement that swallowed an escape's letter left the record
invalid JSON. Redactions are explicit
`[REDACTED: category]` markers with per-category counts; a human
review gate (catalog-excluded — the agent must never approve its own
transcript) sits before the first capture counts; and the scanner
cannot catch prose the researcher considers private, which is what
the review gate is for.

Two further properties keep the record honest in a shared container.
**Scope:** a session is captured only when the directory its agent
was launched in lies inside the project repository; the agent CLI
files every session under one root, and capturing them all once
published one project's transcripts into another's record.
**Cost:** a pass lists transcripts and lands results under the
mutation drain but fetches and sanitizes outside it, and it
sanitizes only the complete lines appended since the last capture.
That is exact rather than approximate: the sanitizer is line-local
and no redacted secret spans a newline, so the appended result is
byte-identical to a whole-file recapture (a test asserts it). A
trailing partial line waits, because a secret *can* span a mid-line
boundary. Holding the drain through a whole-file rescan once kept
every write route on a container waiting for as long as the agent
kept talking: each turn grew the transcript the next pass rescanned.

The scan itself is pure-Python regex work that holds the interpreter
lock, so a first pass run in a hub thread starved the event loop: a
34 MB history took about 14 minutes inside the hub against 6.6
standalone, and the dashboard lagged throughout. A batch of a
megabyte or more is therefore split at line boundaries (exact, for
the same reason incremental capture is) and scanned in `spawn`ed
worker processes on every core but one; smaller batches, the norm
after the first pass, stay in-process because starting a worker costs
about as much as scanning 100 KB. A pass runs as a task of its own,
and a request waits for it at most 45 seconds before answering that
it is still running, since an in-container agent's client gives up at
60 and used to report a busy host as an unreachable one.

## Where a token may be spent is the researcher's record

A token-bearing action reads its target from a host-side binding record
the researcher writes, never from `project.json`, which the
in-container agent can edit; a confirmation therefore pins exactly what
was reviewed (the workflow key and the target the review offered, both
re-checked when the confirmation arrives, on evidence the hub fetched
itself) so that an agent's edit between the review and the click is
refused as stale rather than confirmed. The Zenodo record kinds are
separate because a workflow spends one token on two different things:
its project record, which `project.json` names and must agree with on
the instance it declares, and its environment archive, which names an
instance and nothing else, so neither confirmation can widen or block
the other and a promotion can be authorized to mint without disturbing
the sandbox record it leaves. Both host stores this touches, the binding
record and the token migration journal, change by reading a whole file
and replacing it, and they run in more than one thread (a migration pass
at connect outside the drain, decisions under it, the hub moving a
target after a deposit), so each read-modify-write holds an `flock` on a
sibling file, and a pass or decision holds a per-project pass lock taken
exactly once (`vaibify/config/lockedJsonRecord.py`).

## Sealed networks and display authorizations beside the lifecycle gateway

Two per-container resources live on the host and are made and removed
by the container's lifecycle, never by anything inside it. Each has a
pure module and a host-state module, split the way the Agent Council's
egress is split, so the part that composes arguments can be tested
without a daemon and the part that touches the daemon is one place.

- **The egress boundary** (`networkMode: web` and `allowlist`).
  `vaibify/docker/egressProxy.py` is the proxy script and its argv and
  environment composition, shared with the council;
  `vaibify/docker/egressAllowlist.py` computes the base allowlist from
  the project's configuration with every entry's reason beside it;
  `vaibify/docker/projectEgress.py` makes the project's internal
  network (gateway mode `isolated`, Engine 28) and proxy sidecar with
  `docker` commands on the host, keyed by the project's stable identity,
  and reads the proxy's log back for the dashboard's Network row.
  `containerManager` calls it immediately before composing the run
  arguments, because the container's proxy variables need the sidecar's
  address, and releases it when the stopped container is removed;
  `vaibify/gui/projectEgressLifecycle.py` reconciles at the hub's start
  and on the remnant reaper's cadence. There is no fallback to a
  gatewayed network: an engine that leaves the bridge an address is
  refused by name.

  The one host destination the proxy serves is the hub, and the hub
  that owns a container can change while the container runs: a second
  hub may take it over, and its agent is then told that hub's port.
  The launch therefore pins no port. Whichever hub connects pins its
  own port, by rewriting `~/.vaibify/egress/<identity>/vaibifyEgressGateway/hubPort`,
  and only then writes the agent's session file, from the same value
  (`agentSessionBridge.fiAgentHubPort`). The proxy re-reads that file
  on every request to the hub's host. As with the X authorization, the
  directory is mounted, not the file, so a replaced file reaches the
  running sidecar. Recreating the sidecar is not an alternative: the
  container's proxy variables name the sidecar's address, which the
  sealed network gives no way to keep. Two measured traps shaped the
  proxy's half. Through colima's file sharing, a replaced file reads
  as missing for about 0.3 s, so a missing file is waited for rather
  than read as "no hub". And the launch used to pin the per-user
  *preferred* hub port from `~/.vaibify/hub-port.json`, which is not
  the launching hub's port when several hubs run. A sidecar started
  before the file existed keeps the port fixed in its argv; the Network
  row names both ports and asks for a restart.
- **The X authorization** (`x11Forwarding: true`).
  `vaibify/host/x11Authority.py` is the helper process that makes every
  X call (an Xlib I/O error ends the process it happens in, so never the
  hub's); `vaibify/docker/x11Authorizations.py` keeps the record under
  `~/.vaibify/x11` and the probe-then-revoke discipline, because a
  restarted X server reuses authorization ids; `x11Forwarding.py` owns
  what is known about the host's X server; `vaibify/gui/x11Lifecycle.py`
  reconciles at start, probes on a cadence and withdraws the `xhost`
  grants earlier versions made. The authorization directory is mounted,
  not the file, so a renewed cookie reaches a running container.

Both records hold no secret: the cookie lives only in the mounted
directory, the proxy's allowlist only in the sidecar's argv.

## JavaScript frontend

The frontend lives under `vaibify/gui/static/` and uses the IIFE
pattern:

```javascript
var ModuleName = (function () {
    // private state
    return { publicApi };
})();
```

There are no build tools, no npm, no ES modules. Modules are loaded
via script tags in the HTML in a specific order. Run
`python tools/listModules.py vaibify/gui/static --format json` for the
current module list with public exports.

### Foundation modules (loaded first)

- `scriptUtilities.js` — `VaibifyUtilities`: pure functions
  (`fnEscapeHtml`, `fsSanitizeErrorForUser`, `fsFormatUtcTimestamp`,
  `fsResolveTemplate`, `fsTestCategoryLabel`).
- `scriptApiClient.js` — `VaibifyApi`: centralized fetch wrapper
  (`fdictGet`, `fdictPost`, `fdictPut`, `fnDelete`, `fbHead`). All HTTP
  calls go through this module.
- `scriptWebSocket.js` — `VaibifyWebSocket`: pipeline WebSocket
  connection, event dispatch via `fnOnEvent(sType, fnHandler)`, pending
  action queue.
- `scriptPolling.js` — `VaibifyPolling`: unified polling manager for
  file-status (5 s) and pipeline-state (10 s) intervals.

### Rendering, feature, and pre-existing modules

The rest of the frontend splits into rendering modules
(`scriptStepRenderer.js`, `scriptStepEditor.js`), feature modules (one
per panel or workflow: pipeline runner, test manager, container
manager, workflow manager, sync manager, dependency scanner, plot
standards, event bindings, file operations, modals, file browser,
directory browser, file pull, repos panel), and pre-existing modules
that predate the 2026-01 refactor (`scriptFigureViewer.js`,
`scriptTerminal.js`, `scriptResourceMonitor.js`,
`scriptSetupWizard.js`). `scriptFigureViewer.js` in particular is kept
as a single cohesive module; see the technical-debt list below.

### Core application

- `scriptApplication.js` — `VaibifyApp`: application state,
  initialization, rendering orchestration. Exposes the public API that
  other modules call.

### State management

`scriptApplication.js` manages all state in three top-level objects:

```javascript
_dictSessionState = {
    sSessionToken, sContainerId, sUserName, dictDashboardMode
}

_dictWorkflowState = _fdictDefaultWorkflowState()
// Contains: dictWorkflow, sWorkflowPath, dictStepStatus,
// dictScriptModified, dictDiscoveredOutputs, dictUserVerifiedAt,
// all file caches, file check timers, undo stack

_dictUiState = {
    iSelectedStepIndex, setExpandedSteps, setExpandedDeps,
    setExpandedQualitative / Quantitative / Integrity,
    bShowTimestamps, iContextStepIndex, sContextFilePath
}
```

`_fnResetWorkflowState()` uses a factory function to reset all fields
atomically, preventing state leaks across project switches. Sets use
`.clear()` rather than reassignment so that references held by the
render context stay valid.

### Rendering

`fnRenderStepList()` is debounced via `requestAnimationFrame`:
multiple rapid calls (from WebSocket events, polling, user clicks)
coalesce into a single DOM rebuild. `fnRenderStepListSync()` is
available for the rare case where the DOM must be read immediately
after rendering.

Every render calls `fnUpdateHighlightState()` to synchronize the
toolbar verification indicator (checkmark and color shift) with the
current project state.

### The PROOF level color has one home

The three level colors are defined once, as `--proof-level-N-color` on
`:root`, and each `body.proof-level-N` points `--highlight-color`,
`--highlight-rgb` and `--proof-icon-filter` at its own. Every accent
that follows the level reads those, and nothing else names a level's
color: the Level 1 purple was once hard-coded in a dozen places, so
Level 2 and Level 3 wore two themes at once. The Level 3 card and its
verify button read the Level 3 color at every level, because they name
that level; status colors (a successful run's pale-blue light, sync
badges) keep their meaning at every level. The toolbar logo is painted
in the level color through an alpha mask, because a filter over its
opaque image tinted the image's own background into a box. Two browser
tests check the result by role at L0-L3:
`tests/browser/testTheLevelColorHasOneHome.py` by computed CSS, with a
sweep of every visible element, and
`tests/browser/testTheLevelMarksRenderTheLevelsHue.py` by the pixels
of the filtered marks, the logo and the terminal cursor.

## Packaging: why runtime resources live inside the package

`vaibify/templates/` and `vaibify/containerImage/` are data trees that
ship in the wheel. They used to sit at the repository root and be
reached with `Path(__file__).resolve().parents[2]` — which is the
repository root only in a checkout. From an installed wheel it is
`site-packages`, so **no wheel ever contained them**: `vaibify init`
printed "No templates found" and exited 0, and the Docker-context lookup
landed on `site-packages/docker`, the Docker SDK's own source directory,
which exists, so an `is_dir()` check passed.

Two resources were reached from the repository root the same way and
were therefore missing from every distribution: the curated agent docs
staged into `/usr/share/vaibify/docs`, and the shell completions. The
docs case was the worse one, because the bundled `vaibify-doc-map` skill
told the in-container agent all six documents were present — so a
wheel-built image did not merely lack docs, it *misdirected the agent*,
and differed materially from a checkout-built image. Those docs now live
at `vaibify/docs/` as symlinks onto the Sphinx sources, so there is one
file to edit and both builders dereference them into real files.

The build context is staged per *build*, not per project, because the
GUI starts builds in worker threads with no serialization: two dashboard
clicks race, and refreshing a shared directory begins with `rmtree`,
which would delete a context out from under a running `docker build`.

**Checking a shipped file is not the same as checking the artifact built
from it.** The release workflow once validated every distribution with
`import vaibify`, which passes for a wheel containing no templates —
exactly what every wheel contained. Its replacement,
`tools/checkInstalledDistribution.py`, resolves every tree, runs
`vaibify init`, executes the shipped example workflow to a figure, and
*assembles a real build context* to check that no curated doc and no
Dockerfile `COPY` source is missing. The first version of that script
spot-checked three files, which is why it passed a distribution whose
assembled context was missing five of six agent documents.

That job is **release-only** by decision (2026-07-28), matching `vspace`,
`bigplanet` and `multi-planet`: a release runs the full support matrix, a
manual run the corners. So a packaging regression can sit on `main` until
the next version is cut. `upload_pypi` needs `build` and `test`, so it is
caught while cutting the release and nothing broken is published — but
the diagnosis arrives during a release rather than beside the change that
caused it. It cannot be a required status check, because it cannot report
on a pull request and every PR would wait on it forever.


## Testing

The test suite lives in `tests/`. Run all non-Docker tests with:

```bash
python -m pytest tests/ -q --ignore=tests/testContainerBuildIntegration.py
```

The `testContainerBuildIntegration.py` tests require a running Docker
container and a configuration passed via the
`VAIBIFY_INTEGRATION_CONFIG` environment variable; they are excluded
from routine runs.

Architectural invariants are encoded as tests in
`tests/testArchitecturalInvariants.py`. That file is the authoritative
source for structural rules about the codebase (leaf modules, route
contracts, path-module conventions, science-agnostic source). When a
rule there changes, the test changes. When the code violates a rule,
the test fails. This is the deterministic half of the documentation
system — see [For Agents](forAgents.md) for the broader methodology.

## Known technical debt

1. `introspectionScript.py` duplicates format-handling logic from
   `dataLoaders.py`. This is inherent: the introspection script runs
   inside Docker containers that cannot import from the host Python
   environment. The duplication is a feature, not a bug.
2. `scriptFigureViewer.js` was not part of the 2026-01 frontend
   refactor. It handles PDF rendering, dual-viewer comparison, and
   history management as a single cohesive module.
3. Re-export blocks across four orchestrator modules
   (`pipelineRunner`, `pipelineServer`, `testGenerator`,
   `syncDispatcher`) exist for backward compatibility. Callers should
   eventually migrate to importing from canonical modules directly.

Each debt item is load-bearing in a specific way: fixing it naively
breaks a working contract. The narrative here exists so a future
contributor can recognize these as deliberate rather than accidental.
