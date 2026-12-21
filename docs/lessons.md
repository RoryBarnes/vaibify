# Lessons from past sessions

Specific mistakes made while building vaibify, each worth remembering
because the wrong answer was the natural one. This file is the long
form; `AGENTS.md` keeps only the handful that change how code is
written on an ordinary day.

The entries are append-only and roughly chronological. When you solve a
problem whose wrong answer was tempting, add a line here rather than to
`AGENTS.md` -- a rule that applies to one subsystem belongs in that
subsystem's skill, and a war story belongs here.

This section records specific mistakes made in past sessions that are
worth remembering. It is empty at initial commit. Add entries as they
come up — one line each, pointing at the offending pattern and the
correct approach.

- The pre-refactor claim route short-circuited to `bClaimed: True`
  whenever a container was already locked, silently admitting a second
  same-hub browser tab. A claim must ARBITRATE (unowned grant /
  same-lease idempotent / foreign 409), never unconditionally succeed;
  `testClaimRejectsForeignLease` guards this.
- A green test suite is not proof of a working guarantee: the
  one-session refactor's owner map was keyed by container *name* on the
  write path but looked up by container *id* at the WebSocket gate, so
  every real hub session would have failed closed — yet the suite stayed
  green because its fixtures used name == id and never drove the live
  WebSocket/viewer paths. When a behavior crosses the
  HTTP/WebSocket/container boundary, assert it with name != id and an
  actual connection, not a unit stub.
- Five parallel agents changed JavaScript in one session and none could
  load a browser; the merged branch was green and the frontend entirely
  unexecuted. A green Python suite says nothing about the frontend.
  Load the page — see "Required after JS changes".
- `VaibifyApp` and friends are declared with `const`, which creates a
  global *lexical* binding, not a `window` property. A probe using
  `window.VaibifyApp` reports `undefined` for a module that is working
  perfectly. Use the bare identifier.
- A startup sweep deleted every "stale" credential file in
  `~/.vaibify/tmp`, including one an existing container had
  bind-mounted for months, leaving it unstartable (Docker fails the
  mount and creates a directory stub where the file was). Age is not
  evidence that a host file is garbage — reachability is. Before
  deleting anything under `~/.vaibify`, ask the daemon what it still
  mounts.
- The fix for the sweep above then never ran: it asked the daemon
  through `.containers.list` on a `DockerConnection`, which has no such
  attribute, inside an `except Exception` that returned "unknown", and
  its unit test passed because the fake it was handed was shaped like
  the Docker SDK client the code expected rather than the class the hub
  actually passes. A test double must be shaped like the production
  object, and a boundary call is proven only against the real class;
  `test_the_sweep_enumerates_mounts_through_the_real_connection_class`
  builds the real `DockerConnection` around a stub SDK client for
  exactly that reason. The reaper registry now records a sweep that
  raises, so the next such failure is visible on the hub.
- A guarantee stated only in prose is not enforced, and mutation
  testing cannot find it: there is no mutant for a guard that was
  never written. `bAgentSafe` was metadata, the force-push hook missed
  every ordinary invocation order, and the science-name scan could not
  match the identifiers it existed to catch — all three passed CI for
  months. When adding a rule here, name the test that fails when it is
  broken.
- An import is not a smoke test. The release workflow validated every
  distribution with `import vaibify; print(__version__)`, which passes
  for a wheel containing no templates and no Docker build context —
  exactly what every wheel contained. The failure was not subtle
  (`vaibify init` printed "No templates found") but it was invisible
  to CI, and `init` exited 0, so even a human running it saw success.
  When a check exercises a component, ask what a *user* does with it.
- A template nobody executes is not a template. The shipped `workflow`
  template put `GenerateSamples` in a directory named `Sampler` —
  which vaibify's own slug contract forbids — and invoked two scripts
  that existed nowhere in the repository. Every new project from it
  opened red and could not run. Three template tests existed; all
  three checked token syntax, none loaded or ran the thing.
- Fixing the instance is not fixing the class. The packaging fix
  repointed the templates and the build context, added a locator, and
  shipped a distribution check — and missed the shell completions,
  which had the identical bug two directories away
  (`dirname(dirname(__file__)) + "completions"`, resolving to a path
  present in no install *and no checkout*). Completion had never
  worked for anyone, and first-run setup wrote a permanent marker
  saying it had. After fixing a resolution bug, grep for every other
  way the codebase reaches outside the package, not just the spelling
  that bit you.
- A marker that records "setup done" must not be written after a step
  that silently did nothing. It is checked forever, so one bad write
  makes the defect permanent for that machine.
- A CI step that reports success for having run nothing is worse than
  no step. The live-Docker job was guarded by `docker info || exit 0`,
  so an unreachable daemon turned it green; `pytest -m docker` was
  selected by no job at all. Both looked like coverage on the workflow
  list. When a check can be skipped, ask what the skip reports.
- A source-mutating tool must not share a working tree. Running
  `reconfirmFalsification.py` beside any other pytest run made that
  run read half-mutated source, producing failures in tests nobody had
  touched — twice diagnosed as flakiness or test-order leakage, which
  is the natural wrong answer. It now mutates only inside a disposable
  git worktree, and refuses a dirty checkout unless
  `--include-local-diff` is passed. Note the diagnostic: with no
  randomization plugin installed, pytest's collection order is fixed,
  so two identical-order runs failing in *different* tests cannot be
  an ordering problem — that pattern means something outside pytest is
  editing the sources.
- **A count of code facts written into this file is wrong within
  weeks.** The carrier migration's route totals were re-typed and wrong
  four times in a single session (14/116, 31/99, 53/77, 60/70), each
  corrected only because somebody happened to notice; auditing for that
  found two more already stale — a "27 test files" that was 28, and a
  "20 unattributable rows" that migrations had reduced to 10. None was
  wrong in substance and all were wrong in fact, which is worse, because
  a reader who checks one and finds it false stops trusting the ones
  they cannot check. **State the mechanism, not the tally**, and where a
  number is genuinely wanted give the command that computes it —
  `PYTHONPATH=. python tools/carrierIntentAudit.py` for carrier
  coverage, `python tools/listModules.py` for structure. This is the
  deterministic-versus-stochastic split from
  [For Agents](forAgents.md) applied to this file: a fact
  that changes when the code changes does not belong in prose that
  does not.
- The carrier migration's only proof was unobservable in the tests that
  would have to observe it. "Forget a carrier and the primitive raises
  loudly" is true of the real `DockerConnection` and false of nearly
  every route test: **the route-test doubles answer a write by storing
  bytes and never consult the admission gate at all.** (Confirm with
  `grep -l 'def fnWriteFile' tests/test*.py | xargs grep -L
  mutationAdmission` — at the time of writing, all but one.) A migrated
  route with its carrier call deleted outright still passed its whole
  route-test file. The fix
  is `tests/testCarrierMigratedRoutes.py` — a double calling the same
  gates, under the same primitive names, at the same points the real
  connection calls them, recording the live admission MODE at each. Assert
  the mode, never merely that nothing raised: "no exception" is equally
  true of a route riding the ambient mint. Every future migration group
  needs an entry there; one verified against the ordinary route tests is
  not verified.
- An external review is evidence, not a verdict. A 2026-07-26 review
  correctly identified the browser/container execution hole and the
  doc drift, and was wrong about the falsification suite being
  order-unstable. A parallel audit over-reported the fixture-collapse
  sweep: of three flagged key pairs only one was real, because
  `sName`/`sDirectory` are *required* to agree by the slug contract
  and no code ever compares `sVersion` to `sExpectedVersion`. Check
  each claim against the source before acting on it; manufacturing a
  change to match a confident report is worse than ignoring it.
- **A falsification mutation detected through a SIDE EFFECT goes inert
  the day that mechanism is deleted, and nothing fails.** Three
  ownership-transfer guards are checked twice on purpose — once before
  anything is minted, once at the commit point — so disabling one copy
  changes nothing a caller can observe. They were killable anyway via
  the DRAINING phase: a doomed transfer must not drain the sitting
  owner's terminals. Deleting that phase (wave 2.4) silently made the
  discriminator vacuous, and for a week the harness reported three
  SURVIVED entries that read as three undefended ownership guards.
  Registry entries now carry `iExpectedOccurrences` so a guard with
  several copies has every one mutated. Two practices follow: when
  deleting a mechanism, grep the falsification docstrings that lean on
  it; and when an entry survives, first ask whether the mutation is
  *observable*, because "the guard is undefended" and "the mutation
  changes nothing" look identical in the report.
- A test that asserts an outcome plus a shared word does not identify a
  cause. The poison-transfer test asserted `S_TRANSFER_REFUSED` and
  `"reconcile" in sMessage` — both equally true of the live-terminal
  guard sitting below it, so the test was satisfied by a container
  carrying no poison at all. Where two guards can produce the same
  refusal, assert the text that names *this* cause.
- A check that can be skipped must say what the skip reported, and a
  check that is *timing out* is saying nothing at all. The macOS
  falsification legs had exceeded their 25-minute ceiling for weeks;
  raising it produced the first one that ever finished and immediately
  exposed seven entries that no daemon-less host can evaluate. A red
  lane nobody can read is indistinguishable from a lane that never ran.
- **A pull request whose base is not `main` runs no CI at all.** Every
  workflow is `on: pull_request: branches: [main]`, so a PR stacked on
  another open branch shows a clean, empty check list — the same shape
  as the older "a pushed branch with no PR runs no browser lane" trap,
  and just as easy to read as a pass. Retargeting the base does not
  trigger the workflows either; `gh pr close` then `gh pr reopen`
  does.
- **A git fixture inherits the machine's `init.defaultBranch`.** A
  host-mode test that pushed `HEAD:refs/heads/main` with `-u` passed
  on a laptop defaulting to `main` and failed all four falsification
  legs on runners defaulting to `master`, because the production
  `git push` was then handed a local branch and an upstream with
  different names. Pin it with `git symbolic-ref HEAD
  refs/heads/<name>` (works on every git version, unlike `init -b`),
  and reproduce a divergence like this locally with
  `GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=init.defaultBranch
  GIT_CONFIG_VALUE_0=master` rather than pushing a guess at CI.
- **A browser-lane test can drive an event shape no browser sends.** A
  Shift+scroll handler was added so a researcher could reach the
  terminal scrollback while an agent held the mouse, and its
  browser-lane test passed in Chromium and Firefox — while the feature
  scrolled nothing at all for every real user. Browsers remap a shifted
  wheel onto the HORIZONTAL axis (`deltaY` 0, magnitude on `deltaX`);
  Playwright's `mouse.wheel` writes `deltaY` whatever the modifier
  state, because it injects at the DOM layer and the remap happens
  below it. The handler read `deltaY`, measured zero lines, and then
  still claimed the event — so the "fix" SUPPRESSED the scroll the user
  would otherwise have had. Driving a real gesture through a real
  browser is not the same as driving the event that gesture produces:
  where an input-layer transform sits between the two, construct and
  dispatch the event yourself. The same caution applies to touch, IME
  composition, and any modifier that changes an axis.
- **Agent-facing docs that specify procedure without semantics produce
  confident invention, not questions.** Four wrong answers reached a
  researcher in one session — qualitative tests are "user-only", an
  unattested AI Declaration blocks L1, making figures standards enables
  qualitative tests, and `iProofLevel` recited at a scientist — and
  every one came from guidance that said how to DO things and never
  what they ARE. The container docs named the three test tiers as a
  list of three words and never defined them; the L1 rule was stated
  without its carve-out; the blocker list existed only on the
  dashboard's poll path, so an agent asked "why am I not at Level 1"
  had raw JSON and nothing else. An agent will not stop at a gap, it
  will fill one. When documenting an action for an agent, state what
  the thing IS and what it does NOT establish, and give it a call that
  returns a verdict rather than fields to infer one from.
- **A local rename re-fingerprints ledger rows, in more than one
  ledger.** Renaming `sFullPath` to `sAbsolutePath` inside one function
  invalidated its row in `mutationInventory.json` (keyed on the
  enclosing scope) AND in `hostCapabilityInventory.json` (keyed on the
  command expression itself). Regenerating the first left the second
  drifted, and `--check` on one ledger reads exactly as clean as
  `--check` on all three. Worse, the first regeneration silently
  dropped that row's recorded security review — it came back
  `UNCLASSIFIED`, drift printed `{}`, and only
  `testTheUnclassifiedBudgetOnlyEverShrinks` noticed. After touching
  any function that composes container commands, regenerate and
  drift-check EVERY generated ledger, and diff the disposition count
  before and after.
- **A guard can be credited with a property the surrounding code
  already supplies, and then it is not a guard.** `_fsLevelCellState`
  checked `bUnknown` ahead of the counts, documented and tested as
  what keeps a stale verify cache out of `attained`. It never did:
  `iSatisfied` counts only `bMet is True`, so an unknown requirement
  already forces `iSatisfied < iTotal` and attainment is impossible by
  the arithmetic alone. All the short-circuit did was erase a
  researcher's positively-verified GitHub mirror behind a "?" because
  Zenodo had never been checked. Three tests defended it and none
  would have failed if the property were gone, because they asserted
  the MARK ("unknown") rather than the property (never `attained`).
  Before preserving a guard, find the line that actually supplies the
  thing it is credited with; and assert properties, not the symptom
  you expect a property to produce.
- **A constant that must equal a derivation has to be pinned to it,
  not re-typed.** `fdictBuildAiDeclarationStep` defaulted `sName` to
  "AI Declaration" and `sDirectory` to the independently-typed
  `"aiDeclaration"`, while the slug contract derives `"AIDeclaration"`
  from that name. Every declaration step vaibify built was therefore
  born violating vaibify's own contract, and the dashboard painted it
  a red error telling the researcher to rename a step the product had
  just created for them. Nothing caught it because creation validated
  the name and the directory independently — the guard existed only on
  the rename path. Two rules: pin the relationship
  (`assert CONSTANT == fsDerive(OTHER)`) rather than the spelling, and
  when a contract is enforced on edit, check whether creation enforces
  it too.
- **A projection that narrows its input set turns a proved failure
  into a green check.** The L2 reverify compared every canonical path
  against GitHub, recorded the AI declaration file as diverged in the
  project's cached sync status — and the per-step projection then intersected
  that divergence list with `_flistStepOutputFiles` alone, so no
  blocker was emitted and the row rendered "Outputs match the GitHub
  mirror". The gate whose purpose is not to overstate publication was
  asserting a match about a file it had just proved did not match.
  Two things to carry forward. When a comparison and its display are
  separated by a projection, the projection's set must be a SUPERSET
  of the comparison's — check that relationship explicitly, because
  both stages look correct in isolation. And a *narrow but accurate*
  label ("Outputs") reads as a broad claim once it sits in a
  requirement row, so it hides the gap rather than disclosing it.
- **A threaded parameter can be accepted and dropped, and every call
  site still reads correctly.** Wiring the GitHub verify cache into
  the badges meant adding one argument to four functions in a chain.
  The third link took it into its signature with a default and then
  called the fourth without it — so every badge silently read
  `unknown`, the honest-but-wrong answer, while a reader checking any
  individual function found nothing amiss. Signatures agreed; the wire
  was cut. Nothing about a green import or a green existing suite could
  see it, because the parameter's absence is indistinguishable from its
  default. Two habits: when threading a value through more than two
  hops, assert it arrives with a value the DEFAULT cannot produce; and
  distrust a change whose new tests all fail the same way, because one
  broken link and one wrong branch look identical from the assertion.
- **`git checkout <file>` to undo a kill-confirm mutation discards the
  fix with it.** Restoring from HEAD reverts every edit in that file,
  not the mutation — and the suite goes green afterwards, because the
  pre-fix code is what the pre-fix tests were written against. Copy
  the file aside and copy it back, and re-grep for a marker string
  from the change before believing the restore.
- **A fake that answers every input cannot exercise an adapter that
  refuses most of them.** `SnapshotRepoFiles` — the adapter the
  file-status poll passes — answers `fbIsFile` only for the paths one
  container exec sampled and raises `KeyError` for the rest, by
  design, because guessing would make a gate silently wrong. Every
  test of the new Level 3 envelope gate drove a hand-written fake
  whose `fbIsFile` answers anything, so all of them passed while the
  shipped gate raised on a dependency-declaration path, 500'd the poll, and
  blanked every badge and level cell on the researcher's dashboard.
  The tests and the code were both self-consistent and neither was
  the product. When a module has a permissive test double and a
  fail-closed production adapter, at least one test must drive the
  real one — and where a set in module A must be a subset of a set in
  module B, pin the relationship, because each edit looks complete on
  its own.
- **Run the mutations locally before pushing; the tool exists.**
  `tools/reconfirmFalsification.py --only <substring>` applies each
  recorded mutation in a disposable git worktree, runs the named test,
  and reports KILLED or SURVIVED — about a minute for a handful of
  entries, against ~20 minutes for a suite and far longer for a CI
  round trip. `--include-local-diff` replays uncommitted work; it
  otherwise refuses a dirty tree, because checking out HEAD would
  report on code you do not have. Three defects reached CI in one
  session that a single narrowed run would have caught, and the agent
  responsible had asserted that no local runner existed — the tool's
  own `--help` said otherwise. `testFalsificationRegistryIsWellFormed`
  is NOT this check: it verifies the mutation text still appears in
  the source, never that a test would notice the mutation.
- **Batch the small fixes; every one costs a full verification cycle.**
  A suite run is ~20 minutes locally and a CI round trip is longer, so
  finishing four small items in four passes spends over an hour to
  learn what one pass would have said. It also hides interactions: the
  blocker fix in one item is what turned another item's "no
  materialized force yet" into three red tests, and a batched run
  surfaced that immediately instead of a cycle later. "Deliberately
  scoped out" is a decision worth stating, but re-check it whenever a
  neighboring change lands — the force that was absent is often
  created by the very next commit.
- **Retargeting a falsification entry is authoring a new mutation, not
  bookkeeping.** When a refactor moves the code an entry points at,
  the natural reflex is to repoint `old`/`new` and move on — it feels
  like updating a reference. It is not: the replacement text has to
  parse AND still kill. One retarget dropped a closing quote
  (`f"(git diff --cached ` for `f"(git diff --cached --quiet || "`),
  producing an unterminated f-string; the static registry check passed,
  because it only asks whether `old` appears in the source, and CI
  reported `ERROR: mutation does not compile` an hour later. Three
  entries were retargeted in that change, two were kill-confirmed, and
  the one treated as clerical was the broken one. Verify every
  retarget the same way as a new guard: apply it, `ast.parse` the
  result, run the named test, see it fail, restore.
- **A new early return converts every downstream guard's test into a
  tautology, and only the marked ones are noticed.** Adding the
  scope-version check to `_fbCachedSyncStatusFullMatch` made it refuse
  fixtures before the SHA, freshness and divergence guards below it —
  and those tests kept passing, because `False` is what they already
  asserted. CI's mutation run flagged the three that were
  `@pytest.mark.falsification`; a fourth was an ordinary unit test and
  was invisible to every lane (verified: deleting the divergence guard
  outright left it green). When adding an early return to a gate, list
  what sits below it and check that each one's test still fails when
  its guard is removed. Shared fixture builders are a control here, not
  a tidiness exercise: a hand-typed fixture gains a newly-required
  field in five files and silently not the other fourteen.
- **A kill-confirmation that edits by non-unique text mutates the
  wrong site and reports a false negative.** `syncDispatcher.py` has
  three byte-identical `(git diff --cached --quiet || git commit …)`
  guards in three functions, so a `str.replace(old, new, 1)` aimed at
  the third silently hit the first. The suite went green, which reads
  exactly like "this guard is not load-bearing" — the conclusion that
  gets a guard deleted. Before believing a mutation survived, `grep -c`
  the target text: more than one occurrence means the edit landed
  somewhere unknown. Mutate by line number, or by text that includes
  the enclosing function's unique context, and print the mutated region
  before running.
- **The obvious assertion often cannot tell two shell chains apart.**
  For `a && b || c && d`, the natural test — "a failed `add` returns
  non-zero" — passes against BOTH the grouped and ungrouped forms,
  because a failed add with a clean index stops either way. The forms
  diverge only when the index is DIRTY: ungrouped, the failure falls
  through to the commit, which succeeds on unrelated staged content and
  pushes it. A docstring claiming the simple case kills the mutant was
  written and was false. When pinning operator grouping, find the input
  where the two parses actually differ, and verify the kill rather than
  reasoning about it.
- **A researcher's project STATE leaks into comments more easily than
  their science does.** The "never hard-code science-specific
  examples" rule is easy to obey for dataset and target names and easy
  to break for everything else: a comment justifying a fix was written
  as `the row reads "19 of 19 files matching"` — a count copied
  straight off the researcher's dashboard while debugging with them.
  It names no science, so it reads as harmless, and
  `testNoScienceSpecificIdentifiersInSource` cannot catch it (the seed
  list matches identifiers, not arbitrary numbers). It is still their
  project pinned into vaibify's source, where every future agent will
  read it as if it were a fact about vaibify. Write the general shape
  — "all files matching" — never the observed instance. The tell is a
  comment containing a number, path, or timestamp you learned from the
  session rather than from the code.
- **Making a gate scope-aware does not make the row beside it
  scope-aware.** The L2/L3 split taught the gates that a drifted
  `reproduce.sh` says nothing about whether the researcher's DATA is
  published — and the Published-copies row kept reporting the verify's
  aggregate counts and listing `reproduce.sh` among the files, so the
  screen went on making exactly the statement the gate had just been
  corrected out of. The researcher saw it immediately; the suite could
  not, because every test asserted the gate. After changing what a
  computation MEANS, grep for the other consumers of the same cached
  record — a summary, a count, a file list — and check each one
  against the new meaning.
- **A cached comparison is a claim about verify-TIME bytes, and read
  time is a different moment.** The envelope gate quoted a Zenodo
  verify's divergence list after the local `environment.json` had been
  regenerated — so the per-file badge (live hashes) showed red while
  the Level 3 cell (this cache) stayed green on the same screen
  (researcher-reported, 2026-09-01). A cached verdict about a file is
  only usable while the file still IS the bytes that were graded:
  record the local hash each path was compared AS
  (`dictComparedHashes` in `syncStatus.json`) and re-check it at read
  time, treating a mismatch or a pre-field cache as UNPROVEN.
  `test_an_envelope_regenerated_after_the_verify_no_longer_passes` is
  the kill-confirmed guard; `_fsEnvelopeStateFingerprint` keeps the
  blocker cache from masking the transition. The same session added
  the twin alert for the other direction of staleness — the envelope
  pinning an image the container no longer runs
  (`fdictAssessEnvelopeImageCurrency`, captured once at connect) —
  because both were found the same way: a rebuild landed, nothing on
  the screen moved.

- **Generated bookkeeping must never be able to overturn a
  scientific verdict.** The conftest vaibify generates writes its test
  marker in `pytest_sessionfinish`, unguarded, so a marker directory
  it could not create ended the session non-zero — over a run that had
  just printed `1 passed`. Every test tier of every step reported
  `exit 1` and the researcher read it as their science failing
  (2026-09-04). Two separate causes had to line up and each is its own
  lesson. The generated file had a container path written into it as a
  literal, which is the `/workspace`-as-constant trap arriving in
  GENERATED output where no source scan looks for it — a generated
  artifact needs the same review as source, and it must locate its
  root rather than be stamped with one. And the refresh that would
  have replaced it is memoized per hub PROCESS and runs only at
  connect, so a `git pull` reinstated the stale copy and reopening the
  project re-probed nothing: **a cache keyed on identity, over a file
  something outside the process can rewrite, is a correctness bug
  wearing a performance optimization's clothes.** Re-probe at the
  moment the content matters. Guarded by
  `tests/testConftestRefreshBeforeRun.py`.
- **A delegated agent that dies mid-edit leaves a half-applied diff
  that `git add -A` sweeps up as if it were finished.** One was cut
  off by an API limit after editing the wizard's page catalog: it
  had deleted a page-list constant the sandbox branch still referenced
  and added nothing that used the new pages, and the commit that
  followed carried that broken half. Before committing a tree another
  agent touched, diff its surface and confirm every symbol it removed
  has no remaining reference (`node --check` catches syntax, not a
  dangling name).
- **A `monkeypatch` guarantee stops at the process boundary, and the
  docstring will not say so.** `tests/conftest.py` promised that "no
  test can read, overwrite, or delete the researcher's real stored
  credentials" while patching only this process; over a hundred test
  files spawn subprocesses, each of which imported the real `keyring`
  and reached the real keychain. It surfaced as four macOS approval
  dialogs during one suite run (researcher-reported, 2026-09-04) —
  the reads being the visible half, while a child reaching
  `_fnDeleteKeyringEntry` would have destroyed a working credential
  silently. When an isolation fixture protects host state, ask what a
  CHILD process sees, and enforce it through the environment children
  inherit. Guarded by
  `tests/testKeychainIsolationCrossesProcesses.py`, which asserts the
  backend the child itself reports rather than the variable the
  parent exported.
- **A terminal that redraws a wrapped line on the wrong row is not
  necessarily a resize bug, even in a pane whose last four defects
  were.** A researcher pasted a command holding curly quotes, the
  pane wrapped it, and history recall painted the second half over
  the prompt row with a blank row beneath (researcher-reported,
  2026-09-13). Every prior on this pane said width: the resize
  ordering, the parked viewport, a `COLUMNS` the shell disagreed
  with. Measured, the pty width equalled xterm's columns on both the
  container and the host path. The cause was the IMAGE: it declared
  no locale, so bash's line editor ran under POSIX and counted each
  byte of a three-byte quote as its own column while xterm painted
  one. The same paste with straight quotes rendered correctly, and
  the same curly paste under `LANG=C.UTF-8` rendered correctly, which
  is what separated the two hypotheses. When a symptom lives at the
  seam between a program's model and the screen, vary the INPUT
  before varying the geometry: a pure-ASCII control and a locale
  control cost one run each, where a geometry hunt costs days. The
  probe that settled it drove a real bash in the real image through
  the hub's own Docker calls and rendered the bytes through the
  shipped xterm.js build, so its verdict is about the researcher's
  path and not a stand-in. `tests/testImageLocale.py` pins the
  locale.
- **A "best-effort" write that fires on a state transition is a write
  nobody consented to.** The envelope refresh on the Level 0 to 1
  crossing regenerated the manifest, the lock and the environment
  snapshot "regardless of bAutoArchive", so the local repo would
  "always reflect the latest verified state". On a CLONE the latest
  verified state is the reader's, and the transition fires the moment
  they approve the steps: the author's `MANIFEST.sha256` was replaced
  without a word, and the manifest check then passed against a
  self-comparison while three data files differed from the author's in
  their last digits (researcher-reported, 2026-09-13). The tell was in
  `git status`, not in the dashboard. Before a hook writes a tracked
  file, ask git whose file it is; and when a check can pass against
  something the tool itself wrote, the check must say which thing it
  read. Guarded by `tests/testForeignManifestGuard.py`.
- **A resolver on the host cannot answer a question about the
  container.** `requirements.lock` was compiled by `uv pip compile` on
  the host from the mirror's loose ranges, so it pinned what the HOST
  interpreter would install: a laptop with Python 3.10 wrote numpy
  2.2.6, scipy 1.15.3 and astropy 6.1.7 -- the last releases for 3.10
  -- for a container running 3.12 with numpy 2.5.2 (measured
  2026-09-13). The entrypoint's own comment promised the image, the
  mirror and the lock "agree by construction"; they agreed only when
  the host and the container happened to share an interpreter. When a
  tool runs on one machine to describe another, the description must
  be built from facts the other machine reports -- here the
  container's `pip freeze` as constraints and its interpreter as the
  target -- and a machine that cannot be asked must refuse rather than
  answer from the wrong side. Guarded by
  `tests/testDependencyPinning.py` and the live compile in
  `tests/testLockInputFallsBackToVaibifyRequirements.py`.
- **A test that asserts on a function's SOURCE TEXT cannot observe
  whether the function runs.** `GET .../level3/readiness` called
  `fdictParsePinnedVersions` through an import path the symbol does
  not live at, so every request raised `ImportError` and 500'd, and
  three dashboard surfaces rendered "unknown" for a question the route
  existed to answer. The guard written for that very function was
  green throughout: it read the handler with `inspect.getsource` and
  checked that the call was spelled there. Source presence is a claim
  about the text; a route's behavior is a claim about a request, and
  only a request can settle it. Five neighboring tests were red,
  including two in the browser lane, which is exactly what the browser
  lane is for. This is the second time the repository has shipped a
  fault the suite was structurally unable to see (the first was the
  owner map keyed by name and read by id) -- and a later draft of the
  plan that fixed it proposed the same mistake again in a new place,
  "parse the conjuncts out of `fbAtLeastLevel3`", which is worth
  recording beside it: the reflex survives the lesson. Source-text
  assertions are right for one thing only -- that two call sites spell
  the SAME constant, where the property genuinely is textual.
  Guarded by `tests/testTheReadinessRouteAnswersARequest.py`.
- **A tool's convenience filter became a scientific claim vaibify
  could not retract.** `pip list` and `pip freeze` hardcode a refusal
  to report three installed distributions whose names shadow stdlib
  modules -- `argparse`, `python`, `wsgiref`
  (`pip._internal.utils.compat.stdlib_pkgs`, read out of a running
  image rather than out of documentation). Vaibify enumerated an
  image's packages with `pip list --format=freeze`, so a project whose
  dependencies pull the `argparse` PyPI backport was told its image
  did not satisfy its own lock: a mismatch that was FALSE and that no
  button could clear, because Regenerate kept re-pinning the version
  the image already had. It blocked Level 3 permanently, from the
  readiness gate and from the shadow's own refusal. The inventory now
  enumerates distributions through `importlib.metadata` -- the stdlib
  record pip itself reads and then filters -- and the lesson
  generalizes past pip: when a measurement is going to be published as
  a fact about an environment, ask the record, not the tool that
  presents the record to humans. Guarded by
  `tests/testTheLockIsCheckedBeforeARerunIsSpent.py::`
  `test_the_inventory_reports_what_pip_refuses_to_show`, which drives
  the shipped command through a real shell over a synthesized
  distribution, because the claim is about what the command SEES.
- **A provisional first paint is worse than a slow one, because it is
  the one that gets clicked.** Opening a project painted the Project
  block green with the ordering arrow on the Rebuild attestation row,
  and five to ten seconds later replaced it with the truth: amber, and
  the arrow on Artifacts. The researcher acted on the interim twice
  (2026-09-15). The structure that produced it recurs: a verdict that
  costs a container exec is measured by a route the dashboard fires on
  open, recorded server-side, and carried back by a LATER poll, so
  every render in between is derived from an answer nobody has yet.
  The block now holds its first paint until the answer AND a poll that
  carries it, and says "this may take a moment" while it waits. The
  tempting alternative -- borrowing the remote badges'
  pulse-while-asking -- was refused on the same reasoning: it trades a
  wrong first paint for a two-stage one and still leaves an interim to
  act on. Guarded by
  `tests/browser/testTheProjectBlockPaintsOnceAndCorrectly.py`, which
  asserts the ORDER of paints against the moment the answer arrived,
  never a duration.
- **A writer that pins its siblings must run last.** The envelope
  generator wrote `MANIFEST.sha256` first and then rewrote two of the
  files it had just pinned — `requirements.lock` and
  `.vaibify/environment.json`, tiers 2 and 3 of the same call. Every
  regeneration therefore produced a manifest that was wrong about two
  of its own entries the instant it landed (measured on a real
  project: manifest at 23:58:40, the two files at 23:58:51 and
  23:58:52). Nothing on the dashboard could see it, because
  `fbVerifyManifestComplete` asks whether every declared path is
  LISTED and nothing about whether the listed hashes are TRUE — the
  same blind spot the Dependency-lock row had. The only thing in the
  product that asked the real question was the Level 3 rerun, which a
  researcher reaches by spending a full re-run of their workflow; it
  reported those two paths as diverged, and both available remedies
  (Verify again, Regenerate) recreated the skew, so Level 3 was
  unreachable for every project vaibify had ever written an envelope
  for. Two guards now, failing on different mutations: the manifest is
  written last, and `fbVerifyManifestMatchesTheFiles` asks whether the
  hashes are true — reporting only a POSITIVE contradiction, because a
  hash nobody could take is unchecked and unchecked is never red.
  Guarded by `tests/testTheManifestDescribesTheFilesItShipsWith.py`.
- **A sampling gap became a fact about a file.**
  `SnapshotRepoFiles.fdictHashFiles` is the one lenient accessor on a
  deliberately strict class: where its siblings raise `KeyError` for a
  path outside the poll snapshot, it answers `sSha256: None`. The
  project-context file was sampled for CONTENT and not for HASH, so
  the AI-provenance stamp's own comparison hashed it to `""`, never
  matched the stamp it had just written, and the poll rewrote a
  canonical file every five seconds for weeks — one log line per tick,
  and a permanently dirty `git status`. The writer used a full adapter
  and the comparer used the snapshot, which is why nothing disagreed
  with itself in any test. The fix is structural: everything the
  snapshot reads is also hashed, pinned by a test over the two sets
  rather than over the one path that bit us. Note the mutation
  arithmetic — breaking the SHARED hash helper makes the stamp agree
  with itself and the mutation SURVIVES; only breaking the comparison
  side reproduces the defect.
  Guarded by `tests/testThePollDoesNotRewriteWhatItReads.py`.
- **An empty failure record is an answer, not a mystery.** A Level 3
  rerun that ends in a pure hash divergence has every step exit
  cleanly, so the capture record is `{}` — "no step reported a
  failure". The attestation row read `{}` as "cause unknown" and asked
  the researcher to report a defect, while the diagnosis (the diverged
  paths) sat two lines higher on the same screen. It is only a mystery
  when nothing is listed either. The general form: when a record has
  three shapes, check that the EMPTY one is not being read as the
  UNKNOWN one — they were told apart correctly one layer down and
  collapsed at the point of rendering.
- **A recovery must know what the researcher gave up on purpose.** The
  page now claims a lapsed project again by itself, and the first build
  of that undid a release: the release removed the claim, a poll still
  in flight was refused for want of it, and the recovery handed the
  project back to a page that had just left. It showed only in a
  whole-file run (the isolated test passed on timing), so the guard is a
  deterministic pair: recovery is refused while a release is in progress
  and while the Environments page is showing
  (`tests/browser/testALostClaimRecoversWhereverItIsMet.py`). The
  general form: an automatic cure for a refusal has to be told about
  every deliberate act that makes the same refusal true.
- **A process vaibify started outlived every owner it had, and nothing
  noticed.** One host accumulated keep-alive processes with no living
  owner, empty lock files without bound, long-lived shells inside a
  container with agents still running in them, and plaintext token
  files no container mounted, while every sweep that should have
  caught them reported nothing. The causes were four shapes of the same
  mistake: a sweep whose failure was swallowed (an attribute error
  inside `except Exception`), a cleanup that ran only on a path the
  owner's death never reaches (a `finally` behind a window close, a
  shutdown hook behind a hang-up uvicorn did not handle), a registry
  that could say what it held but not what it had launched, and a
  test suite that ran the real watchdog against the real daemon with a
  fresh empty registry per test. The general form: anything vaibify
  starts needs a recorded owner, an exit that fires when that owner is
  provably gone, and a reaper whose own outcome is recorded, because a
  cleanup nobody watches is a cleanup that has already stopped.
- **A file vaibify generates and the author commits must never change
  shape again.** Each step's committed conftest carried the whole marker
  plugin, stamped with its generation, so every release that moved the
  generation rewrote it: a reader connected to a clone of a published
  project and immediately had modified tracked files, which the
  reproduction baseline then counted against the project. The refresh
  was doing its job -- the content it replaced really was stale -- and
  that is the trap: a committed file whose content follows vaibify's
  version is a file vaibify will dirty. The fix splits what changes
  from what is committed: a fixed loader is committed once, and the
  plugin it loads lives in a directory that ignores itself
  (`tests/testConftestLoaderKeepsCommittedFilesStable.py`). The general
  form: before writing a file into a researcher's repository, ask
  whether it will be committed, and if so, whether any later vaibify
  could want different bytes there.
- **A panel rebuilt under a pressed pointer swallows the click.** The
  browser fires `click` only when the mousedown and the mouseup land
  on the same element. Two panels rebuild themselves through
  `innerHTML` when a fetch or a poll answers, and both answered inside
  a click on the same afternoon: the AI Declaration's file-state answer
  replaced the sign-off row between a mousedown and a mouseup 29 ms
  apart, and a council poll replaced the chat's Ask button. No handler
  ran and nothing was sent, in two browsers, on two panels this branch
  had not touched, and the Playwright traces were the only thing that
  said so: the request log showed no request, and the click's own
  phase log put the answers between "performing click action" and
  "click action done". `VaibifyUtilities.fnRenderWhenNoPointerIsDown`
  now holds such renders until the pointer lifts, bounded by a second
  so a release the page never hears about cannot freeze a panel. The
  general form: a red whose click sent NO request is a rebuild under
  the pointer, not a slow server, and the trace, not the selector,
  says which (`tests/browser/testAClickSurvivesAPollRender.py`).
- **A pinned image was read as pinned results.** Level 3 promised that
  a clean rerun in the archived image reproduced every byte, and every
  check agreed: the shadow rerun, `reproduce.sh`, the live legs and the
  QuickStart walkthrough. None of them had ever compared two runs made
  on different processors or with different core counts, so none could
  disagree. A rerun on a processor with wider vector instructions than
  the one that made the manifest changed the last digits of every
  regenerated data file: the image pins the software, and NumPy's bundled OpenBLAS picks its kernel
  for the processor it finds. It is the name-vs-id bug again -- a
  fixture in which the two things that differ in the world were the
  same -- one level up. Level 3 now assesses a rerun instead of
  promising bytes, and the cross-machine test compares each runner's
  output with a committed digest made on another machine, never with a
  second run of its own. The
  general form: before a test confirms that two things agree, ask what
  would have to differ between them in the world, and whether the test
  ever lets it.
- **A test hub swept the researcher's live secret files.** Every hub
  runs the `ephemeralSecretFiles` reaper at startup, and the browser
  lane's hub ran it against the real `~/.vaibify/tmp` with a fake
  daemon that reported nothing mounted. Every `vc_secret_<name>_*.tmp`
  older than an hour was then deleted, including the file behind a
  live container's `/run/secrets/<name>` mount. Running one browser
  test with a scratch `HOME` showed the lane deleting such files; it is
  not proven to be the deleter in the incident that surfaced it. That
  incident read as an unrelated failure: on Colima 0.10.3 (virtiofs)
  with Docker Engine 28.4.0, once a `--mount` source is gone, every
  `get_archive` out of the container fails with "Could not find the
  file" while `exec` keeps working, so Verify L3 blamed an intact
  `/workspace/<repo>`. Other runtimes may behave differently, and
  `tests/testArchiveReadNamesAMissingMountLive.py` records what each
  one does. Two fixes followed. The suite resolves the ephemeral root
  into a private directory for the whole session, and the browser fake
  now reports every path as mounted. A failed archive read now names a
  deleted managed secret, but only on positive evidence. The general
  form: a test double that answers "nothing is in use" turns any sweep
  it feeds into a deletion, so a test that runs a real sweep must also
  redirect what that sweep can reach.
- **A rename renamed one of two copies, and "update both" was the
  wrong fix.** A researcher renamed an environment on one computer and
  pushed, and the new name never reached GitHub. The rename rewrote the
  `vaibify.yml` the registry names, the host copy. The build had cloned
  the same repository into the container, and that clone was pushed
  with the old name. The natural fix is to write and commit the new
  name in both copies. Measured in scratch repositories (git 2.50.1),
  that fails both ways. An uncommitted identical change blocks every
  pull that touches the file; staging it survives only a
  fast-forward. Two independent rename commits leave the clones
  diverged, which the dashboard's fast-forward Pull refuses. The
  rename now commits once, in the copy vaibify reads, and the other
  copies receive it through the remote like any other commit. The
  rewrite had also re-rendered the whole file (168 changed lines on a
  hand-written one), which conflicted with any edit made elsewhere; it
  is now one line. Behind it was a worse gap: Docker took the
  container and volume names from the file while the hub checked the
  registry's name, so a pulled rename silently started the
  environment on new, empty volumes. The general form: a shared file
  that carries a per-computer identity needs one authority for the
  identity (the registry), a refusal when the file disagrees, and
  changes that travel through git as single commits.
- **A rename moved the marker and left its digests behind, and no
  click could clear the result.** A step directory was renamed by
  case alone. The marker's recorded directory was rewritten, so the
  poll trusted the marker, but its recorded output digest still named
  the old path. The poll hashes every path a marker recorded; the
  container reported that one missing, and the step was re-flagged as
  modified on every poll, each time saving the workflow. Acknowledging
  the step or running its tests cleared the flag, and the next poll put
  it back. The report written inside the container blamed a one-time
  timestamp change; the hub log showed the same invalidation repeating,
  which is what pointed at the record rather than the file. vaibify's
  own rename cascade had the same gap: it moved the marker and every
  path field of the workflow, but no record KEYED by a path. Three more
  defects stood behind it. The modified-file flag only ever grew, so
  even a true entry outlived its evidence. The Level 1 blocker called
  the step's own changed file an upstream change, for a step with no
  upstream, and listed files that had not changed. And a step with no
  plots recorded nothing at sign-off, so no change to its outputs could
  ever make its sign-off stale. The general form: a record keyed by a
  path must move with the path, a stored flag must leave when its
  evidence does, and a verdict must name the condition it found rather
  than the nearest one that already had a sentence.
- **A control was built on a row its section never drew.** The scan
  for undeclared dependencies shipped with a Rescan button and a
  Dismiss button, both rendered on the requirement-row path. The
  requirement is a Level 1 one, and the Level 1 section of a step is
  its workbench, which draws no requirement rows. The blocker told the
  researcher to rescan, the nearest visible button had a similar name
  and did something else, and the right one existed in the source and
  on no screen. No test read the screen, so nothing failed. A control
  is shipped when a browser test clicks it where a researcher would
  look for it, not when the function that builds it returns the right
  markup.
- **A remedy could not clear the state it was shown for.** Three were
  found in one session. "Rescan dependencies" named a button that was
  never drawn. "Test category never run — run tests" was shown for a
  category that had been run and that running could not clear, because
  an earlier test file left beside its regenerated successor was run
  by no command. "Script edited after output — re-run" could not clear
  when the re-run reproduced the same outputs, because the rule
  compared the script with the sign-off's time, not with the outputs.
  In each the sentence was true of the common case and written once.
  When a state can be reached more than one way, the remedy has to be
  derived from the evidence that produced the state, and a test should
  apply the remedy and assert the state clears.
- **The page kept a rule the gate never had.** The Dependencies badge
  failed a dependency when the upstream step's test files were newer
  than the downstream outputs. The server's rule for the same edge
  compared the upstream file's bytes with the ones the step had
  consumed, and never read test-file times. Regenerating one step's
  tests, with its data untouched, turned every step below it red on
  screen while the level gate reported nothing wrong, and the remedy
  on offer was hours of re-running. The page's rule predated the
  server's content rule and was never retired when that arrived. When
  the server learns to answer a question better, look for the copy of
  the old answer in the page; the fix is for the server to ship its
  verdict per item and for the page to draw it.
- **A reason given for a decision was plausible and false.** An agent
  advised against recording a new field for existing records at the
  first poll, on the ground that the write would change a published
  file and so lower a published project's level. The maintainer agreed
  on that ground. The field lives in the per-machine state file, which
  is gitignored and never published, so the stated consequence could
  not happen. The agent had read where the field was written and had
  not read where that structure is persisted. A claim about what a
  write will disturb is a claim about which file the bytes land in;
  check it there before offering it as a reason, and when a reason
  turns out false, say so and let the decision be made again on its
  merits.
- **A delete was guarded where it was easy to look, not where it
  could go wrong.** The removal of a superseded test file checked that
  neither the tests folder nor the file was a symbolic link, then ran
  `rm` on the path. Nothing looked at the folders above, so a step
  folder swapped for a link carried the delete into another folder,
  and the content check made a moment earlier by the same path agreed
  with it. Two more defects sat in the same few lines. "Not the file
  just written" was decided by comparing names, which is false on a
  file system that ignores case, where the regeneration deleted its
  own replacement. And a file's bytes were read into a value where
  "no file" and "an empty file" were both the empty string, so a test
  beside an empty standards file was deleted as if it had none. Each
  was a question about the file system answered from a string. Ask
  the file system: hold the directory open and act against the
  descriptor, compare device and inode, and keep "absent" a different
  value from "empty". The tests that found these used real links, a
  real hard link and a folder really swapped, which a dictionary of
  paths cannot model.
- **A result was read as a verdict.** The page set a test category from
  the `bPassed` on a run's answer wherever the marker was silent. A
  result has two values and the hub's verdict has more: a category
  whose standards file the hub refused is `error`, and the page wrote
  `failed` over it and saved that. The same shape let one saved test's
  exit status stand as the whole step's unit-test verdict. When the
  server holds a verdict, ship the verdict; a caller that must infer
  it from a narrower fact will infer the nearest thing it can say.
