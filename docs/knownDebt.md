# Known technical debt

These are known, deliberate, and load-bearing. **Do not "fix" any of
them without discussion** -- each one is the honest interim for a
problem whose real fix is a product decision, and several look like
oversights precisely because the honest interim resembles one.

These are known, deliberate, and load-bearing — do not "fix" them
without discussion:

- `introspectionScript.py` duplicates format-handling logic from
  `dataLoaders.py`. Container scripts cannot import from the host.
- `dictCtx` abbreviates "context" although the style guide forbids
  abbreviating words shorter than eight characters. It is the per-hub
  context dictionary every route module receives, and its spelling is
  part of a registration signature used throughout the backend
  (`fnRegisterAll(app, dictCtx)`). Ruled an accepted, documented
  exception (ruling R4, 2026-10-02): neither style scanner flags it and
  it is not to be renamed in passing. `tests/testStyleInvariants.py`
  pins this entry. `el` in the frontend is NOT such an exception; it
  waits for a JavaScript naming lane and must not be mass-renamed
  piecemeal.
- `DockerConnection.fnWriteFileViaTar` no longer builds a tarball. It
  execs a fixed program as the container user and streams the bytes on
  stdin (`vaibify/docker/confinedWrite.py`), because a `put_archive`
  extracts as root and follows symlinks the in-container agent planted.
  The name is kept because the mutation ledger, the falsification
  registry and sixty-odd call sites key on it; renaming it is a
  mechanical follow-up, not a behavior change. `fnWriteTreeViaTar` no
  longer uses `put_archive` either: it streams a tar to a fixed receiver
  program (the same module) that lands each member relative to directory
  descriptors, so a planted symlink is refused rather than followed.
  `fnWriteFileViaTar` is now a thin wrapper over
  `fnWriteFileFromStream`, the streamed funnel: the program copies
  stdin in 1 MiB chunks, fsyncs, refuses a stream whose length differs
  from the stated size, and can refuse to replace an existing file
  (atomically, by hard link, where the filesystem has one). The host
  connection has the same method. `put_archive` must never come back
  for streaming; the streaming write is this one.
- Downloads no longer ask the daemon for an archive. `get_archive` and
  `docker cp` read as root, so a component an agent swapped for a
  symlink after the path check redirected the read.
  `DockerConnection.fiterReadFileConfined` and `fiterReadDirectoryAsTar`
  run fixed programs as the container user
  (`vaibify/docker/confinedRead.py`); the host leg is
  `vaibify/host/hostConfinedRead.py`, held to the same contract by
  `tests/testConfinedReadParity.py`. A final symlink is followed only
  lexically and only inside the authorized root; a folder archive never
  follows a link and holds no member beneath one. The older
  `fiterStreamFile` (daemon archive) still serves callers that have not
  moved.
- `scriptFigureViewer.js` was not part of the 2026-01 frontend
  refactor. Kept as a single cohesive module.
- Re-export blocks exist across `pipelineRunner`, `pipelineServer`,
  `testGenerator`, and `syncDispatcher` for backward compatibility.
  Callers should migrate toward canonical imports over time; do not
  delete the re-exports until external callers are updated.
- `vaibify/reproducibility/githubWorkflow.py` is implemented, tested,
  and **unreachable** — no product code imports it. Kept rather than
  deleted because wiring it expands remote-execution surface, which is
  a product decision. `tests/testOrphanedPublishMachinery.py` fails if
  the docs re-advertise it or if it gains a caller while still marked
  unreachable.
- `condaPackages` is refused at validation rather than installed. The
  Dockerfile installs Miniforge for a non-pip package manager but has
  no `conda install` step and no build argument carries the list, so
  accepting the field produced a container without the requested
  packages and said nothing. Wiring it is the honest fix; refusing is
  the honest interim.
- `terminalContainment.py` and the `terminal` journal kind also
  reconcile records written by EARLIER hub versions — release, the
  safe reaper and shutdown all settle terminal records through
  `fdictTerminateAndProveRecord` — and
  `tests/testTerminalContainmentLive.py` keeps the container
  process-group prover as the standing demonstration that it cannot
  see a `setsid` descendant (`tests/testHostTerminal.py` carries the
  host leg's twin demonstration). This bullet used to say the
  in-memory registry was permanently empty; the terminal came back
  for containers on 2026-08-11 and for host projects on 2026-08-15,
  so live sessions register in production again.
- `commitCarrier.fdictRequestDurableTaskCancel` has no caller and
  refuses everything. Kept deliberately: Python cannot interrupt a
  worker in `asyncio.to_thread`, so there is no honest generic cancel,
  and a reader who finds no function at all re-derives that from
  scratch — or writes one. The refusal is the answer, in the place the
  question is asked.
- The poison axis is NOT subsumed by the journal quarantine. A
  quarantine record survives a crash; it does not fence a socket that
  is open right now. Poison does both — the pipeline lane is refused at
  the gate and revalidated per frame — so the two are complementary,
  not redundant.
- `bAllowEmulation` on an obtained project's registry entry is frozen
  at conversion. The wizard offers the emulation checkbox only when
  the daemon was reachable while the wizard was open and its
  architecture differed from the pin, so a clone converted while
  Docker was unreachable can never consent later: no route updates
  the flag (`fnUpdateImageSource` is called only for the overlay
  fields). The forward switch (`switch-to-pinned-image`) asks the
  question afresh, so switching to building and back is the workaround
  today; a route that updates the flag is the fix, once a researcher
  meets it.
- "Retire this container" is spelled out twice, and `vaibify destroy`
  means something narrower than the dashboard's Delete. The
  stop-or-remove branch plus the keep-alive stop lives in both
  `registryRoutes._fnExecuteStop` and
  `environmentDeletion._fbRemoveContainer`, so both reach the
  lifecycle gateway's primitives from outside it and the second copy
  raised `I_MUTATION_CAPABLE_OUTSIDE_GATEWAY_BUDGET` by two. Homing
  the operation inside `containerManager` would collapse both call
  sites and lower that ratchet by three; it was not done alongside the
  delete feature because `_fnExecuteStop` is patched and
  source-inspected by name from four test modules, so the move needs
  its own change and its own reconfirmation. Separately, the CLI's
  `vaibify destroy` removes only the workspace volume and optionally
  the image — not the container, the credentials volume, the other
  image tags, or the registry entry — so the CLI and the GUI now mean
  different things by "destroy". Widening a CLI command's blast radius
  is a product decision, so the divergence is recorded rather than
  quietly resolved.
- The memory watch never names the process an out-of-memory kill took.
  The kernel writes the victim's name only to the Docker virtual
  machine's own log, which a container can read only when it is
  privileged and shares the host's process namespace -- a container
  vaibify will not create to answer a display question. Guessing the
  victim by comparing process lists before and after would show a
  guess as fact, so the sentence says "a process" and asks the
  researcher to check what was running.
- The memory watch keeps its incident history in the hub's memory
  (`containerMemoryWatch`). A hub restart forgets the kills of
  containers that have since been removed, and a running container's
  kernel counter is reported again, as a `beforeObservation` incident
  whose time vaibify did not see. Persisting the history is possible;
  it was not done because a restart that loses history is honest about
  it, and a store on disk would need its own retention rules.
- A container terminal's prompt reset (`S_PROMPT_RESET_RCFILE` in
  `terminalContainment.py`) is appended after the hooks in the
  researcher's `~/.bashrc`, but a hook that a tool adds to
  `PROMPT_COMMAND` later, at runtime, runs after it. That is harmless:
  the reset is idempotent and hands on the exit status it received, so
  a later hook sees what it would have seen. Running it after every
  hook ever added would mean rewriting `PROMPT_COMMAND` on every
  prompt, which is a larger intrusion into the researcher's shell than
  the defect it would cure.
- A live CPU or memory limit change (`resourceLimitApplication`) runs
  under the per-container mutation lock, so it is serialized with
  guarded writes and with a start's settlement, but not with a stop:
  the stop route holds no such lock (its own comment in
  `registryRoutes` records why). The update is pinned to the container
  id a fresh inspect named, so it can only ever change that container,
  and a stop that lands mid-update makes the re-inspect fail and the
  outcome read "could not be applied", never "applied".

- A `vaibify connect` or `vaibify verify` shell is recorded on the host
  (`~/.vaibify/cliShells/`) and ended when its window closes or, once
  the CLI is provably dead, by the hub's reaper, but it takes no
  container flock and writes no journal record, so it remains
  invisible to the quiescence claim: a project in which only a CLI
  shell has run still reports its quiescence as it did before. The
  record exists for cleanup, not for the claim; giving the claim sight
  of CLI execs is a later step that needs no lock to add.
- An interactive session in a container that no vaibify window or CLI
  opened cannot be attributed: vaibify cannot tell a researcher's own
  `docker exec` or an editor's remote shell from a leak, so the remnant
  panel lists it as *possibly* orphaned and never ends it on its own.
- The `setsid` escape: a descendant that calls `setsid` leaves the
  session the containment record tracks, so every group-based proof,
  the dashboard terminal's, the CLI shell's and the scanner's, can miss
  it. Whether the agent CLIs or their tool subprocesses do this has
  not been measured; measure before building anything on the answer.
- A `caffeinate -s` that is not in vaibify's spawn ledger cannot be
  told from one the researcher started by hand, which the docker-status
  hint invites them to do. It is listed as *possibly* and removed only
  on the researcher's confirmation, start-clock gated.
- A terminal or CLI shell orphaned by a hub that died abruptly runs
  until the next reaper pass, up to ten minutes, or until a hub is
  started. A dead-man switch in the container was considered and not
  built: the VM freezes while the host sleeps, so an in-container
  watcher would kill live sessions on wake, exactly when the researcher
  returns. The reaper logs how many it ends per pass; revisit if that is
  non-zero at more than one hub start in a month.
- Source comments, docstrings and test oracles still cite design
  documents that are no longer in the tree: a path under `design/`, or
  a label such as "design fact 28", "D5", "F7" or "I8". The directory
  was removed on 2026-10-26 (planning documents, not reference
  documentation), and the citations were left in place, because one of
  them is in the frozen `comparisonPolicyV1.py`, which cannot change,
  and several falsification tests name these documents as the
  independent source of their expected values. Each file is in git
  history at `4a15f03b`; read one with
  `git show 4a15f03b:design/<name>.md`. The files were
  `agentCouncil.md`, `agentCouncilContinuationPlan.md`,
  `agentCouncilMultiProviderImplementationPlan.md`,
  `agentCouncilPhase0Findings.md`, `agentCouncilRemediation.md`,
  `agentCouncilReviewCouncil.md`, `agentCouncilVerificationLanes.md`,
  `copiesLevel3MergeAndOrderedEndgame.md`, `cpuClassReproducibility.md`,
  `cpuClassReproducibilityImplementation.md`, `externalServices.md`,
  `level3AttainmentSequence.md`, `permanentArchivePromotion.md` and
  `permanentArchivePromotionImplementation.md`.
- A step rename moves the directory in each test declaration
  (`stepRename._fnRewriteTestDeclarationPaths`) and leaves the test and
  standards files named for the OLD step, while the generator derives a
  file name from the new directory (`testGenerator.fsStepTestSuffix`).
  Changing the rename cascade was deferred by decision. The duplicate
  it used to produce on regeneration is prevented elsewhere: a
  regeneration retires the pair the step declared before
  (`supersededTests`). Code that derives a test file's path from the
  step directory, rather than reading the declaration, has not been
  audited against a renamed step.
- A test file no command names whose results still pass is warned
  about on the dashboard only. No Level 1 blocker exists for it, by
  design, so the agent's readiness answer and the host's PROOF report,
  which list blockers, do not carry the warning.
- A test run says nothing about a category it cannot fully judge: one
  holding a file that no command is known to name, whose results come
  from an earlier run, or one whose only results are an old-format
  marker's counts from an earlier run. The category keeps what the
  last poll said, so its value is as old as that poll. When a step's
  outputs change and its tests run before a poll has seen the change,
  as when a pipeline run rewrites a step's outputs and tests the step
  at once, such a category goes on reading passed until the next poll
  finds the old results out of date. The run did not write that pass
  and holds no hash verdict with which to withdraw it; currency is the
  poll's judgment alone. A file that a command does name is still the
  run's to answer for, so a run that recorded no complete result for
  one (a run of one category when another group's command names the
  file, or a command that selects some of a file's tests) reads the
  category untested until the next poll.
- A stated reason that a test category does not apply is not tied to
  the outputs it was given for. The reason, the generator's or the
  researcher's, stands until it is withdrawn or replaced by tests, so
  a step that later declares a different output data file is not asked
  again (`stepPredicates.fsTestCategoryAnswer` reads only whether a
  reason is stated). The dismissal of a scan-found dependency is bound
  to its script's bytes; a reason has no such binding. Closing it means
  recording the declared outputs with the reason and returning the
  category to unanswered when they differ, and deciding first what a
  changed CONTENT of an unchanged list should do: the generator's
  reason "no column names" stops being true the day a column appears.
  Deferred by the researcher's decision (2026-12-27). A review the
  same day showed the gap can be driven on purpose from the agent
  lane: change the step's declared outputs, generate tests against
  them, and change them back, and the generator's reason stands over
  outputs it never examined. The plainest form is closed (the
  generator's reason is not stored on a step that owes no answer); the
  general one waits on that decision.
- Who stated a reason is recorded only in the Project file
  (`sNotApplicableBy`), and that file lives in the container. The hub
  refuses the agent lane both reason routes and keeps stored reasons
  through every step update, but an agent with a shell in the container
  can edit the file directly, and the hub adopts the file as it finds
  it on the next reload (`workflowReloadDetector`). A reason marked as
  the researcher's can therefore be written without the researcher. The
  same is true of every field of that file; what differs here is that
  the dashboard then prints "your reason". Closing it means holding
  authorship where the container cannot write, as the remote bindings
  are held. Until then the researcher's sign-off is the control.
- Whether a step owes test answers rests on fields the agent lane may
  write. A step owes none when it is interactive or declares no output
  data file; `create-step` and `insert-step` accept `bInteractive` from
  an agent (`update-step` refuses it), and `update-step` may empty
  `saOutputDataFiles`. Both show in the step itself, an interactive
  step carries an `I` label, and neither removes the sign-off.
- A reason recorded before authorship was kept (`sNotApplicableBy`,
  2026-12-27) reads as the test generator's, because the generator was
  the only writer vaibify knew of. Until that date the agent lane could
  have written one through `update-step`, which replaced `dictTests`
  wholesale, so an old reason is not proof the generator derived it. No
  Project file is rewritten to say otherwise: a write on load is how a
  level was once lowered by the act of opening a project.
- The dashboard still folds one test verdict. When the answer to
  running a single test category carries no aggregate,
  `fnComputeAggregateTestState` (`scriptTestManager.js`) folds the
  step's `sUnitTest` from its category states in the page's copy of the
  step. The hub's answer to that route carries the aggregate, the axes
  and its own verdict on every branch (`dictTestAxes`,
  `dictTestAnswers`), so the fold is a fallback that a hub of this
  version does not reach, and the Unit Tests badge reads the hub's
  verdict, never the folded value. It is still a verdict decided in the
  page, and a later step save from the page sends its copy of the
  verification.
- Generating tests rewrites a step's `saTestCommands` from its three
  categories alone (`_fnApplyGeneratedTests`), so a test command added
  by hand, which lives outside the categories, is dropped from the
  list. Its file stays in the `tests/` folder, where the "no test
  command names it" warning then finds it. A hand-added command whose
  file is named for a category can be moved into that category first
  (`move-test-command-into-category`), which keeps it.
- The files of a test category that became N/A are deleted with no
  re-check of their bytes. The deterministic writer judges them when it
  plans (`_flistFilesAPlanWouldOverwrite`) and names them by path
  (`listFilesToRemove`) with no digest, so the confined delete
  (`confinedRemove`) can hold them only to its walk and its file-type
  check: it will not follow a link to them or delete anything but a
  regular file in the step's `tests/` folder, but a file edited between
  the plan and the delete goes. Closing it means recording a digest in
  the writer's plan, as the superseded pairs do.
- The poll overwrites a test category's `error` with whatever the
  marker says of that category (`_fbApplyCategoryState` protects only
  `unnecessary`), so the hub's `error` for a refused standards file can
  be replaced within one poll interval by `untested` or by an older
  recorded result. The routes and the page now keep `error` as the hub
  gave it; the poll's own rule was not changed.
- A whole-step test run folds its aggregate from the category axes
  once the marker speaks, and so does every poll
  (`fbRefreshAggregateTestStates`), which leaves a failing test command
  outside the three categories visible in the run's own answer and
  toast only.
- A sign-off made before sign-offs recorded their scripts
  (`dictUserVerifiedScriptHashes` absent) is judged by the script's
  timestamp, not its bytes, until the researcher signs the step again.
  No poll backfills the record. That is the ruling as it stands, kept
  as the more conservative behavior; recording at the first poll, for a
  script not newer than the sign-off, remains an open option for the
  maintainer.
- The page still reads two things about dependencies for itself.
  `fbAnyUpstreamModified` walks the page's own dependency list to read
  upstream steps' modified-file lists, and feeds
  `fbStepIsAtLeastLevel1`, the page's mirror of the server's Level 1
  rule, which the server's own cell has not yet replaced. And before a
  poll has delivered the hub's edge verdicts, the Dependencies rows
  list the steps the commands name (`_flistComputeStepDependencies`, a
  display mirror) with every row unknown. The edge verdicts themselves
  come only from `dictDependencyEdgesByStep`.
- A route's refusal to dismiss a dependency finding still says "Rescan
  dependencies", the action's name, although the row's button reads
  **Scan again**. The remedy it names, `vaibify do rescan-dependencies`,
  is unchanged.
