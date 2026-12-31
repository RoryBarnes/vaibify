---
name: dashboard-state-honesty
description: Rules that keep the dashboard from overstating what vaibify knows: a row renders a gate's verdict rather than re-deriving it, a level cell and its rows must fail on the same set, an uncheckable remote is never red, and a configured secret this host cannot resolve degrades loudly. Use when changing WHAT a requirement row, level cell, badge, or poll payload asserts about container or workflow state. Not for explaining why a badge shows the state it shows, and not for reshaping an endpoint's JSON when every assertion in it stays the same.
---

# The dashboard tells the truth or says it does not know

The GUI is the researcher's ground truth. Each contract here exists
because a screen once contradicted the machinery behind it while every
component was internally consistent -- which is the failure mode that
no unit test catches.

The repository-wide rules in `AGENTS.md` still apply; this file is
the detail for this subsystem.

**A failure names its remedy, or offers the diagnosis that will.** A
2026-09-18 audit of the environment hub and the Project Hub found four
shapes of failure reporting: the server's raw text shown verbatim
(Docker's stderr included -- "pull access denied ... repository does
not exist" for an image that had never been built), a description with
no remedy ("Build failed", "Cannot load containers"), silence (a list
frozen at its last good render after a poll 500, a Restart abandoned
after a failed stop with no word), and a real sentence discarded on
the server behind "Pipeline action failed. Check server logs for
details." The rule that closes all four: every user-visible failure
either states what to do, or ends in "Click to run a diagnosis"
(`VaibifyDiagnosis`, backed by `GET /api/system/doctor`, which runs the
same host checks `vaibify doctor` prints so the browser can never say
something the terminal would not). On the server, Docker's text is
translated at the boundary by `dockerErrorDiagnosis` with the daemon's
words kept as evidence, a control-plane refusal passes through the
client sanitizer in its own words because it is written for the
researcher and names the reconcile, and a sentence that names the file
to fix is never collapsed into a generic status. A refusal without a
remedy is a dead end the researcher pays for in a support round trip.

**A configured secret this host cannot resolve DEGRADES, and the
telling is the load-bearing half.** `flistMountSecrets` skips it and
the container starts (ruled 2026-09-05, making the Features page's
"the container will still work but git push will fail" true). All three
methods used to RAISE, before `docker run` was ever composed, so no
container existed to inspect — a researcher met that hours after a
wizard toggle with a `RuntimeError` naming neither the secret nor the
remedy. A silent degrade would be strictly worse than that refusal, so
three surfaces report it from one authority
(`vaibify/config/secretAvailability.py`): the CLI preflight, the hub
log at start, and the dashboard's readiness banner. The dashboard's copy is
RECOMPUTED per settled readiness answer, never remembered — a
researcher who runs `gh auth login` afterwards has fixed the thing it
complains about — and only on the SETTLED answer, because the frontend
polls readiness sixty times while a container boots and `gh auth token`
is a subprocess. Never materialize a secret to discover that it exists;
`fbSecretExists` is written not to.

**A requirement row renders the gate's VERDICT, never re-derives it.**
The Reproducibility-rules row computed "declared" in JavaScript as
"the `dictDeterminism` block is non-empty", while
`fbWorkflowDeclaresDeterminism` required a `true` waiver or a pinned
thread count. The declare form writes `{bAcceptBlasVariance: false}`
when submitted with nothing ticked — non-empty, and a declaration of
nothing — so the row went green, the L3 verify refused, and every
component was internally consistent while the screen contradicted the
machinery (researcher-reported, 2026-08-30). The poll now ships
`bDeterminismDeclared` and `listDeterminismQuestions`; the row renders
them (the poll's `listDeterminismIssues` is read by no row). **A
mirrored predicate in JS is a second authority on a question that has
one** — the slug mirror in `scriptUtilities.js` is tolerated
only because it is display-only with the backend enforcing. Two
corollaries, both from the same report: a reason must distinguish the
shapes it describes ("no block" and "a block that pins nothing" read
identically, and one was false), and a refusal names its cause rather
than pointing at a tab. Guarded by
`tests/testDeterminismRowMatchesItsGate.py` and
`tests/browser/testDeterminismRowFollowsTheGate.py`.

Since 2026-10-17 the question is ONE row, and the rule holds in two
more places. The form renders the backend's `listChoices`, `sWhy` and
`sConsequence` verbatim and sends only the answer: the server, never
the page, decides which execution profile an answer records, and the
row shows the profile the poll says was recorded, not one JavaScript
would pick. And a Level 3 verdict is shown as the SERVER's sentence
WITH its tally ("Reproduced: published comparisons passed; N of M
files differ in their bytes"), never recomputed from per-file outcomes
in the page, and a pass with byte differences is worded and colored as
a pass. An attestation made by the byte-only verifier, or under another
policy or profile, renders as a previous check — true about what it
checked, not accepted now — and its staleness reason
(`sProfileMismatch`) comes from the poll.
`tests/browser/testAssessedVerdictsOnScreen.py` guards the verdict
half. A step whose outputs were made under other settings or hardware
carries the server's neutral note (`dictOutputContextNotes`), never
red (`tests/browser/testOutputContextNoteIsNeutral.py`).

**The page decides no level, no test verdict and no dependency verdict
(ruled 2026-12-27).** The status check lives in one place, the hub. The
page once computed a step's Level 1 for itself (the input declaration,
the sign-off, a fold of the dependency edges, a fold of the tests that
read only the three categories) and lowered the hub's level wherever
that check failed. A step whose one test ran outside the categories was
drawn untested, its files orange and the theme at level 0, beside a
Level 1 the hub had granted; and that page check was the only place a
computing step was required to have a test at all. Five things not to
undo:

- `fiClientProofLevel` returns the hub's `iProofLevel`, and
  `fbStepIsAtLeastLevel1` reads the hub's Level 1 cell. Do not lower
  the level in the page "just between polls": after the researcher's
  own action, ask for one poll (`VaibifyPolling.fnPollFileStatusOnce`).
- The Unit Tests badge draws `sTestVerdict` and each category row draws
  its entry of `dictCategories`, both from `dictTestAnswersByStep`
  (`vaibify/gui/testCategoryAnswers.py`). Every run answer, pipeline test event and
  generation answer carries the same field (`dictTestAnswers`) beside
  the axes, so nothing is folded in the page while a poll is awaited.
- A category with neither tests nor a stated reason reads "No tests":
  muted, never green, never N/A. N/A is for a stated reason, drawn with
  whose reason it is, or for a step that need not answer.
- The Dependencies badge draws `dictDependencyVerdictByStep`, the hub's
  fold of the step's edges (`dependencyEdges.fsFoldEdgeVerdicts`).
- A journey that alters the poll to describe a step the seeded project
  does not hold must carry the hub's answers for that step
  (`tests/browser/hubTestAnswers.py`), or its rows read "No tests"
  over the markers it supplies.

`tests/browser/testThePageDrawsTheHubsTestAnswers.py` is the
kill-confirmed guard; `tests/testDashboardColumnsFrontendContract.py`
holds the deleted functions out. One page-side fold remains and is
recorded in `docs/knownDebt.md` (`fnComputeAggregateTestState`).

**A menu acts on the step it was opened for, and a render does not take
it away.** The sign-off and a test category's actions are chosen from a
menu (`VaibifySyncManager.fnOpenActionMenu`). Every render of the step
list rebuilds the control the menu hangs from, and it once closed every
menu, so a poll landing while the researcher read one took it away. The
menu now stays open and is moved to the rebuilt control; it closes when
the step object at that position was replaced (a reload, a reorder),
because its choice is keyed by position and would land on another step.
A choice is checked again as it is made (renders are held while a
pointer is down, so a reload during the press leaves the menu open),
and the reason dialog re-checks its step when the researcher saves; a
category answer also carries the fingerprint the page held when the
menu opened, which the hub compares before it writes. Opening a menu
sends nothing. `tests/browser/testTheSignOffIsChosenFromAMenu.py` and
`tests/browser/testThePageDrawsTheHubsTestAnswers.py` guard these.

**The hub's answers are keyed by position, so the page drops them when
it moves a step.** After a reorder or a delete made from the page, each
key of `dictTestAnswersByStep` and `dictDependencyVerdictByStep` names
another step until the next poll. They are dropped, which draws no
verdict, and one poll is asked for at once. `dictStepLevels` is not
dropped (an absent cell would draw as not attained, which is also
false); the poll asked for replaces it.

**A level CELL and the rows beneath it must fail on the same set.**
The Project header's L2 cell counts criteria from a fixed tuple
(`_T_WORKFLOW_LEVEL2_BASE_CRITERIA`) and INTERSECTS the live blocker
list against it — so a criterion the gates emit but the tuple omits is
silently dropped and the cell over-reports. That shipped: the tuple
listed only `*-verify-stale` and not `not-in-*`, so a fresh verify that
proved published files DIFFERED painted a check above two orange
Published-copies rows (researcher-reported, 2026-08-30). The scalar
gate `_fbComputeLevel2` was correct throughout, which is what makes
this class nasty — the display disagreed with itself and only the
display was wrong. **When you add or rename an L2/L3 blocker criterion,
check whether the workflow-scope tuple should carry it**; a criterion
absent from the tuple is invisible to the header, not merely
uncounted. `tests/testProjectHeaderNeverOutranksItsRows.py` is the
kill-confirmed guard, and it also pins the opposite error: the two
halves of one remote's check are mutually exclusive by construction, so
neither may charge a service twice.

**A container older than its own `vaibify.yml` says so, and an image
that predates the stamp says nothing.** Everything a researcher writes
in `vaibify.yml` that the BUILD consumes -- repositories, system and
Python packages, base image, Python version, container user, workspace
root, binaries, features -- is baked in at build time, and the
dashboard used to be silent about that. One researcher corrected a
misspelled package and a wrong branch, restarted the container, and met
the same three warnings, having already fixed their cause on disk
(2026-09-21). The build now stamps a hash of those fields as
`configurationFingerprint.S_CONFIGURATION_IMAGE_LABEL`, the readiness
answer compares it with the file as it is NOW, and the banner renders
`listConfigurationDrift` -- the server's sentences, never a predicate
of its own. Three properties hold it honest, and each is a way to turn
it back into a lie:

- **Run-time fields are deliberately OUT of the fingerprint.** Ports,
  bind mounts, secrets, network isolation and the CPU/memory ceilings
  are applied by `docker run`, so they take effect on the next start.
  A fingerprint that covered them would send a researcher through an
  hour-long rebuild to publish a port, which is how a true warning
  becomes one people turn off.
- **No label is *nothing determined*, never drift.** An image built
  before the stamp existed carries none, and the comparison is
  three-state for the same reason `environmentDrift` is.
- **The stamp is the file AS WRITTEN.** The build adds the project's
  own repository to what the container clones; that addition belongs
  to the build context, and `fnPrepareBuildContext` works on a copy so
  it never reaches the fingerprint. When it did, every freshly built
  container claimed to predate the file it was built from
  (researcher-reported, 2026-09-28) --
  `testAFreshBuildStampsTheFileItWasBuiltFrom` drives real `git`.
- **It rides its own key, not `saWarnings`.** That list is headed
  "from the most recent container start"; this is a statement about a
  file the researcher edited since, and filing it there would make the
  banner's own heading false.

`tests/testConfigurationFingerprint.py` is the kill-confirmed guard.

**A remote badge pulses while vaibify is asking, and a failed ask is
never red.** Opening a project re-checks every CONFIGURED remote
(`POST /api/workflow/{id}/remotes/refresh`), the poll REPORTS where
each check has got to (`dictRemoteChecks`), and the badge pulses until
its own answer arrives. Four things hold that honest, and each is a way
to turn it back into a lie:

- A check that could not complete settles UNCHECKABLE with a reason.
  Red means *diverged* — a claim about the remote nobody earned — and
  the cached record on disk stays untouched. The refresh lane's
  `remoteRefreshRoutes._fnCheckOneRemote` compares with nothing
  written and writes only a returned status, through
  `_fnWriteOneStatusUnderACarrier`; the scheduled loop's
  `scheduledReverify.fdictAttemptOneVerify` likewise writes only on
  success. Do not add a write beside either.
- Which remotes pulse comes from
  `scheduledReverify.flistSelectConfiguredServices`, the predicate the
  scheduled loop skips on. A remote absent from `dictRemoteChecks`
  renders exactly as it did before any of this existed.
- A check in flight moves no color. It has compared nothing.
- The CHECKING timeout is evaluated when the state is READ, never on a
  timer: the failure it covers is a worker that never returns, and such
  a worker cannot clear its own flag.

The refresh cannot move into the poll —
`_fdictBuildWorkflowEnvelopeDetail` is built with no extra container
execs and no network I/O. `docs/architecture.md` carries the model.
Its residual paragraph predates the split in `remoteRefreshRoutes`:
each remote is now compared with no carrier held, and only that
service's status write takes a brief mode-(b) carrier, so the residual
has narrowed to a Run Step that lands inside one such write, which is
refused at once and by name (`_fsDescribeBlockingMutationWork`).
`tests/testRemoteBadgeRefresh.py` and
`tests/browser/testARunningRemoteCheckPulsesTheBadge.py` are the
kill-confirmed guards; the browser one reads `animationName` off a live
element, because asserting the CSS class alone passes against a
stylesheet with no rule in it.

- A failed build's safety line is computed from facts measured AFTER
  the failure (`commandBuild.fdictMeasureBuildFailureFacts`: the
  container's state, the previous image, the workspace volume), asked
  only once the daemon has answered, so an unreachable daemon is
  "vaibify could not check the container after the failure" and never
  a lost image; "your files are untouched" only when the volume was
  found. The card renders `fdictDescribeBuildOutcome`, the description
  `vaibify build` prints, and decides none of it.
  `testTheSafetyLineNeverClaimsWhatItDidNotMeasure` is the guard.
- A message about what happened is built from the result payload,
  never fixed text. The test-generation toast claimed "Standards came
  from the LLM fallback" from 2026-04 to 2026-10 although no LLM ran.
  Generated tests carry their generator (`deterministic`,
  `llm-fallback`, `llm`) and the step's test rows show it.

**A remedy must be able to clear the state it is shown for, and a
badge has one judge.** Five contracts from one session (2026-12), each
a screen that contradicted the gate behind it:

- A script-stale step that another blocker outranks shows the hub's
  sentence (`sScriptStaleHint` on its script status, from the function
  that words the blocker) and the page composes none. The page once
  wrote "you edited this step's script" whenever the status read
  modified, which is false of a stale data file and of a script that
  changed while its step ran.
  `test_a_dominated_script_stale_step_shows_the_hubs_sentence` guards
  it.

- The Dependencies badge draws the hub's verdict on each edge
  (`dictDependencyEdgesByStep`). The page once failed an edge because
  the upstream step's test files were newer than this step's outputs,
  a rule the Level 1 gate never had, so regenerating one step's tests
  turned every step below it red. One function judges an edge now,
  `_fsJudgeUpstreamEdge`; do not add a comparison to the page. The
  badge itself is the hub's fold of those edges
  (`dictDependencyVerdictByStep`), never one made in the page. For a
  step with a measured output the flag is "any edge is stale". A step
  with none is not judged, so its flag is left as it stood while its
  edges read unknown; the hub's sentence for such an edge says the step
  has no output to compare and whether it is flagged all the same, and
  the page draws that sentence rather than leaving a dash beside a flag
  it does not explain. `testAnEdgeIsStaleExactlyWhenTheFlagIsSet`,
  `testAStepWithNoOutputKeepsItsFlagAndItsEdgeSaysSo` and
  `test_an_edge_the_hub_calls_current_reads_passed` guard it.
- A test run never paints what the poll will take back. A category is
  set from the marker-derived states for the runs the request made
  (`testCategoryVerdict.py`), on every run entry point, and from the
  exit status only where the marker does not speak. A command that
  exits 0 says nothing about a test file it did not run.
  `testAPassingRunNeverPaintsACategoryThePollWouldTakeBack` guards it.
- After a test run the page says nothing the hub did not. Two toasts
  broke that for every researcher who pressed Replace Tests. The page
  re-sent the verdict with the fingerprint it had read before the run,
  the run had moved the workflow, and the refused save told the
  researcher to re-apply an edit they never made: a test-run answer
  now carries the fingerprints of what the route saved, and the page
  adopts them and sends nothing back. And a poll that read the hub's
  own run mid-flight had it announced as "external": the hub keeps
  which runs it started (`hubStartedTestRuns.py`), the poll ships
  `bHubStarted` with each step's newest run, and the page announces
  only a run the hub did not start. A page that infers either from
  timing is guessing.
  `test_a_test_run_is_followed_by_no_save_from_the_page` and
  `testAPollDuringTheHubsRunAlreadyKnowsItIsTheHubs` guard them.
- "None of the step's test commands names it" is said only when it
  is proved, and it says "names" because commands are all that is
  read: a pytest configuration file can run a file no command names.
  `testCommandCoverage.py` answers declared, not-declared or unknown
  per test file, and the unknown case gets the uncertain sentence. Do
  not go back to splitting commands on spaces: `pytest tests/` and a
  quoted absolute path both read as covering nothing that way. Do not
  read past anything that changes what pytest is given either: a glob,
  a brace list, a variable, `@file`, a `PYTEST_` assignment, `-o`,
  `-c`, `--rootdir` and `-p name` all make the command unknown, since
  `tests/test_*.py` read as a literal path called collected files
  undeclared. `testACommandVaibifyCannotReadIsUnknownNeverNotDeclared`
  and `testAShellExpansionIsNeverReadAsALiteralPath` guard it.
- A warning is not a verdict. A test file no command names whose last
  results still pass is a problem in waiting, and the hub says so
  (`sUndeclaredPassingNote`) on the tier's row and in the orange ⚠
  column while the step keeps Level 1: no blocker, the cell attained,
  every requirement met. Only a file proven undeclared earns it, and a
  category the step declares not applicable makes no claim, because
  the marker is ignored there. Do not turn it into a blocker, and do
  not let the page decide where it applies.
  `testAnUnnamedFileThatStillPassesIsWarnedAboutAndTheStepKeepsLevelOne`
  and
  `test_the_warning_column_is_orange_with_the_sentence_and_level_one_stands`
  guard it.
- A reason only the test generator stated is flagged inside the step,
  never on its banner (ruled 2026-12-28). The reason answers its
  category and the step keeps Level 1, but nobody has checked it, and
  one was false: the generator said a JSON list of records had no keys.
  The hub puts `sWarning` on that category's answer; the page draws an
  orange ⚠ on the Unit Tests row and on the category's note with the
  hub's sentence, and adds nothing to the ⚠ column. The researcher
  stating the reason themselves clears it. Do not move it to the
  banner, and do not let the page decide which answers carry it.
  `testAReasonOnlyTheGeneratorStatedIsWarnedAboutAndStillAnswers` and
  `test_a_reason_only_the_generator_stated_is_flagged_on_the_unit_tests_row`
  guard it.
- The generator states "nothing of this kind" only when that was
  established. A JSON file holding keys in a layout it does not read
  reports `bHoldsUnreadNames`, and the qualitative tier is then an
  error with no reason, so the category stays unanswered.
  `testKeysTheGeneratorCannotReadAreNeverCalledAbsent` guards it.
- A run's answer is an assertion in both directions. Reading a file
  the run did not execute as "untested" is as false as reading it
  "passed" when its earlier results still stand, and it cost a step
  holding Level 1 its level on every Run Tests until two polls put it
  back. A category holding a file no command is known to name, with
  results from an earlier run, is left to the poll: no state in the
  answer, no exit status written, the value from before the run held,
  and `failed` only when one of the run's own tests failed. The kept
  value is as old as the last poll, and that limit is recorded in
  `docs/knownDebt.md`. Do not give a route the poll's hash verdicts to
  close it: currency has one judge.
  `testRunningTheStepsTestsLeavesTheUnrunFilesCategoryAsThePollLeftIt`,
  `testARunNeverPaintsPassedOverAFileThePollCallsOutOfDate` and
  `test_run_tests_never_moves_the_badge_the_notes_or_the_level_one_cell`
  guard it.
- "Scanning" is said only while a dependency scan is in flight
  (`bDependencyScanRunning`, hub memory aged out when read), and a
  control is drawn where its requirement is drawn: the Undeclared
  dependencies row lives in the Level 1 workbench because Level 1
  renders no requirement rows.
  `test_checking_is_said_only_while_a_scan_is_in_flight` and
  `test_an_undeclared_dependency_is_listed_with_its_dismiss` guard it.
