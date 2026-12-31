"""PROOF Level 1-3 gate functions.

Single source of truth for the ``iProofLevel`` integer that drives the
dashboard theme. ``fiProofLevel`` short-circuits up the ladder. All three rungs
are implemented here: L1 (Self-Consistent), L2 (Publication) via
``_fbComputeLevel2``'s seven conjuncts, and L3 (Reproducible) via
``fbAtLeastLevel3`` -- L2 plus ``fbL3ReadinessOK``'s verifiers plus every
workflow-scope check ``_fdictL3WorkflowChecks`` returns (attestation, published
envelope, archives). L4 (Traceable), L5 (Regenerated) and L6 (Attested) are
outside vaibify's scope by design; see ``docs/reproducibility.md`` for the
ceiling and ``docs/proofLadder.md`` for the full six-rung ladder.

Per-step L1 predicates live in ``stepPredicates`` (pure leaf module);
L2 predicates are split across this module and ``scheduledReverify``
(sync status cache) / ``aiDeclarationStep`` (step-kind predicate) so
each concern has one owner. The composition lives here so the level
decision lives in one module.
"""

import hashlib
import json
import posixpath
import threading
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from vaibify.config.mutationAdmission import fnReRaiseControlPlaneRefusal

from . import archivePermanence
from . import imageArchive
from . import replayGate
from . import scheduledReverify
from . import syncBookkeeping
from .aiDeclarationStep import fbStepIsAiDeclaration
from .dependencyPinning import (
    S_LOCK_TOOL_INSTALL_HINT,
    flistVerifyRequirementsLock,
)
from .dockerfileLint import flistLintDockerfile
from .declarationFreshness import (
    S_FRESHNESS_STALE,
    S_FRESHNESS_UNKNOWN,
    fbDeclarationFreshnessPasses,
    fdictEvaluateDeclarationFreshness,
)
from .determinismGate import (
    fbWorkflowDeclaresDeterminism,
    flistAuditWorkflow,
)
from .environmentSnapshot import (
    fbEnvironmentDigestPinned,
    fbImageDigestPullable,
    fdictArchiveLineageOf,
    fdictReadEnvironmentJson,
)
from .l3Attestation import (
    fbL3AttestationCurrent,
    fsCurrentManifestDigest,
)
from .manifestWriter import (
    fbWorkflowArchivesTests,
    flistCollectCanonicalRepoPaths,
    flistDeclaredButMissingFromManifest,
    flistParseManifestLines,
)
from .repoFiles import ffilesEnsureRepoFiles, fsRepoRootOf
from .manifestPaths import fdictWorkflowTemplateValues
from .reproduceScriptGenerator import S_REPRODUCE_SCRIPT_FILENAME
from .stepPredicates import (
    S_ANSWER_NOT_REQUIRED,
    S_ANSWER_TESTED,
    S_ANSWER_UNANSWERED,
    T_TEST_CATEGORIES,
    _T_TEST_VERIF_KEYS,
    fbSignOffCoversDataFiles,
    fbStepHasTestCommands,
    fbStepTestResultsGreen,
    fbStepTestsPassing,
    fbStepTimingClean,
    fbStepUserApproved,
    fbTestCategoryAnswerMet,
    fbUnitTestAggregateGreen,
    flistUnansweredTestCategories,
    fsTestCategoryAnswer,
)

__all__ = [
    "F_MAX_STALE_HOURS",
    "TUPLE_COMMON_SCIENTIFIC_BINARIES",
    "fbAtLeastLevel1",
    "fbAtLeastLevel2",
    "fbAtLeastLevel3",
    "S_ACCESS_NOT_PUBLIC",
    "S_ACCESS_PUBLIC",
    "S_COPY_DIFFERS",
    "S_COPY_MATCHED",
    "S_EVIDENCE_UNKNOWN",
    "T_READER_ACCESS_SERVICES",
    "fbGithubRepositoryIsPublic",
    "fbZenodoArchiveIsPublic",
    "fdictDescribePublicAccess",
    "fdictDescribePublishedCopy",
    "fdictArchivedAttestationState",
    "fbL3ReadinessOK",
    "fbEnvelopeMatchesGithubMirror",
    "fbEnvelopeMatchesZenodoArchive",
    "fbStepIsAtLeastLevel1",
    "fbVerifyDependencyLock",
    "fbVerifyDeterminismDeclared",
    "fbVerifyDockerfilePinned",
    "fbVerifyEnvironmentSnapshot",
    "fbVerifyManifestComplete",
    "fbVerifyManifestMatchesTheFiles",
    "flistManifestEntriesContradictingTheFiles",
    "fbVerifyReproduceScript",
    "fbVerifyReproduceScriptCurrent",
    "flistJudgeReproductionFiles",
    "fsDescribeAcceptedReproductionFiles",
    "fbWorkflowDeclaresBinaries",
    "fbWorkflowFullySyncedWithArxiv",
    "flistStepDependedBinaryPaths",
    "flistWorkflowBinaryPaths",
    "fbWorkflowHasArxivConnection",
    "fbWorkflowFullySyncedWithGithub",
    "fbWorkflowFullySyncedWithZenodo",
    "fbWorkflowAiDeclarationAttested",
    "fdictDeclarationFreshness",
    "fdictDeclarationFreshnessForDisplay",
    "fsDescribeStaleDeclaration",
    "fbWorkflowHasAiDeclarationStep",
    "fbWorkflowHasOverleafBinding",
    "fbWorkflowHasProjectRepo",
    "fdictBinaryStaleByStep",
    "fdictComputeStepLevelStates",
    "fdictComputeStepLevelWarnings",
    "fdictComputeWorkflowScopeLevelStates",
    "fdictL3ReadinessGaps",
    "fdictLevel2Gaps",
    "fiComputeProofLevelUpToOne",
    "fiProofLevel",
    "fiLowestNonAttainedLevel",
    "fiStepProofLevel",
    "flistLevel1Blockers",
    "fsLevelOneStanding",
    "S_LEVEL_ONE_STANDING_FAILED",
    "S_LEVEL_ONE_STANDING_PASSED",
    "S_LEVEL_ONE_STANDING_UNKNOWN",
    "S_UPSTREAM_BELOW_LEVEL_ONE_CRITERION",
    "S_UPSTREAM_LEVEL_ONE_UNKNOWN_CRITERION",
    "S_UPSTREAM_REQUIREMENT",
    "fdictScriptStatusWithHints",
    "fsDescribeStaleSignOff",
    "flistLevel2Blockers",
    "S_L3_HOST_MODE_CRITERION",
    "flistLevel3Blockers",
    "fnClearLevelBlockerCache",
    "fcontextLevelComputation",
    "fcontextPinnedEvaluation",
]


F_MAX_STALE_HOURS = 24.0

# Every gate here answers conservatively when a file cannot be read: an
# unreadable manifest means "not verified", not a crash. That is right
# for I/O and catastrophic for a carrier REFUSAL, which is an OSError by
# inheritance — a container-backed filesRepo reaches the exec primitive
# for fbIsFile, fdictHashFiles and fdictStatMtimes, so a missing carrier
# call surfaced as a workflow that quietly LOST a reproducibility level.
# fnReRaiseControlPlaneRefusal is called first in every handler below
# that catches OSError or broader; see its docstring for why narrowing
# the handlers instead does not work.


# Per-call memoization scope for the L1/L2/L3 chain.
#
# ``fiProofLevel`` evaluates L1, then L2 (which internally calls L1),
# then L3 (which internally calls L2, which calls L1). At N=100 steps
# the inner L1 calls iterate the verifications three times even though
# the answer is identical. ``fcontextLevelComputation`` activates a
# thread-local memo dict that ``fbAtLeastLevel1`` / ``fbAtLeastLevel2``
# consult before recomputing. The memo lives only for the lifetime of
# the context — no cross-poll state, no stale-cache risk.
_THREAD_LOCAL = threading.local()


@contextmanager
def fcontextLevelComputation():
    """Activate a per-call memo for ``fbAtLeastLevel{1,2}``.

    Use inside ``fiProofLevel`` or any other path that drives the L1/L2/L3
    chain repeatedly on the same workflow + project-repo pair. Outside
    the context, the gates fall back to uncached evaluation so individual
    callers (e.g. the auto-archive envelope-refresh hook) keep their
    existing behavior.
    """
    _THREAD_LOCAL.dictMemo = {}
    try:
        yield _THREAD_LOCAL.dictMemo
    finally:
        _THREAD_LOCAL.dictMemo = None


def _fdictActiveLevelMemo():
    """Return the active per-call memo, or None when no context is active."""
    return getattr(_THREAD_LOCAL, "dictMemo", None)


# One observation at one instant. A PROOF receipt records the gates'
# verdicts, requirements and evidence as ONE observation, so all of
# them must see the same clock and the same network answers: the gate,
# the gaps and the blockers each read the clock and each ask arXiv,
# and a verdict taken at 23h59m beside a blocker list taken at 24h01m
# is no observation at all. Kept apart from the level memo, which is
# not nest-safe (its exit sets None rather than restoring), so a gaps
# call inside a capture cannot drop the pin.
@contextmanager
def fcontextPinnedEvaluation(datetimeEvaluatedAt):
    """Pin the gates' one clock read; ask each arXiv question once.

    While active, ``_fbCachedSyncStatusFresh`` measures age against the
    pinned instant, ``flistLevel2Blockers`` neither reads nor writes its
    cross-poll cache (whose key carries no instant), and each arXiv
    question is asked once and its answer -- an error included -- is
    replayed. Nest-safe: entry saves the thread's previous pin and
    answers, exit restores them. Yields the answers dict.
    """
    datetimePreviousPin = getattr(
        _THREAD_LOCAL, "datetimePinnedEvaluation", None)
    dictPreviousAnswers = getattr(_THREAD_LOCAL, "dictPinnedAnswers", None)
    _THREAD_LOCAL.datetimePinnedEvaluation = datetimeEvaluatedAt
    _THREAD_LOCAL.dictPinnedAnswers = {}
    try:
        yield _THREAD_LOCAL.dictPinnedAnswers
    finally:
        _THREAD_LOCAL.datetimePinnedEvaluation = datetimePreviousPin
        _THREAD_LOCAL.dictPinnedAnswers = dictPreviousAnswers


def _fbEvaluationIsPinned():
    """Return True while a pinned evaluation is active on this thread."""
    return getattr(_THREAD_LOCAL, "datetimePinnedEvaluation", None) is not None


def _fdatetimeEvaluationInstant():
    """Return the pinned instant, or the clock when nothing is pinned."""
    datetimePinned = getattr(_THREAD_LOCAL, "datetimePinnedEvaluation", None)
    if datetimePinned is not None:
        return datetimePinned
    return datetime.now(timezone.utc)


def _fgenericAskArxivOnce(tQuestion, fnAsk):
    """Return ``fnAsk()``; under a pin, ask each question once and replay it.

    An ``ArxivError`` is replayed too: asked a second time, a failure
    must not turn into a success inside one observation.
    """
    from . import arxivClient
    dictAnswers = getattr(_THREAD_LOCAL, "dictPinnedAnswers", None)
    if dictAnswers is None:
        return fnAsk()
    if tQuestion not in dictAnswers:
        try:
            dictAnswers[tQuestion] = (True, fnAsk())
        except arxivClient.ArxivError as error:
            dictAnswers[tQuestion] = (False, error)
    bAnswered, genericAnswer = dictAnswers[tQuestion]
    if not bAnswered:
        raise genericAnswer
    return genericAnswer


# Cross-poll blocker-list memo.
#
# Each poll calls ``flistLevel1Blockers``, ``flistLevel2Blockers``, and
# ``flistLevel3Blockers`` once. Each call walks every step (and per-step
# scripts/manifests/sync caches) even when nothing about the workflow or
# the on-disk inputs has changed. The memo here keys on a fingerprint
# of (workflow-relevant-content, mod-time-vector, repo-root,
# script-status) so a re-poll on identical inputs returns the previous
# list without re-walking. Bounded LRU keeps the working set small;
# ``fnClearLevelBlockerCache`` is the test/invalidation hook.
_I_BLOCKER_CACHE_MAX_ENTRIES = 8
_DICT_BLOCKER_CACHE = OrderedDict()


def fnClearLevelBlockerCache():
    """Discard every cached blocker list (tests + invalidation hooks)."""
    _DICT_BLOCKER_CACHE.clear()


def _fnBlockerCacheStore(tCacheKey, listResult):
    """Insert listResult under tCacheKey with LRU eviction."""
    if tCacheKey in _DICT_BLOCKER_CACHE:
        _DICT_BLOCKER_CACHE.move_to_end(tCacheKey)
        _DICT_BLOCKER_CACHE[tCacheKey] = listResult
        return
    _DICT_BLOCKER_CACHE[tCacheKey] = listResult
    while len(_DICT_BLOCKER_CACHE) > _I_BLOCKER_CACHE_MAX_ENTRIES:
        _DICT_BLOCKER_CACHE.popitem(last=False)


def _flistBlockerCacheLookup(tCacheKey):
    """Return the cached list for tCacheKey, or None on miss."""
    listCached = _DICT_BLOCKER_CACHE.get(tCacheKey)
    if listCached is None:
        return None
    _DICT_BLOCKER_CACHE.move_to_end(tCacheKey)
    return listCached


def _fsWorkflowBlockerFingerprint(dictWorkflow):
    """Return a SHA256 over workflow fields that influence blocker lists."""
    listEntries = []
    for dictStep in (dictWorkflow or {}).get("listSteps", []) or []:
        if not isinstance(dictStep, dict):
            listEntries.append(None)
            continue
        listEntries.append(_fdictBlockerRelevantStep(dictStep))
    dictTopLevel = _fdictWorkflowTopLevelFingerprint(dictWorkflow)
    sCanonical = json.dumps(
        {"listSteps": listEntries, "dictTop": dictTopLevel},
        sort_keys=True, default=str,
    )
    return hashlib.sha256(sCanonical.encode("utf-8")).hexdigest()


def _fdictBlockerRelevantStep(dictStep):
    """Capture the per-step fields that determine blocker output."""
    from vaibify.gui.pipelineUtils import fbStepHasUnseededRandomnessWarning
    dictRelevant = {sKey: dictStep.get(sKey) for sKey in (
        "sName", "sDirectory", "sLabel", "sStepKind",
        "saOutputDataFiles", "saPlotFiles",
        "saInputDataFiles", "bNoInputData",
        "saDataCommands", "saPlotCommands", "saTestCommands",
        "saSetupCommands", "saCommands", "saDependencies",
        "dictVerification", "dictTests", "sLastUserUpdate",
        "bInteractive", "dictUnrunTestFiles",
    )}
    dictRelevant["bUnseededRandomnessWarning"] = (
        fbStepHasUnseededRandomnessWarning(dictStep))
    return dictRelevant


def _fdictWorkflowTopLevelFingerprint(dictWorkflow):
    """Capture top-level workflow keys that influence blocker output.

    ``dictRemotes`` matters here: the arXiv criteria are keyed on the
    recorded connection, so adding or removing a remote must bust the
    cached L2 blocker list on the next poll.
    """
    return {sKey: (dictWorkflow or {}).get(sKey) for sKey in (
        "sPlotDirectory", "sProjectRepoPath", "sFigureType",
        "listDeclaredBinaries", "bNoStandaloneBinaries",
        "dictDeterminism", "dictRemotes", "dictAttestation",
        # The AI-provenance declarations feed the workflow-scope
        # ai-models-undeclared / personal-layer-unanswered blockers;
        # without this key a model declared after the first poll
        # left its blocker cached until an unrelated edit.
        "dictAiProvenance",
        # The host-held push binding decides which remote a GitHub
        # record is evidence about, so a push to another remote must
        # bust the cached L2 and L3 lists.
        scheduledReverify.S_HOST_GITHUB_BINDING_KEY,
    )}


def _fsModTimesFingerprint(dictNewModTimes):
    """Return a SHA256 over the per-step mod-time vector."""
    if not dictNewModTimes:
        return "empty"
    listPairs = sorted(
        (str(sKey), value) for sKey, value in dictNewModTimes.items()
    )
    sCanonical = json.dumps(listPairs, sort_keys=True, default=str)
    return hashlib.sha256(sCanonical.encode("utf-8")).hexdigest()


def _fsScriptStatusFingerprint(dictScriptStatus):
    """Return a SHA256 over the script-status dict, or ``"none"``."""
    if not dictScriptStatus:
        return "none"
    sCanonical = json.dumps(
        dictScriptStatus, sort_keys=True, default=str,
    )
    return hashlib.sha256(sCanonical.encode("utf-8")).hexdigest()


def _fsFreshnessVerdictFingerprint(dictUnknownFreshnessByStep):
    """Return a SHA256 over the unknown-freshness verdicts, or ``"none"``.

    Part of the Level 1 cache key, because the verdicts are an input of
    the gate that nothing else in the key carries: two polls whose
    workflow, mtimes and script status agree can still differ in
    whether the container could be asked about a step's files.
    """
    if not dictUnknownFreshnessByStep:
        return "none"
    sCanonical = json.dumps(
        {str(iStep): sorted(listPaths) for iStep, listPaths in
         dictUnknownFreshnessByStep.items()},
        sort_keys=True,
    )
    return hashlib.sha256(sCanonical.encode("utf-8")).hexdigest()


def _fsSyncStatusFingerprint(filesRepo):
    """SHA over the remotes' sync caches so verify-completion busts L2/L3.

    The previous L2/L3 cache keys ignored
    ``scheduledReverify.fdictReadCachedSyncStatus`` results, so a GitHub
    or Zenodo verify-completion that did not change the workflow content
    left blocker lists stale on the dashboard. Including the cache
    contents in the fingerprint forces a re-compute the next poll after
    any verify writes a fresh ``sLastVerified`` / ``sLastSha`` / status
    field. Returns ``"none"`` when the repo has no sync cache yet.
    """
    listEntries = []
    # Overleaf joined with ruling F5: a bound project's Overleaf check
    # is a Level 2 blocker, so its verify must be able to clear one.
    for sService in ("github", "zenodo", "overleaf"):
        try:
            dictStatus = scheduledReverify.fdictReadCachedSyncStatus(
                filesRepo, sService,
            )
        except (OSError, ValueError) as error:
            fnReRaiseControlPlaneRefusal(error)
            dictStatus = None
        listEntries.append((sService, dictStatus or {}))
    if not any(d for _s, d in listEntries):
        return "none"
    sCanonical = json.dumps(listEntries, sort_keys=True, default=str)
    return hashlib.sha256(sCanonical.encode("utf-8")).hexdigest()


def _fsSyncFreshnessFingerprint(filesRepo):
    """Return each remote record's freshness, evaluated NOW, for a cache key.

    The stale criteria depend on the clock as well as on the record, and
    nothing rewrites a record whose verify fails (a laptop offline for a
    day), so a list cached while a record was fresh would otherwise be
    served after it aged past ``F_MAX_STALE_HOURS``: the header counting
    a record the scalar gate refuses.
    """
    listFresh = []
    for sService in ("github", "zenodo", "overleaf"):
        try:
            dictStatus = scheduledReverify.fdictReadCachedSyncStatus(
                filesRepo, sService,
            )
        except (OSError, ValueError) as error:
            fnReRaiseControlPlaneRefusal(error)
            dictStatus = None
        listFresh.append(_fbCachedSyncStatusFresh(
            dictStatus, F_MAX_STALE_HOURS))
    return json.dumps(listFresh)


def _fsRepoFingerprint(filesRepo):
    """Return a stable identifier for the repo adapter or path."""
    sRepoRoot = fsRepoRootOf(filesRepo)
    return sRepoRoot if isinstance(sRepoRoot, str) else "unknown"


def fiProofLevel(
    dictWorkflow, filesRepo, dictScriptStatus=None, *, bHostProject,
    dictUnknownFreshnessByStep=None,
):
    """Return the integer PROOF level (0..3) for a workflow.

    Short-circuits up the ladder so each gate runs at most once. Wraps
    the L1/L2/L3 chain in ``fcontextLevelComputation`` so the inner
    recursive calls (L2 -> L1, L3 -> L2 -> L1) hit a memo instead of
    re-iterating every step. ``dictScriptStatus`` threads through to
    L1 so callers with mtime info honor the script-stale criterion.
    ``dictUnknownFreshnessByStep`` (``{iStepIndex: [paths]}``) does the
    same for the poll's unchecked-freshness verdicts: a step whose test
    results could not be compared with its files is not Self-Consistent.
    ``filesRepo`` is a project-repo path string (host clone) or a
    ``repoFiles`` adapter (container or poll snapshot).

    ``bHostProject`` is keyword-only with NO DEFAULT, for the reason
    :func:`flistLevel3Blockers` states: Level 3 is defined by a pinned
    container image, so a host project cannot reach it by any amount
    of work, and a caller that forgot to ask must meet a TypeError
    rather than hand a host project a Level 3 it can never hold.
    """
    if _fbRemoteDataMarkersHoldLevelZero(dictWorkflow):
        return 0
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    with fcontextLevelComputation():
        if not fbAtLeastLevel1(
            dictWorkflow, filesRepo, dictScriptStatus,
            dictUnknownFreshnessByStep,
        ):
            return 0
        if not fbAtLeastLevel2(dictWorkflow, filesRepo):
            return 1
        if not fbAtLeastLevel3(dictWorkflow, filesRepo, bHostProject):
            return 2
        return 3


def fiComputeProofLevelUpToOne(dictWorkflow, filesRepo):
    """Return ``min(fiProofLevel(...), 1)`` without running the L2 or L3 gates.

    For a caller that asks only whether a change crossed Level 1 -- the
    step save's auto-archive, which used to compute the whole ladder
    twice per click. Once a project is at Level 2 those gates hash every
    published file through the container, so a researcher's sign-off
    waited seconds for a comparison whose answer it never read. Same
    remote-data-marker rule and same Level 1 gate as ``fiProofLevel``;
    a test pins the two equal.
    """
    if _fbRemoteDataMarkersHoldLevelZero(dictWorkflow):
        return 0
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    with fcontextLevelComputation():
        return 1 if fbAtLeastLevel1(dictWorkflow, filesRepo) else 0


def _fbRemoteDataMarkersHoldLevelZero(dictWorkflow):
    """Return True while an unresolved pull marker holds the project at 0.

    Unresolved pull markers gate the whole ladder (spec §4.5 condition
    2, ruling R2, approved 2026-08-15): a set marker means remote data
    may sit on disk with no committed record of its origin, and a
    workflow that cannot account for its inputs is not Self-Consistent.
    Reconciliation — the next successful run of the marked step —
    clears it; nothing else may. One rule for both level readings.
    """
    return bool(dictWorkflow.get("listUnresolvedRemoteDataMarkers"))


def fbAtLeastLevel1(
    dictWorkflow, filesRepo, dictScriptStatus=None,
    dictUnknownFreshnessByStep=None,
):
    """Return True iff the workflow meets the L1 Self-Consistent gate.

    L1 requires a git project repo, a non-empty step list, and no
    per-step blocker from ``flistLevel1Blockers``, whose docstring
    lists the criteria. When ``dictScriptStatus`` is provided, the
    script-stale criterion also blocks the gate; callers without
    script-status info preserve the historical truth-table. The same
    holds for ``dictUnknownFreshnessByStep`` and the
    ``test-freshness-unchecked`` criterion.
    """
    dictMemo = _fdictActiveLevelMemo()
    if dictMemo is not None and "bL1" in dictMemo:
        return dictMemo["bL1"]
    bResult = _fbComputeLevel1(
        dictWorkflow, filesRepo, dictScriptStatus,
        dictUnknownFreshnessByStep,
    )
    if dictMemo is not None:
        dictMemo["bL1"] = bResult
    return bResult


def _fbComputeLevel1(
    dictWorkflow, filesRepo, dictScriptStatus=None,
    dictUnknownFreshnessByStep=None,
):
    """Uncached L1 evaluation — the body of the original gate.

    Delegates to ``flistLevel1Blockers`` so the boolean gate and the
    per-step diagnostic surface share one implementation: no blockers
    means L1 is clean. Preserves the historical contract — an empty
    workflow or a missing project repo still returns False.
    """
    if not fbWorkflowHasProjectRepo(filesRepo):
        return False
    listSteps = dictWorkflow.get("listSteps", []) or []
    if not listSteps:
        return False
    listBlockers = flistLevel1Blockers(
        dictWorkflow, {}, filesRepo, dictScriptStatus,
        dictUnknownFreshnessByStep,
    )
    return len(listBlockers) == 0


def flistLevel1Blockers(
    dictWorkflow, dictNewModTimes, filesRepo,
    dictScriptStatus=None, dictUnknownFreshnessByStep=None,
):
    """Return per-step L1 blockers with per-file granularity.

    Each entry uses the unified blocker schema (Section A of the
    PROOF-ladder plan)::

        {"iLevel": 1,
         "iStepIndex": int,
         "sStepLabel": str,
         "sScope": "step",
         "sCriterion": str,
         "listOffendingFiles": [repo-relative paths],
         "listOffendingUpstreamSteps": [0-based step indices],
         "sRemediationHint": str}

    ``sCriterion`` is one of ``"input-data-undeclared"``,
    ``"user-not-approved"``, ``"upstream-modified"``,
    ``"outputs-modified"``, ``"script-stale"``, ``"axis-not-green"``,
    ``"test-category-unanswered"``, ``"test-freshness-unchecked"``,
    ``"attestation-stale"``,
    ``"upstream-below-level-one"`` or ``"upstream-level-one-unknown"``.
    ``test-category-unanswered`` fires for a step that must answer its
    test categories (``stepPredicates.fbStepMustAnswerTestCategories``)
    when one has neither tests nor a stated reason; the entry names
    them in ``listUnansweredCategories``. It is not a failing test: no
    test exists to fail.
    The last two go to a step with no blocker of its own when a step it
    depends on does not hold Level 1 (or cannot be checked): a step is
    no more self-consistent than the outputs it uses. A step that has
    its own blocker keeps it and carries ``sUpstreamLevelOneCriterion``,
    ``listUpstreamBelowLevelOne`` and ``sUpstreamLevelOneHint`` instead,
    so its cell still lists the requirement it fails.
    ``test-freshness-unchecked`` fires for a step whose test axes are
    green but whose recorded digests the poll could not compare with
    the files (``dictUnknownFreshnessByStep``, ``{iStepIndex: [paths]}``,
    per poll and never persisted): it is not a failure, it is the
    absence of the check, and no Level 1 may be shown attained on it.
    ``input-data-undeclared`` fires when a
    step neither lists ``saInputDataFiles`` nor carries the explicit
    ``bNoInputData`` declaration — a Project whose input contract is
    unstated is not self-consistent. ``script-stale`` fires when the
    step's script has been edited after its declared outputs landed;
    suppressed when the outputs' hashes still match ``MANIFEST.sha256``
    (fresh clones). ``upstream-modified`` fires when an upstream step's
    outputs changed (``bUpstreamModified``); ``outputs-modified`` when
    the step's own files did (``listModifiedFiles``), and names exactly
    those files. Priority order is ``input-data-undeclared`` >
    ``upstream-modified`` > ``outputs-modified`` > ``script-stale``
    > ``axis-not-green`` > ``test-category-unanswered`` >
    ``test-freshness-unchecked`` >
    ``attestation-stale`` > ``user-not-approved``.
    The list is sorted by ``iStepIndex`` so rendering order is
    deterministic. Returns ``[]`` for an L1-clean workflow or one with
    no project repo.

    Entries may also carry an optional ``dictOffendingFileHints``
    field, ``{sRawPath: sHint}``, keyed by paths exactly as they
    appear in ``listOffendingFiles``, holding a per-file remediation
    tooltip. Emitted by ``upstream-modified`` (names the modified
    upstream steps), ``attestation-stale`` (output changed after the
    researcher attested), and ``axis-not-green`` when the non-green
    cause is marker drift (``outputs-changed``). Consumers must
    tolerate its absence — older payloads do not carry it.

    ``axis-not-green`` entries additionally carry ``sSubState``, one
    of ``"failed"`` / ``"outputs-missing"`` / ``"outputs-changed"`` /
    ``"untested"`` — the machine-readable cause behind the prose hint
    (same priority ladder, via ``_fsAxisNotGreenSubState``).

    Entries may carry an optional ``dictOffendingFileMarks`` field,
    ``{sRawPath: "stale" | "failed" | "missing"}``, whose keys exactly
    mirror ``listOffendingFiles``. Emitted by ``axis-not-green``
    (drift files ``"stale"``, ``outputs-missing`` ``"missing"``,
    ``failed`` ``"failed"``; the ``untested`` sub-state attaches no
    marks), ``upstream-modified`` and ``outputs-modified`` (all
    ``"stale"``), ``script-stale``
    (all ``"stale"``), and ``attestation-stale`` (all ``"stale"``).
    Consumers must tolerate its absence.
    """
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    # The scan verdict reads script hashes and the scan annotation,
    # neither of which the workflow or repo fingerprint can see, so the
    # verdict itself joins the key (the declaration-freshness pattern).
    dictDependencyStates = _fdictDependencyStatesByStep(
        dictWorkflow, filesRepo)
    tCacheKey = (
        "L1",
        _fsWorkflowBlockerFingerprint(dictWorkflow),
        _fsModTimesFingerprint(dictNewModTimes),
        _fsRepoFingerprint(filesRepo),
        _fsScriptStatusFingerprint(dictScriptStatus),
        _fsFreshnessVerdictFingerprint(dictUnknownFreshnessByStep),
        json.dumps(dictDependencyStates, sort_keys=True, default=str),
    )
    listCached = _flistBlockerCacheLookup(tCacheKey)
    if listCached is not None:
        return listCached
    listResult = _flistComputeLevel1Blockers(
        dictWorkflow, dictNewModTimes, filesRepo, dictScriptStatus,
        dictUnknownFreshnessByStep, dictDependencyStates,
    )
    _fnBlockerCacheStore(tCacheKey, listResult)
    return listResult


def _fdictDependencyStatesByStep(dictWorkflow, filesRepo):
    """Return each scanned step's dependency verdict (``dependencyFindings``)."""
    from .dependencyFindings import fdictDependencyStatesByStep
    return fdictDependencyStatesByStep(
        dictWorkflow, filesRepo, _fdictUpstreamStepsByConsumer(dictWorkflow))


def _flistComputeLevel1Blockers(
    dictWorkflow, dictNewModTimes, filesRepo, dictScriptStatus,
    dictUnknownFreshnessByStep=None, dictDependencyStates=None,
):
    """Uncached L1-blocker evaluation — the body of the original gate.

    A step whose scan-found dependencies are unreconciled or not current
    carries ``sDependencyState`` on whichever blocker dominates it, so
    the step's cell sees that state even when another criterion wins
    the glyph. ``sDependencyCause`` rides beside it and says why a scan
    is not current (``dependencyFindings``).
    """
    if not fbWorkflowHasProjectRepo(filesRepo):
        return []
    listSteps = dictWorkflow.get("listSteps", []) or []
    if not listSteps:
        return []
    if dictDependencyStates is None:
        dictDependencyStates = _fdictDependencyStatesByStep(
            dictWorkflow, filesRepo)
    dictUpstreamByStep = _fdictUpstreamStepsByConsumer(dictWorkflow)
    dictBlockerByStep = {}
    for iStepIndex, dictStep in enumerate(listSteps):
        dictState = dictDependencyStates.get(iStepIndex) or {}
        dictBlocker = _fdictBuildStepBlocker(
            dictWorkflow, iStepIndex, dictStep,
            dictNewModTimes, dictUpstreamByStep,
            dictScriptStatus, filesRepo, dictUnknownFreshnessByStep,
            dictState,
        )
        if dictBlocker is not None:
            if dictState.get("sState") in _T_DEPENDENCY_BLOCKING_STATES:
                dictBlocker["sDependencyState"] = dictState["sState"]
                dictBlocker["listDependencyFindings"] = list(
                    dictState.get("listFindings") or [])
                dictBlocker["sDependencyReason"] = dictState.get(
                    "sReason", "")
                dictBlocker["sDependencyCause"] = dictState.get(
                    "sCause", "")
            dictBlockerByStep[iStepIndex] = dictBlocker
    _fnApplyUpstreamLevelOne(dictWorkflow, dictBlockerByStep,
                             _fdictUpstreamLevelOneByStep(
                                 listSteps, list(dictBlockerByStep.values()),
                                 dictUpstreamByStep,
                                 dictUnknownFreshnessByStep))
    return [dictBlockerByStep[iStepIndex]
            for iStepIndex in sorted(dictBlockerByStep)]


def _fdictBuildStepBlocker(
    dictWorkflow, iStepIndex, dictStep,
    dictNewModTimes, dictUpstreamByStep,
    dictScriptStatus=None, filesRepo=None,
    dictUnknownFreshnessByStep=None, dictDependencyState=None,
):
    """Return the single dominant blocker dict for a step, or None.

    Priority: ``input-data-undeclared`` > ``upstream-modified`` >
    ``outputs-modified`` > ``script-stale`` > ``axis-not-green`` >
    ``test-category-unanswered`` > ``test-freshness-unchecked``
    > ``attestation-stale`` > ``user-not-approved``. The declaration
    criterion leads because it
    is a contract gap, not a freshness signal — until the researcher
    states what raw data the step consumes (or that it consumes
    none), no freshness verdict about the step is meaningful.
    The first applicable criterion wins so a step never emits two
    blockers; the dashboard's banner glyph therefore has a deterministic
    single source. Corrupt step entries (``None``, non-dict, missing
    ``dictVerification``) cannot satisfy any criterion and are surfaced
    as ``user-not-approved`` so the L1 gate matches its historical
    defensive contract. AI-declaration steps emit no L1 blocker at
    all: the declaration is a publication artifact, so its sign-off
    is enforced by the LEVEL 2 gate (``ai-declaration-unattested``).
    """
    if not isinstance(dictStep, dict):
        return _fdictUserNotApprovedBlocker(dictWorkflow, iStepIndex)
    if fbStepIsAiDeclaration(dictStep):
        return None
    if _fbStepInputDataUndeclared(dictStep):
        return _fdictInputUndeclaredBlocker(dictWorkflow, iStepIndex)
    sDependencyState = (dictDependencyState or {}).get("sState")
    if sDependencyState == S_DEPENDENCY_UNRECONCILED_STATE:
        return _fdictDependencyUnreconciledBlocker(
            dictWorkflow, iStepIndex, dictDependencyState)
    if not fbStepTimingClean(dictStep):
        return _fdictTimingBlocker(
            dictWorkflow, iStepIndex, dictStep,
            dictNewModTimes, dictUpstreamByStep,
        )
    if _fbStepScriptStale(
        iStepIndex, dictStep, dictScriptStatus, filesRepo,
    ):
        return _fdictScriptStaleBlocker(
            dictWorkflow, iStepIndex, dictStep,
            (dictScriptStatus or {}).get(iStepIndex),
        )
    if not fbStepTestResultsGreen(dictStep):
        return _fdictAxisNotGreenBlocker(
            dictWorkflow, iStepIndex, dictStep, filesRepo,
        )
    listUnanswered = flistUnansweredTestCategories(dictStep)
    if listUnanswered:
        return _fdictTestCategoryUnansweredBlocker(
            dictWorkflow, iStepIndex, listUnanswered)
    listUnchecked = (dictUnknownFreshnessByStep or {}).get(iStepIndex)
    if listUnchecked:
        return _fdictFreshnessUncheckedBlocker(
            dictWorkflow, iStepIndex, listUnchecked,
        )
    if sDependencyState == S_DEPENDENCY_NOT_CURRENT_STATE:
        return _fdictDependencyNotCurrentBlocker(
            dictWorkflow, iStepIndex, dictDependencyState)
    return _fdictUserDispositionBlocker(
        dictWorkflow, iStepIndex, dictStep,
        (dictScriptStatus or {}).get(iStepIndex),
    )


S_DEPENDENCY_UNRECONCILED_STATE = "unreconciled"
S_DEPENDENCY_NOT_CURRENT_STATE = "not-current"
_T_DEPENDENCY_BLOCKING_STATES = (
    S_DEPENDENCY_UNRECONCILED_STATE, S_DEPENDENCY_NOT_CURRENT_STATE,
)
_DICT_DEPENDENCY_PSEUDO_CRITERIA = {
    S_DEPENDENCY_UNRECONCILED_STATE: "dependency-unreconciled",
    S_DEPENDENCY_NOT_CURRENT_STATE: "dependency-scan-not-current",
}


def _fdictDependencyUnreconciledBlocker(
    dictWorkflow, iStepIndex, dictDependencyState,
):
    """Build the ``dependency-unreconciled`` blocker for one step.

    The scanner found this step's script reading another step's
    declared output, and the workflow neither declares the edge nor
    records the researcher dismissing it: the graph the workflow JSON
    states is missing an edge its own scripts take.
    """
    listFindings = dictDependencyState.get("listFindings") or []
    dictIndexById = {
        dictStep.get("sStepId"): iIndex for iIndex, dictStep in enumerate(
            dictWorkflow.get("listSteps", []) or [])
        if isinstance(dictStep, dict)}
    sFound = "; ".join(
        f"{dictFinding.get('sScriptPath')} reads "
        f"{dictFinding.get('sScannedPath')} "
        f"({dictFinding.get('sUpstreamStepId')}'s "
        f"{dictFinding.get('sMatchedOutput')})"
        for dictFinding in listFindings)
    return {
        "iLevel": 1,
        "iStepIndex": iStepIndex,
        "sStepLabel": _fsLabelForStep(dictWorkflow, iStepIndex),
        "sScope": "step",
        "sCriterion": "dependency-unreconciled",
        "listOffendingFiles": sorted({
            dictFinding.get("sScriptPath", "") for dictFinding in listFindings}),
        "listOffendingUpstreamSteps": sorted({
            dictIndexById[dictFinding["sUpstreamStepId"]]
            for dictFinding in listFindings
            if dictFinding.get("sUpstreamStepId") in dictIndexById}),
        "listDependencyFindings": listFindings,
        "sRemediationHint":
            "Undeclared dependency: " + sFound + ". Declare it with a "
            "{step:<id>.<stem>} token or saDependencies, or dismiss it.",
    }


def _fdictDependencyNotCurrentBlocker(
    dictWorkflow, iStepIndex, dictDependencyState,
):
    """Build the ``dependency-scan-not-current`` blocker for one step.

    Not a failure: the scan's findings no longer describe the files, or
    the scan failed, so nothing is known about this step's hidden
    reads until it is scanned again. The remedy follows the cause, and
    never says a scan is running: this gate cannot know.
    """
    return {
        "iLevel": 1,
        "iStepIndex": iStepIndex,
        "sStepLabel": _fsLabelForStep(dictWorkflow, iStepIndex),
        "sScope": "step",
        "sCriterion": "dependency-scan-not-current",
        "listOffendingFiles": [],
        "listOffendingUpstreamSteps": [],
        "sRemediationHint":
            "Dependency scan not current: "
            + (dictDependencyState.get("sReason") or "unknown reason")
            + ". " + _fsRescanRemedy(dictDependencyState.get("sCause")),
    }


S_RESCAN_COMMAND_REMEDY = "run `vaibify do rescan-dependencies`."


def _fsRescanRemedy(sCause):
    """Return what clears a scan that is not current, for its cause."""
    from .dependencyFindings import (
        S_CAUSE_CHANGED, S_CAUSE_OUTSIDE_REPOSITORY,
    )
    if sCause == S_CAUSE_CHANGED:
        return ("The dashboard rescans a changed script by itself; to "
                "scan now, " + S_RESCAN_COMMAND_REMEDY)
    if sCause == S_CAUSE_OUTSIDE_REPOSITORY:
        return ("Move the script into the project repository, or name "
                "one inside it in the step's command.")
    return ("Scan again from the step's Undeclared dependencies row, or "
            + S_RESCAN_COMMAND_REMEDY)


# A step uses its upstream steps' outputs, so it is no more
# self-consistent than they are: a step below one that does not hold
# Level 1 does not hold it either (researcher ruling, 2026-12-24, after
# a step attained Level 1 under a Dependencies row reading failed).
S_UPSTREAM_BELOW_LEVEL_ONE_CRITERION = "upstream-below-level-one"
S_UPSTREAM_LEVEL_ONE_UNKNOWN_CRITERION = "upstream-level-one-unknown"
S_UPSTREAM_REQUIREMENT = "upstream-at-level-one"
S_LEVEL_ONE_STANDING_PASSED = "passed"
S_LEVEL_ONE_STANDING_FAILED = "failed"
S_LEVEL_ONE_STANDING_UNKNOWN = "unknown"


def fsLevelOneStanding(sCellState):
    """Return whether a step holds Level 1, as far as a step below it goes.

    Read off the step's Level 1 cell state. ``passed`` for an attained
    cell, and for a not-applicable one: a step Level 1 does not apply
    to (the AI declaration) holds no step below it back. ``unknown``
    for a cell that says nothing. Every other state is ``failed``. The
    Dependencies row and the gate's upstream requirement both read
    this, so the row and the cell beside it cannot disagree.
    """
    if sCellState in ("attained", "not-applicable"):
        return S_LEVEL_ONE_STANDING_PASSED
    if not sCellState or sCellState == "unknown":
        return S_LEVEL_ONE_STANDING_UNKNOWN
    return S_LEVEL_ONE_STANDING_FAILED


def _fsStepLevelOneCellState(dictStep, setCriteria, listUncheckedFiles):
    """Return the Level 1 cell state the step will render, from its criteria.

    The same requirement list, counts and state rule the cell builder
    uses. An inactive step reads ``not-started`` here where the cell
    may read ``unassessed``; both are ``failed`` standings, and so is
    a corrupt step entry, which the gate blocks as not approved.
    """
    if not isinstance(dictStep, dict):
        return "not-started"
    listRequirements = _flistStepLevel1Requirements(
        dictStep, setCriteria, listUncheckedFiles)
    iSatisfied, iTotal, bUnknown = _ftCountsFromRequirementList(
        listRequirements)
    sInactivityState = (
        "not-started" if _fbStepHasNoActivity(dictStep) else None)
    return _fsLevelCellState(iSatisfied, iTotal, sInactivityState, bUnknown)


def _fsUpstreamCriterionFor(listStandings):
    """Return the upstream criterion for the standings of the steps below."""
    if S_LEVEL_ONE_STANDING_FAILED in listStandings:
        return S_UPSTREAM_BELOW_LEVEL_ONE_CRITERION
    if listStandings:
        return S_UPSTREAM_LEVEL_ONE_UNKNOWN_CRITERION
    return ""


def _fnResolveLevelOneStanding(iStep, dictContext):
    """Resolve one step's standing, its upstream steps' first.

    A step met again while it is being resolved is a cycle in the
    graph, which proves nothing: it reads unknown to the step that
    reached it.
    """
    dictResult = dictContext["dictResult"]
    if iStep in dictResult or iStep in dictContext["setVisiting"]:
        return
    dictContext["setVisiting"].add(iStep)
    listSteps = dictContext["listSteps"]
    listUpstream = sorted({
        iUpstream for iUpstream in dictContext["dictUpstream"].get(iStep, [])
        if iUpstream != iStep and 0 <= iUpstream < len(listSteps)})
    for iUpstream in listUpstream:
        _fnResolveLevelOneStanding(iUpstream, dictContext)
    dictBelow = {
        iUpstream: dictResult.get(iUpstream, {}).get(
            "sStanding", S_LEVEL_ONE_STANDING_UNKNOWN)
        for iUpstream in listUpstream}
    dictBelow = {iUpstream: sStanding for iUpstream, sStanding
                 in dictBelow.items()
                 if sStanding != S_LEVEL_ONE_STANDING_PASSED}
    sCriterion = _fsUpstreamCriterionFor(list(dictBelow.values()))
    setCriteria = set(dictContext["dictCriteria"].get(iStep, set()))
    if sCriterion:
        setCriteria.add(sCriterion)
    dictResult[iStep] = {
        "sStanding": fsLevelOneStanding(_fsStepLevelOneCellState(
            listSteps[iStep], setCriteria,
            dictContext["dictUnchecked"].get(iStep))),
        "sCriterion": sCriterion,
        "listBelow": sorted(dictBelow),
    }
    dictContext["setVisiting"].discard(iStep)


def _fdictUpstreamLevelOneByStep(
    listSteps, listOwnBlockers, dictUpstreamByStep,
    dictUnknownFreshnessByStep,
):
    """Return ``{iStep: {"sStanding", "sCriterion", "listBelow"}}``.

    ``sStanding`` is the step's Level 1 standing counting the steps it
    depends on; ``sCriterion`` names the upstream requirement it fails
    (``""`` when every upstream step holds the level) and ``listBelow``
    the upstream steps that do not. Resolved upstream first, so a
    failure two steps up reaches the bottom of the chain.
    """
    dictContext = {
        "listSteps": listSteps,
        "dictCriteria": _fdictLevel1CriteriaByStep(listOwnBlockers),
        "dictUpstream": dictUpstreamByStep or {},
        "dictUnchecked": dictUnknownFreshnessByStep or {},
        "dictResult": {},
        "setVisiting": set(),
    }
    for iStep in range(len(listSteps)):
        _fnResolveLevelOneStanding(iStep, dictContext)
    return dictContext["dictResult"]


def _fsUpstreamLevelOneHint(dictWorkflow, sCriterion, listBelow):
    """Return the sentence naming the steps that hold this one back."""
    sLabels = ", ".join(
        _fsLabelForStep(dictWorkflow, iUpstream) for iUpstream in listBelow)
    bOne = len(listBelow) == 1
    sTheir = "its" if bOne else "their"
    if sCriterion == S_UPSTREAM_LEVEL_ONE_UNKNOWN_CRITERION:
        return (
            "Whether " + sLabels + (" holds" if bOne else " hold")
            + " Level 1 could not be checked, and this step uses "
            + sTheir + " outputs: it cannot hold Level 1 until that is "
            "known. Open " + sLabels + " to see what is unchecked.")
    return (
        sLabels + (" does" if bOne else " do") + " not hold Level 1, and "
        "this step uses " + sTheir + " outputs: it cannot hold Level 1 "
        "until " + ("that step does" if bOne else "they do") + ". Open "
        + sLabels + " to see what holds " + ("it" if bOne else "them")
        + " back.")


def _fdictUpstreamBelowLevelOneBlocker(dictWorkflow, iStepIndex, listBelow):
    """Build the ``upstream-below-level-one`` blocker for one step."""
    sHint = _fsUpstreamLevelOneHint(
        dictWorkflow, S_UPSTREAM_BELOW_LEVEL_ONE_CRITERION, listBelow)
    return {
        "iLevel": 1,
        "iStepIndex": iStepIndex,
        "sStepLabel": _fsLabelForStep(dictWorkflow, iStepIndex),
        "sScope": "step",
        "sCriterion": "upstream-below-level-one",
        "listOffendingFiles": [],
        "listOffendingUpstreamSteps": list(listBelow),
        "sRemediationHint": sHint,
    }


def _fdictUpstreamLevelOneUnknownBlocker(
    dictWorkflow, iStepIndex, listBelow,
):
    """Build the ``upstream-level-one-unknown`` blocker for one step.

    Not a failure: an upstream step's own Level 1 could not be checked
    (a test-freshness or dependency-scan answer is missing), so nothing
    is known about this step's either.
    """
    sHint = _fsUpstreamLevelOneHint(
        dictWorkflow, S_UPSTREAM_LEVEL_ONE_UNKNOWN_CRITERION, listBelow)
    return {
        "iLevel": 1,
        "iStepIndex": iStepIndex,
        "sStepLabel": _fsLabelForStep(dictWorkflow, iStepIndex),
        "sScope": "step",
        "sCriterion": "upstream-level-one-unknown",
        "listOffendingFiles": [],
        "listOffendingUpstreamSteps": list(listBelow),
        "sRemediationHint": sHint,
    }


def _fnApplyUpstreamLevelOne(dictWorkflow, dictBlockerByStep, dictVerdicts):
    """Give each step held back by an upstream step its blocker or note.

    A step with no blocker of its own gets the upstream blocker. One
    that has its own keeps it (one blocker per step, so the glyph has
    one source), and carries the upstream criterion and sentence so its
    Level 1 cell still lists the requirement it fails.
    """
    listSteps = dictWorkflow.get("listSteps", []) or []
    for iStep, dictVerdict in dictVerdicts.items():
        sCriterion = dictVerdict["sCriterion"]
        dictStep = listSteps[iStep]
        if not sCriterion or not isinstance(dictStep, dict) or \
                fbStepIsAiDeclaration(dictStep):
            continue
        listBelow = dictVerdict["listBelow"]
        dictBlocker = dictBlockerByStep.get(iStep)
        if dictBlocker is None:
            fnBuild = (
                _fdictUpstreamBelowLevelOneBlocker
                if sCriterion == S_UPSTREAM_BELOW_LEVEL_ONE_CRITERION
                else _fdictUpstreamLevelOneUnknownBlocker)
            dictBlocker = fnBuild(dictWorkflow, iStep, listBelow)
            dictBlockerByStep[iStep] = dictBlocker
        dictBlocker["sUpstreamLevelOneCriterion"] = sCriterion
        dictBlocker["listUpstreamBelowLevelOne"] = list(listBelow)
        dictBlocker["sUpstreamLevelOneHint"] = _fsUpstreamLevelOneHint(
            dictWorkflow, sCriterion, listBelow)


def fsDescribeUnansweredCategories(listUnanswered, dictMovableFiles=None):
    """Return the sentence naming a step's unanswered test categories.

    It names every way to answer one. A reason is the researcher's to
    give, or the test generator's when it finds nothing to check; the
    sentence says so because an agent cannot give one.
    ``dictMovableFiles`` is ``{category: test file}`` for a category
    one of the step's test commands outside the categories is named
    for: moving that command answers the category with the test the
    step already has.
    """
    bOne = len(listUnanswered) == 1
    sSentence = (
        "No tests and no stated reason for "
        + ", ".join(listUnanswered) + ". Each test category needs tests "
        "that pass or a reason it does not apply: generate tests for "
        + ("it" if bOne else "them") + ", or state the reason from the "
        "category's ⋯ menu (the researcher's to give).")
    for sCategory in listUnanswered:
        sFile = (dictMovableFiles or {}).get(sCategory)
        if sFile:
            sSentence += (
                " " + sFile + " runs outside the test categories: move "
                "it into " + sCategory + " from the same menu "
                "(move-test-command-into-category).")
    return sSentence


def _fdictMovableFilesOfStep(dictStep, listUnanswered):
    """Return ``{category: test file}`` the hub offers to move into each."""
    from vaibify.gui import testCommandCoverage
    dictFiles = {}
    for sCategory in listUnanswered:
        _sCommand, sFile = testCommandCoverage.ftMovableCommandOfCategory(
            dictStep, sCategory)
        if sFile:
            dictFiles[sCategory] = sFile
    return dictFiles


def _fdictTestCategoryUnansweredBlocker(
    dictWorkflow, iStepIndex, listUnanswered,
):
    """Build the ``test-category-unanswered`` blocker entry for one step.

    Every test the step declares passes, and a category it must answer
    has neither tests nor a stated reason. Nothing failed and nothing
    is stale, so no file is marked: the answer is what is missing.
    """
    return {
        "iLevel": 1,
        "iStepIndex": iStepIndex,
        "sStepLabel": _fsLabelForStep(dictWorkflow, iStepIndex),
        "sScope": "step",
        "sCriterion": "test-category-unanswered",
        "listUnansweredCategories": list(listUnanswered),
        "listOffendingFiles": [],
        "listOffendingUpstreamSteps": [],
        "sRemediationHint": fsDescribeUnansweredCategories(
            listUnanswered, _fdictMovableFilesOfStep(
                dictWorkflow["listSteps"][iStepIndex], listUnanswered)),
    }


def _fdictFreshnessUncheckedBlocker(dictWorkflow, iStepIndex, listPaths):
    """Build the ``test-freshness-unchecked`` blocker entry for one step.

    The step's tests passed, and this poll could not compare the files
    they ran against with the digests the marker recorded. That is not a
    failure and nothing is shown as stale; it is a check that did not
    happen, so the pass is reported as unchecked and the step cannot
    count toward Level 1 until a later poll can answer.
    ``listOffendingFiles`` names the paths the answer is missing for.
    """
    return {
        "iLevel": 1,
        "iStepIndex": iStepIndex,
        "sStepLabel": _fsLabelForStep(dictWorkflow, iStepIndex),
        "sScope": "step",
        "sCriterion": "test-freshness-unchecked",
        "listOffendingFiles": sorted(listPaths),
        "listOffendingUpstreamSteps": [],
        "sRemediationHint":
            "Could not check whether the files still match the last "
            "test run — not a failure. Click to run a diagnosis",
    }


def _fdictUserDispositionBlocker(
    dictWorkflow, iStepIndex, dictStep, dictScriptEntry=None,
):
    """Return the user-axis blocker for a step, or None when approved.

    Discriminates between ``attestation-stale`` (researcher attested,
    outputs changed since) and ``user-not-approved`` (never attested)
    by inspecting ``sUser`` and ``sLastUserUpdate``. Returns None when
    ``fbStepUserApproved`` is True so the L1 boolean gate is preserved.
    ``dictScriptEntry`` is the step's script-status entry, which names
    the scripts changed since the sign-off.
    """
    if fbStepUserApproved(dictStep):
        return None
    dictV = dictStep.get("dictVerification", {})
    bStale = (
        dictV.get("sUser") == "stale"
        and dictV.get("sLastUserUpdate") is not None
    )
    if bStale:
        return _fdictAttestationStaleBlocker(
            dictWorkflow, iStepIndex, dictStep, dictScriptEntry,
        )
    return _fdictUserNotApprovedBlocker(dictWorkflow, iStepIndex)


def _fbStepInputDataUndeclared(dictStep):
    """Return True when the step's input contract is unstated.

    Declared means either at least one ``saInputDataFiles`` entry or
    the explicit ``bNoInputData`` flag. Both absent is the third
    state — *undeclared* — and an undeclared step cannot be
    self-consistent: nothing distinguishes "verified there are no raw
    inputs" from "nobody looked."
    """
    return (
        not dictStep.get("saInputDataFiles")
        and not dictStep.get("bNoInputData")
    )


def _fdictInputUndeclaredBlocker(dictWorkflow, iStepIndex):
    """Build the ``input-data-undeclared`` blocker entry for one step."""
    return {
        "iLevel": 1,
        "iStepIndex": iStepIndex,
        "sStepLabel": _fsLabelForStep(dictWorkflow, iStepIndex),
        "sScope": "step",
        "sCriterion": "input-data-undeclared",
        "listOffendingFiles": [],
        "listOffendingUpstreamSteps": [],
        "sRemediationHint": (
            "Declare the step's raw input data files in its Input "
            "Data block, or check 'No input data needed' — Level 1 "
            "requires an explicit declaration"
        ),
    }


def _fdictTimingBlocker(
    dictWorkflow, iStepIndex, dictStep, dictNewModTimes, dictUpstreamByStep,
):
    """Name which timing signal fails: an upstream step, or the step's files.

    Both used to read ``upstream-modified`` with every declared output
    listed and "Re-run step to clear stale outputs", so a step with no
    upstream at all, whose own file was flagged, was told an upstream
    step had changed and was shown files that had not (2026-12-14).
    An upstream change is named first when both apply: it explains the
    step's own files.
    """
    dictVerification = dictStep.get("dictVerification") or {}
    if dictVerification.get("bUpstreamModified") is True:
        return _fdictUpstreamModifiedBlocker(
            dictWorkflow, iStepIndex, dictStep,
            dictNewModTimes, dictUpstreamByStep,
        )
    return _fdictOutputsModifiedBlocker(dictWorkflow, iStepIndex, dictStep)


S_OUTPUTS_MODIFIED_HINT = (
    "These files changed after the step's results were recorded — "
    "re-run the step, or run its tests, to record them"
)


def _fdictOutputsModifiedBlocker(dictWorkflow, iStepIndex, dictStep):
    """Build the ``outputs-modified`` blocker: exactly the step's changed files."""
    dictBlocker = {
        "iLevel": 1,
        "iStepIndex": iStepIndex,
        "sStepLabel": _fsLabelForStep(dictWorkflow, iStepIndex),
        "sScope": "step",
        "sCriterion": "outputs-modified",
        "listOffendingFiles": sorted(
            (dictStep.get("dictVerification") or {}).get(
                "listModifiedFiles") or []),
        "listOffendingUpstreamSteps": [],
        "sRemediationHint": S_OUTPUTS_MODIFIED_HINT,
    }
    _fnAttachOffendingFileMarks(dictBlocker, "stale")
    return dictBlocker


def _fdictUpstreamModifiedBlocker(
    dictWorkflow, iStepIndex, dictStep,
    dictNewModTimes, dictUpstreamByStep,
):
    """Build the ``upstream-modified`` blocker entry for one step."""
    listUpstreamIndices = sorted(_flistOffendingUpstream(
        iStepIndex, dictNewModTimes, dictUpstreamByStep,
    ))
    listOffendingFiles = _flistStepOutputFiles(
        dictStep, fdictWorkflowTemplateValues(dictWorkflow),
    )
    dictBlocker = {
        "iLevel": 1,
        "iStepIndex": iStepIndex,
        "sStepLabel": _fsLabelForStep(dictWorkflow, iStepIndex),
        "sScope": "step",
        "sCriterion": "upstream-modified",
        "listOffendingFiles": listOffendingFiles,
        "listOffendingUpstreamSteps": listUpstreamIndices,
        "sRemediationHint":
            "Re-run step to clear stale outputs",
    }
    _fnAttachUpstreamFileHints(
        dictBlocker, dictWorkflow, listUpstreamIndices,
    )
    _fnAttachOffendingFileMarks(dictBlocker, "stale")
    return dictBlocker


def _fnAttachUpstreamFileHints(
    dictBlocker, dictWorkflow, listUpstreamIndices,
):
    """Attach per-file hints naming the modified upstream steps."""
    if not listUpstreamIndices or not dictBlocker["listOffendingFiles"]:
        return
    sLabels = ", ".join(
        _fsLabelForStep(dictWorkflow, iUpstream)
        for iUpstream in listUpstreamIndices
    )
    sHint = (
        f"Upstream step {sLabels} modified after this output was "
        "produced — re-run this step"
    )
    dictBlocker["dictOffendingFileHints"] = {
        sPath: sHint for sPath in dictBlocker["listOffendingFiles"]
    }


_S_MARKER_DRIFT_HINT = (
    "Output changed since the last test run (file newer than its "
    "verification marker) — re-run tests, then verify"
)


def _fsNonGreenAxisValue(dictV, sAxisKey):
    """Return what a non-green axis reads, for the hint and the sub-state.

    A test that has commands and no recorded result, or the stale word
    ``unnecessary`` beside them, has not been run: ``untested``.
    """
    sValue = dictV.get(sAxisKey)
    if sValue is None or sValue == "unnecessary":
        return "untested"
    return sValue


def _flistNonGreenAxes(dictStep):
    """Return ``[(sCategoryName, sValue)]`` for every non-green test axis.

    The aggregate, and each category that has an answer and is not met.
    A category with no answer is not a test result and is not listed:
    it belongs to ``test-category-unanswered``.
    """
    dictV = dictStep.get("dictVerification", {}) or {}
    listResult = []
    if not fbUnitTestAggregateGreen(dictStep):
        listResult.append(("unit", _fsNonGreenAxisValue(dictV, "sUnitTest")))
    for sCategoryName, sTestsKey, sAxisKey in T_TEST_CATEGORIES:
        if fsTestCategoryAnswer(dictStep, sTestsKey) == S_ANSWER_UNANSWERED:
            continue
        if fbTestCategoryAnswerMet(dictStep, sTestsKey, sAxisKey):
            continue
        listResult.append(
            (sCategoryName, _fsNonGreenAxisValue(dictV, sAxisKey)))
    return listResult


def _fsJoinAxisNames(listNonGreenAxes, sTargetValue):
    """Join category names matching a value; drop the redundant aggregate."""
    listNames = [
        sName for sName, sValue in listNonGreenAxes
        if sValue == sTargetValue
    ]
    if len(listNames) > 1 and "unit" in listNames:
        listNames = [sName for sName in listNames if sName != "unit"]
    return ", ".join(listNames)


def _fsAxisNotGreenSubState(dictStep):
    """Return the dominant non-green axis state for a step.

    One of ``"failed"``, ``"outputs-missing"``, ``"outputs-changed"``,
    or ``"untested"``, in that priority order — the same ladder the
    remediation hint has always used, extracted so the blocker dict
    can carry the machine-readable cause alongside the prose.
    """
    listValues = [
        sValue for _, sValue in _flistNonGreenAxes(dictStep)
    ]
    for sCandidate in ("failed", "outputs-missing", "outputs-changed"):
        if sCandidate in listValues:
            return sCandidate
    return "untested"


def _fsUnrunTestFilesHint(dictStep, listNonGreenAxes, sTargetValue):
    """Return the sentences naming test files no command is known to run.

    Read from the step's transient ``dictUnrunTestFiles`` annotation,
    written with the category states by whoever last read the test
    marker (the poll, or a test-run route). A file no declared command
    runs holds its category back whatever the step's tests do, so "run
    tests" alone is a remedy that cannot clear it; the definite
    sentence is said only of a file proven undeclared
    (``testCommandCoverage``).
    """
    from vaibify.gui import testCommandCoverage
    dictUnrunFiles = (dictStep or {}).get(
        testCommandCoverage.S_UNRUN_FILES_KEY) or {}
    return " ".join(
        sSentence for sSentence in (
            testCommandCoverage.fsDescribeUnrunFiles(
                sName, dictUnrunFiles.get(sName))
            for sName, sValue in listNonGreenAxes if sValue == sTargetValue)
        if sSentence)


def _fsAxisNotGreenHint(dictStep):
    """Return the state-aware remediation hint for ``axis-not-green``.

    A lookup over :func:`_fsAxisNotGreenSubState` so the hint and the
    blocker's ``sSubState`` field can never disagree about the cause.
    A category held back by a test file no command is known to run
    names that file: running the tests cannot clear it.
    """
    sSubState = _fsAxisNotGreenSubState(dictStep)
    listNonGreenAxes = _flistNonGreenAxes(dictStep)
    if sSubState == "failed":
        sFailedNames = _fsJoinAxisNames(listNonGreenAxes, "failed")
        return ". ".join(sPart for sPart in (
            f"Re-run failing tests ({sFailedNames}), then verify",
            _fsUnrunTestFilesHint(dictStep, listNonGreenAxes, "failed"),
        ) if sPart)
    if sSubState == "outputs-missing":
        return "Declared output missing — re-run step, then verify"
    if sSubState == "outputs-changed":
        return _S_MARKER_DRIFT_HINT
    sUntestedNames = _fsJoinAxisNames(listNonGreenAxes, "untested")
    if sUntestedNames:
        return _fsUnrunTestFilesHint(
            dictStep, listNonGreenAxes, "untested") or (
            f"Tests not current ({sUntestedNames}) — "
            "run tests, then verify")
    return "Re-run failing tests, then verify"


_DICT_AXIS_SUBSTATE_FILE_MARKS = {
    "failed": "failed",
    "outputs-missing": "missing",
    "outputs-changed": "stale",
}


def _fnAttachOffendingFileMarks(dictBlocker, sMark):
    """Attach ``dictOffendingFileMarks`` mirroring ``listOffendingFiles``.

    Every key is exactly one of the blocker's offending-file paths and
    every value is one of ``"stale"`` / ``"failed"`` / ``"missing"``.
    A falsy ``sMark`` (e.g. the ``untested`` axis sub-state, whose
    files are not wrong, merely unexercised) attaches nothing so the
    dashboard never paints a false defect on an untested file.
    """
    if not sMark:
        return
    dictBlocker["dictOffendingFileMarks"] = {
        sPath: sMark for sPath in dictBlocker["listOffendingFiles"]
    }


def _fbAxisDriftIsRootCause(dictStep):
    """Return True iff marker drift, not failure, explains axis-not-green."""
    listValues = [sValue for _, sValue in _flistNonGreenAxes(dictStep)]
    if "failed" in listValues or "outputs-missing" in listValues:
        return False
    return "outputs-changed" in listValues


def _flistMarkerDriftFiles(dictStep, filesRepo, listDeclared):
    """Narrow declared outputs to those listed in ``listModifiedFiles``.

    ``listModifiedFiles`` holds repo-relative paths from the marker
    hash comparison while ``listOffendingFiles`` carries the raw
    declared paths, so each declared path is mapped to its
    repo-relative form (same resolution as
    ``fileStatusManager._flistStepOutputsRepoRelative``) before
    matching. Falls back to
    the full declared list when nothing matches, so the blocker never
    under-reports.
    """
    listModified = (dictStep.get("dictVerification", {}) or {}).get(
        "listModifiedFiles", []) or []
    if not listModified:
        return listDeclared
    setModified = set(listModified)
    dictRelativeByRaw = _fdictRepoRelativeByRawPath(
        dictStep, filesRepo, listDeclared,
    )
    listNarrowed = [
        sRaw for sRaw in listDeclared
        if sRaw in setModified or dictRelativeByRaw.get(sRaw) in setModified
    ]
    return listNarrowed or listDeclared


def _fdictRepoRelativeByRawPath(dictStep, filesRepo, listDeclared):
    """Map each raw declared output path to its repo-relative form."""
    sRepoRoot = fsRepoRootOf(filesRepo)
    if not sRepoRoot:
        return {}
    from vaibify.gui.fileStatusManager import _fsResolveStepFilePath
    from vaibify.gui.pathContract import fsAbsToRepoRelative
    sStepDir = dictStep.get("sDirectory", "") or ""
    dictResult = {}
    for sRaw in listDeclared:
        sAbs = _fsResolveStepFilePath(
            sRaw, sStepDir, {"sRepoRoot": sRepoRoot},
        )
        dictResult[sRaw] = fsAbsToRepoRelative(sAbs, sRepoRoot)
    return dictResult


def _fdictAxisNotGreenBlocker(
    dictWorkflow, iStepIndex, dictStep, filesRepo=None,
):
    """Build the ``axis-not-green`` blocker entry for one step.

    The remediation hint is state-aware (failed vs. marker drift vs.
    never run). For pure marker drift the offending files narrow to
    the drifted outputs and each carries a per-file hint in
    ``dictOffendingFileHints``. The file marks attach after the drift
    narrowing so their keys mirror the final offending-file list.
    """
    sSubState = _fsAxisNotGreenSubState(dictStep)
    dictBlocker = {
        "iLevel": 1,
        "iStepIndex": iStepIndex,
        "sStepLabel": _fsLabelForStep(dictWorkflow, iStepIndex),
        "sScope": "step",
        "sCriterion": "axis-not-green",
        "sSubState": sSubState,
        "listOffendingFiles": _flistStepOutputFiles(
            dictStep, fdictWorkflowTemplateValues(dictWorkflow),
        ),
        "listOffendingUpstreamSteps": [],
        "sRemediationHint": _fsAxisNotGreenHint(dictStep),
    }
    _fnDecorateAxisNotGreenBlocker(
        dictBlocker, dictStep, filesRepo, sSubState,
    )
    return dictBlocker


def _fnDecorateAxisNotGreenBlocker(
    dictBlocker, dictStep, filesRepo, sSubState,
):
    """Apply drift narrowing, then attach the per-file marks.

    Order matters: marks must mirror the *narrowed* offending files
    when marker drift is the root cause.
    """
    if _fbAxisDriftIsRootCause(dictStep):
        _fnAttachMarkerDriftFileHints(
            dictBlocker, dictStep, filesRepo,
        )
    _fnAttachOffendingFileMarks(
        dictBlocker, _DICT_AXIS_SUBSTATE_FILE_MARKS.get(sSubState),
    )


def _fnAttachMarkerDriftFileHints(dictBlocker, dictStep, filesRepo):
    """Narrow offending files to drifted outputs and add per-file hints."""
    listNarrowed = _flistMarkerDriftFiles(
        dictStep, filesRepo, dictBlocker["listOffendingFiles"],
    )
    dictBlocker["listOffendingFiles"] = listNarrowed
    dictBlocker["dictOffendingFileHints"] = {
        sPath: _S_MARKER_DRIFT_HINT for sPath in listNarrowed
    }


def _fdictUserNotApprovedBlocker(dictWorkflow, iStepIndex):
    """Build the ``user-not-approved`` blocker entry for one step."""
    return {
        "iLevel": 1,
        "iStepIndex": iStepIndex,
        "sStepLabel": _fsLabelForStep(dictWorkflow, iStepIndex),
        "sScope": "step",
        "sCriterion": "user-not-approved",
        "listOffendingFiles": [],
        "listOffendingUpstreamSteps": [],
        "sRemediationHint":
            "Step has never been verified — click verify when satisfied",
    }


def _fdictAttestationStaleBlocker(
    dictWorkflow, iStepIndex, dictStep, dictScriptEntry=None,
):
    """Build the ``attestation-stale`` blocker entry for one step.

    Fires when the researcher previously attested (``sLastUserUpdate``
    present) but the outputs changed since, flipping ``sUser`` to
    ``stale``. ``listOffendingFiles`` projects the step's declared
    outputs so the dashboard can mark them red with the
    *re-verify-or-re-run* remediation; each offending file also
    carries the same fact in ``dictOffendingFileHints``. A sign-off
    that predates data baselines says so instead: its outputs did not
    change, the sign-off never recorded them.
    """
    listOffendingFiles = _flistStepOutputFiles(
        dictStep, fdictWorkflowTemplateValues(dictWorkflow),
    )
    sHint, sFileHint = _ftAttestationStaleHints(dictStep, dictScriptEntry)
    dictBlocker = {
        "iLevel": 1,
        "iStepIndex": iStepIndex,
        "sStepLabel": _fsLabelForStep(dictWorkflow, iStepIndex),
        "sScope": "step",
        "sCriterion": "attestation-stale",
        "listOffendingFiles": listOffendingFiles,
        "listOffendingUpstreamSteps": [],
        "sRemediationHint": sHint,
        "dictOffendingFileHints": {
            sPath: sFileHint for sPath in listOffendingFiles
        },
    }
    _fnAttachOffendingFileMarks(dictBlocker, "stale")
    return dictBlocker


S_SIGN_OFF_PREDATES_DATA_HINT = (
    "This sign-off was given before vaibify recorded a step's data "
    "files, so it holds none of them — sign off again to record them"
)


def _ftAttestationStaleHints(dictStep, dictScriptEntry=None):
    """Return ``(sStepHint, sFileHint)`` for a step whose sign-off went stale.

    A plot-less step's sign-off holds its data files (ruled 2026-12-14).
    One given before then recorded an empty baseline, or none at all,
    and it is stale because it never covered those files, not because
    they changed: a sentence saying they changed would be false. When
    the sign-off recorded a script whose bytes have since changed, the
    step's sentence names it: the researcher asked what changed.
    """
    from vaibify.gui.scriptChangeEvidence import S_CHANGED_SINCE_SIGN_OFF_KEY
    dictVerification = dictStep.get("dictVerification") or {}
    if fbSignOffCoversDataFiles(dictStep) and not dictVerification.get(
            "dictUserVerifiedHashes"):
        return S_SIGN_OFF_PREDATES_DATA_HINT, S_SIGN_OFF_PREDATES_DATA_HINT
    sFileHint = (
        "This output changed after you verified — re-verify or re-run")
    listChanged = (dictScriptEntry or {}).get(S_CHANGED_SINCE_SIGN_OFF_KEY)
    if listChanged:
        return (
            ", ".join(listChanged) + " changed since you signed off, and "
            "the step's outputs now differ from what you signed — review "
            "them and sign off again", sFileHint)
    return ("Outputs changed since you verified — re-verify or re-run",
            sFileHint)


def fsDescribeStaleSignOff(dictStep, dictScriptEntry=None):
    """Return why a step's sign-off is stale, or "" when it is not stale.

    The sentence the ``attestation-stale`` blocker carries, for the
    surfaces that show it beside the sign-off itself: the blocker is
    hidden whenever another criterion ranks above it. The AI
    Declaration answers "" here: its staleness is about other steps'
    files and has its own verdict and sentence.
    """
    if fbStepIsAiDeclaration(dictStep) or not _fbAttestationStaleOnStep(
            dictStep):
        return ""
    return _ftAttestationStaleHints(dictStep, dictScriptEntry)[0]


def _fbStepScriptStale(
    iStepIndex, dictStep, dictScriptStatus, filesRepo,
):
    """Return True iff the step's script is newer than its outputs.

    Fires when ``_fdictBuildScriptStatus`` reports ``sStatus='modified'``
    for this step and the outputs' content does not still match
    ``MANIFEST.sha256``. The manifest short-circuit prevents a fresh
    git clone — where every mtime is "now" — from tripping the
    criterion before the workflow has been re-run. It never applies to
    a script whose BYTES differ from the ones the sign-off recorded and
    that the step has not run since: outputs that still match the
    manifest are exactly what an un-run change leaves behind. When the
    caller does not supply ``dictScriptStatus`` (legacy paths) the
    criterion is silently skipped so the historical truth-table is
    preserved.
    """
    from vaibify.gui.scriptChangeEvidence import S_AWAITING_RERUN_KEY
    if not dictScriptStatus:
        return False
    dictEntry = dictScriptStatus.get(iStepIndex)
    if not dictEntry or dictEntry.get("sStatus") != "modified":
        return False
    if dictEntry.get(S_AWAITING_RERUN_KEY):
        return True
    return not _fbStepHashesMatchManifest(
        dictStep, filesRepo,
    )


def _fbStepHashesMatchManifest(dictStep, filesRepo):
    """Return True iff the step's pinned files still match MANIFEST.sha256.

    Delegates to ``hashStaleness.fbStepHashesMatchManifest``, the same
    function the step row asks, so the suppression rule has one
    authority and the row and this gate fail on the same set.
    """
    from vaibify.gui import hashStaleness
    return hashStaleness.fbStepHashesMatchManifest(
        dictStep, fsRepoRootOf(filesRepo), filesRepo,
    )


_S_SCRIPT_NEWER_HINT = "Script edited after output — re-run step to clear blocker"


def _fsDescribeNewerFiles(listStaleRows):
    """Return the sentence for timestamp rows, saying what is newer than what.

    A row is a file newer than the step's last test run or than the
    sign-off. When a script is among them the long-standing sentence
    stands; when none is, calling the cause an edited script would be
    false, so the files are named instead.
    """
    if not listStaleRows or any(
            dictRow.get("sCategory", "").endswith("Script")
            for dictRow in listStaleRows):
        return _S_SCRIPT_NEWER_HINT
    listClauses = []
    for sValidator, sNewerThan in (
            ("test", "this step's last test run"), ("user", "your sign-off")):
        listNames = sorted({
            posixpath.basename(dictRow.get("sPath", ""))
            for dictRow in listStaleRows
            if dictRow.get("sValidator") == sValidator})
        if listNames:
            listClauses.append(
                "newer than " + sNewerThan + ": " + ", ".join(listNames))
    sSentence = "; ".join(listClauses) + " — re-run the step"
    return sSentence[0].upper() + sSentence[1:]


def _flistScriptsWithEvidence(listAwaiting, sEvidence, setAmong=None):
    """Return the awaiting scripts with one evidence, optionally filtered."""
    return [
        dictScript["sPath"] for dictScript in listAwaiting
        if dictScript.get("sEvidence") == sEvidence and (
            setAmong is None or dictScript["sPath"] in setAmong)]


def _flistClausesForScriptsNeverRun(dictScriptEntry, listAwaiting):
    """Return the clauses for scripts only a run's own record could vouch for.

    A script the sign-off recorded has changed since; one it did not
    record cannot be said to have changed, only not to be among them.
    """
    from vaibify.gui import scriptChangeEvidence
    listNeverRun = _flistScriptsWithEvidence(
        listAwaiting, scriptChangeEvidence.S_EVIDENCE_NO_RUN_RECORD)
    setRecorded = set((dictScriptEntry or {}).get(
        scriptChangeEvidence.S_CHANGED_SINCE_SIGN_OFF_KEY) or [])
    listClauses = []
    for listNames, sSaidOfOne, sSaidOfMany in (
            ([sPath for sPath in listNeverRun if sPath in setRecorded],
             " changed since you signed off", " changed since you signed off"),
            ([sPath for sPath in listNeverRun if sPath not in setRecorded],
             " is not among the scripts your sign-off recorded",
             " are not among the scripts your sign-off recorded")):
        if listNames:
            bMany = len(listNames) > 1
            listClauses.append(
                ", ".join(listNames) + (sSaidOfMany if bMany else sSaidOfOne)
                + ", and vaibify has no record of the step running "
                + ("them" if bMany else "it"))
    return listClauses


def _fsScriptStaleHint(dictScriptEntry):
    """Return the ``script-stale`` sentence, naming the script when known.

    The content rule says which script changed and on what evidence;
    the timestamp rule knows only that something is newer. THE one
    wording of this criterion: the blocker carries it, and so does the
    script status the page reads (``fdictScriptStatusWithHints``).
    """
    from vaibify.gui import scriptChangeEvidence
    listAwaiting = (dictScriptEntry or {}).get(
        scriptChangeEvidence.S_AWAITING_RERUN_KEY) or []
    if not listAwaiting:
        return _fsDescribeNewerFiles(
            (dictScriptEntry or {}).get("listStaleArtifacts"))
    listClauses = []
    listAfterOutputs = _flistScriptsWithEvidence(
        listAwaiting, scriptChangeEvidence.S_EVIDENCE_OUTPUT_OLDER)
    listDuringRun = _flistScriptsWithEvidence(
        listAwaiting, scriptChangeEvidence.S_EVIDENCE_CHANGED_DURING_RUN)
    if listAfterOutputs:
        listClauses.append(", ".join(listAfterOutputs) + " changed after "
                           "this step's outputs were made")
    if listDuringRun:
        listClauses.append(
            ", ".join(listDuringRun) + " changed while the step was "
            "running, so its outputs came from the earlier version")
    listNeverRun = _flistClausesForScriptsNeverRun(
        dictScriptEntry, listAwaiting)
    if listNeverRun:
        return "; ".join(listClauses + listNeverRun) + (
            " — run the step from vaibify, or sign off again to accept it")
    return "; ".join(listClauses) + " — re-run the step"


def fdictScriptStatusWithHints(dictWorkflow, dictScriptStatus, filesRepo):
    """Return the script status, each ``script-stale`` step with its sentence.

    ``sScriptStaleHint`` is the sentence that step's ``script-stale``
    blocker carries, from the function that words the blocker, on every
    step the criterion holds for -- whether or not another criterion
    ranks above it. The page shows it when one does and composes none
    of its own: a sentence written in the page said "you edited this
    step's script" of a stale data file.
    """
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    listSteps = (dictWorkflow or {}).get("listSteps", []) or []
    dictResult = {}
    for iStepIndex, dictEntry in (dictScriptStatus or {}).items():
        bInRange = isinstance(iStepIndex, int) and (
            0 <= iStepIndex < len(listSteps))
        dictStep = listSteps[iStepIndex] if bInRange else None
        if isinstance(dictStep, dict) and not fbStepIsAiDeclaration(
                dictStep) and _fbStepScriptStale(
                    iStepIndex, dictStep, dictScriptStatus, filesRepo):
            dictEntry = dict(
                dictEntry, sScriptStaleHint=_fsScriptStaleHint(dictEntry))
        dictResult[iStepIndex] = dictEntry
    return dictResult


def _fdictScriptStaleBlocker(
    dictWorkflow, iStepIndex, dictStep, dictScriptEntry=None,
):
    """Build the ``script-stale`` blocker entry for one step.

    Fires when the step's script mtime is newer than its outputs,
    indicating the researcher edited the producer without re-running.
    ``listOffendingFiles`` projects the step's declared outputs so the
    dashboard can mark them with the *re-run-to-clear* remediation.
    Conforms to the unified blocker schema (Section A of the
    PROOF-ladder plan): every L1 entry carries ``iLevel``, ``sScope``,
    and a non-empty ``sRemediationHint`` so the Section G tooltip
    pipeline can read it directly.
    """
    dictBlocker = {
        "iLevel": 1,
        "iStepIndex": iStepIndex,
        "sStepLabel": _fsLabelForStep(dictWorkflow, iStepIndex),
        "sScope": "step",
        "sCriterion": "script-stale",
        "listOffendingFiles": _flistStepOutputFiles(
            dictStep, fdictWorkflowTemplateValues(dictWorkflow),
        ),
        "listOffendingUpstreamSteps": [],
        "sRemediationHint": _fsScriptStaleHint(dictScriptEntry),
    }
    _fnAttachOffendingFileMarks(dictBlocker, "stale")
    return dictBlocker


def _flistStepOutputFiles(dictStep, dictTemplateValues):
    """Return repo-relative data + plot file paths declared on a step.

    Delegates to the SAME collector the manifest writer uses, because
    the two must agree about what a step's outputs are called. This
    used to return the raw declarations, which disagreed twice over:
    a non-templated file kept no step-directory prefix
    (``aiPowerFits.json`` vs ``AiPowerOverTime/aiPowerFits.json``) and
    a templated one kept its literal token
    (``{sPlotDirectory}/fig.{sFigureType}`` vs ``Plot/fig.png``).

    The L3 manifest check then searched a correctly-written manifest
    for names it does not contain, so the step reported
    ``missing-from-manifest`` permanently and told the researcher to
    refresh the manifest -- which rewrites exactly the resolved paths
    this function was not asking for. No action could clear it. The
    same raw list fed the per-step SYNC projection, where the failure
    is the opposite and worse: paths that cannot intersect the
    diverged set produce no blocker, i.e. a false pass.

    ``dictTemplateValues`` has NO default on purpose. A default would
    let a missed call site fall back to the broken behaviour silently;
    without one, the missed hop is a TypeError.
    """
    from .manifestPaths import flistStepOutputRepoPaths
    # SORTED, because these lists are user-visible (the dashboard marks
    # each offending file) and delegation would otherwise make the
    # display order an artefact of TUPLE_OUTPUT_KEYS in another module.
    # The manifest writer sorts its own final list for the same reason.
    return sorted(flistStepOutputRepoPaths(dictStep, dictTemplateValues))


def _flistOffendingUpstream(
    iConsumerIndex, dictNewModTimes, dictUpstreamByStep,
):
    """Return upstream indices whose max mtime exceeds the consumer's."""
    iConsumerMtime = _fiStepMaxMtime(iConsumerIndex, dictNewModTimes)
    listOffending = []
    for iUpstreamIndex in dictUpstreamByStep.get(iConsumerIndex, []):
        iUpstreamMtime = _fiStepMaxMtime(iUpstreamIndex, dictNewModTimes)
        if iUpstreamMtime > iConsumerMtime:
            listOffending.append(iUpstreamIndex)
    return listOffending


def _fiStepMaxMtime(iStepIndex, dictNewModTimes):
    """Return integer max mtime for a step, 0 if missing or malformed."""
    sValue = (dictNewModTimes or {}).get(str(iStepIndex))
    if sValue is None:
        return 0
    try:
        return int(sValue)
    except (TypeError, ValueError):
        return 0


def _fdictUpstreamStepsByConsumer(dictWorkflow):
    """Return ``{iConsumerIndex: [iUpstreamIndex, ...]}`` for declared edges.

    Inverts ``fdictBuildDirectDependencies``'s
    ``{iUpstream: set(iDownstream)}`` representation. Lazily imports
    workflowManager so the reproducibility leaf does not take a
    load-time dependency on the GUI subtree. Catches the broad family
    of attribute / type / lookup errors raised by the upstream parser
    when a workflow carries corrupt ``listSteps`` entries (``None``,
    string, missing key) so a malformed workflow degrades to "no
    declared edges" rather than crashing the L1 gate.
    """
    from vaibify.gui.workflowManager import fdictBuildDirectDependencies
    try:
        dictDirect = fdictBuildDirectDependencies(dictWorkflow)
    except (AttributeError, KeyError, TypeError):
        return {}
    dictResult = {}
    for iUpstream, setDownstream in (dictDirect or {}).items():
        for iDownstream in setDownstream:
            dictResult.setdefault(iDownstream, []).append(iUpstream)
    return dictResult


def _fsLabelForStep(dictWorkflow, iStepIndex):
    """Return ``sLabel`` for a step, falling back to the canonical generator.

    Falls back to a numeric ``"NN"`` label when the canonical generator
    would dereference a corrupt step entry (``None`` / non-dict); the
    label is purely diagnostic and never load-bearing for routing.
    """
    listSteps = dictWorkflow.get("listSteps", []) or []
    if 0 <= iStepIndex < len(listSteps):
        dictStored = listSteps[iStepIndex]
        if isinstance(dictStored, dict):
            sStoredLabel = dictStored.get("sLabel")
            if isinstance(sStoredLabel, str) and sStoredLabel:
                return sStoredLabel
    from vaibify.gui.pipelineUtils import fsLabelFromStepIndex
    try:
        return fsLabelFromStepIndex(dictWorkflow, iStepIndex)
    except (AttributeError, TypeError):
        return f"{iStepIndex + 1:02d}"


def fbStepIsAtLeastLevel1(
    dictStep, dictScriptStatus=None, iStepIndex=None,
):
    """Return True iff a single step meets the L1 per-step criteria.

    Thin composition of the orthogonal predicates so callers can ask
    "is this step contributing to L1" without re-implementing the rule
    (e.g. file-status badges, auto-archive transition). When
    ``dictScriptStatus`` is supplied, a ``sStatus='modified'`` entry
    for ``iStepIndex`` also blocks the step; legacy callers that omit
    these parameters preserve the historical truth-table.
    """
    if not isinstance(dictStep, dict):
        return False
    if fbStepIsAiDeclaration(dictStep):
        # L1-NOT-APPLICABLE, in full. The declaration is a publication
        # artifact, so its sign-off is a LEVEL 2 criterion
        # (``ai-declaration-unattested``) — which is exactly what
        # ``flistLevel1Blockers`` and ``_flistStepLevel1Requirements``
        # already say by emitting no blocker and no requirement for
        # this kind.
        #
        # This predicate used to carve the kind out of the input-data
        # rule only, and then demand ``fbStepUserApproved`` of it like
        # any other step — so it answered False for a step the gate
        # itself treats as not-applicable, and the disagreement was
        # invisible because nothing in the package calls it. The JS
        # mirror shipped this same bug once and the comment there
        # records the symptom: the level sat at 0 forever while every
        # step showed its check. A researcher was told an unapproved
        # declaration blocked Level 1; it does not.
        return True
    if _fbStepInputDataUndeclared(dictStep):
        # A step whose input contract is unstated is not
        # self-consistent — the same rule the L1 blocker and cell
        # enforce.
        return False
    if not fbStepUserApproved(dictStep):
        return False
    if not fbStepTimingClean(dictStep):
        return False
    if not fbStepTestsPassing(dictStep):
        return False
    if dictScriptStatus and iStepIndex is not None:
        dictEntry = dictScriptStatus.get(iStepIndex) or {}
        if dictEntry.get("sStatus") == "modified":
            return False
    return True


def fbWorkflowHasProjectRepo(filesRepo):
    """Return True iff the workflow has a non-empty project repo path.

    L1's "under git control" criterion is the existence of the repo
    discovery itself — the load-time auto-detector only populates
    ``sProjectRepoPath`` when the project.json lives inside a git
    work tree. Tracked-and-matched semantics belong to L2. Accepts a
    path string or a ``repoFiles`` adapter (whose root is consulted).
    """
    return bool(fsRepoRootOf(filesRepo))


def fbAtLeastLevel2(dictWorkflow, filesRepo):
    """Return True iff the workflow meets the L2 Publication gate.

    L2 builds on L1. Every published file's hash matches the GitHub
    mirror at a recently-verified SHA and the Zenodo archive at a known
    DOI on the configured endpoint, each record about the remote the
    project publishes to now; a reader with no login can retrieve the
    repository and every declared record; the workflow carries an
    attested AI Declaration step (the declaration only has meaning at
    publication, so its sign-off lives here, not at L1); and the AI
    models, Personal AI Configuration and environment-archive questions
    are answered. Overleaf and arXiv join only when bound or recorded.
    ``_fbComputeLevel2`` is the conjunction.
    """
    dictMemo = _fdictActiveLevelMemo()
    if dictMemo is not None and "bL2" in dictMemo:
        return dictMemo["bL2"]
    bResult = _fbComputeLevel2(dictWorkflow, filesRepo)
    if dictMemo is not None:
        dictMemo["bL2"] = bResult
    return bResult


def _fbComputeLevel2(dictWorkflow, filesRepo):
    """Uncached L2 evaluation — the body of the original gate.

    The arXiv conjunct is opt-in: recording an arXiv ID claims
    correspondence with the posted e-print, so the claim is checked.
    A workflow with no recorded arXiv submission (whether or not an
    Overleaf manuscript is bound) leaves the conjunct trivially True —
    manuscript posting happens outside vaibify on its own timeline and
    must not block publication of the code and data.

    The Overleaf conjunct is opt-in the same way: an unbound project is
    not applicable, and a BOUND one passes only when its Overleaf
    blockers are empty, so the chip and the rows beneath it fail on
    the same set (ruling F5, 2026-10-19).
    """
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    if not fbAtLeastLevel1(dictWorkflow, filesRepo):
        return False
    if flistLevel2BasenameCollisions(dictWorkflow):
        return False
    if not fbWorkflowFullySyncedWithGithub(
        dictWorkflow, filesRepo,
    ):
        return False
    if not fbGithubRepositoryIsPublic(dictWorkflow, filesRepo):
        return False
    if not fbWorkflowFullySyncedWithZenodo(
        dictWorkflow, filesRepo,
    ):
        return False
    if not fbZenodoArchiveIsPublic(dictWorkflow, filesRepo):
        return False
    if not fbWorkflowAiDeclarationAttested(dictWorkflow, filesRepo):
        return False
    if not replayGate.fbWorkflowDeclaresAiModels(dictWorkflow):
        return False
    if not replayGate.fbWorkflowDeclaresPersonalLayer(dictWorkflow):
        return False
    if not fbImageArchiveQuestionSettled(dictWorkflow, filesRepo):
        return False
    if _flistOverleafLevel2Blockers(dictWorkflow, filesRepo):
        return False
    if not fbWorkflowFullySyncedWithArxiv(
        dictWorkflow, filesRepo,
    ):
        return False
    return True


def fbImageArchiveQuestionSettled(dictWorkflow, filesRepo):
    """Return True unless a project with a pinned image has not answered.

    The question is only ASKED once the envelope names an image, which
    is also what makes this criterion host-safe without a host flag: a
    host project's environment snapshot records ``sMode`` and no
    container block, so it is never asked about archiving an image it
    does not have. A container project that has not yet captured an
    envelope is not asked either -- there is nothing yet to archive,
    and the question appears the moment the capture pins one.

    A deposit RECORD settles the question by itself, and reading it
    here is the one direction that is sound: having deposited is
    having decided, evidenced more strongly than a recorded answer.
    The forbidden direction is the other one -- the Level 3 criterion
    must never consult the answer, or declining would become a lock.
    It also removes a real gap: the deposit finishes inside a durable
    task whose request is long gone, so it holds no commit lane to
    persist an answer through, and a hub restart would otherwise put
    the Level 2 row back to unanswered over an archive that exists.

    The LINEAGE note settles it too (2026-09-28). A changed image drops
    the deposit record -- it covers the old image -- and keeps a note of
    the record it was archived under. The researcher answered
    "archived" by depositing, and a rebuild does not unanswer it; read
    without the note, every regenerated envelope put a Level 2 blocker
    in front of a project returning to Level 3, and silenced the arrow
    that would have sent it to deposit the new image. That the NEW
    image is archived remains Level 3's question, unchanged.
    """
    dictEnvironment = fdictReadEnvironmentJson(filesRepo)
    dictContainer = (dictEnvironment or {}).get("dictContainer")
    if not isinstance(dictContainer, dict):
        return True
    if not dictContainer.get("sImageDigest"):
        return True
    if imageArchive.fdictReadArchiveRecord(dictEnvironment) is not None:
        return True
    if fdictArchiveLineageOf(dictContainer):
        return True
    return imageArchive.fbWorkflowAnswersImageArchive(dictWorkflow)


def fbAtLeastLevel3(dictWorkflow, filesRepo, bHostProject):
    """Return True iff the workflow meets the L3 Reproducibility gate.

    L3 requires L2, plus a green readiness check (the cheap
    verifiers composed by ``fbL3ReadinessOK``), plus every
    workflow-scope L3 check -- the attestation, the published-artefact
    set (the envelope matches the GitHub mirror, is present in the
    Zenodo archive, the archive carries an attestation covering its
    own manifest, and a deposit of the image the envelope pins is on
    record), and the permanence of both archives.

    The workflow checks are taken FROM ``_fdictL3WorkflowChecks``
    rather than re-listed here. They were re-listed, and the list
    forgot ``fbAttestationIsPubliclyArchived`` -- so this scalar
    reported Level 3 attained over a row that was blocking, which is
    the header-outranks-its-rows defect exactly. A criterion added to
    the checks dict now enters this gate BY CONSTRUCTION, and there is
    no second list to forget.

    ``fbL3ReadinessOK`` stays, and stays FIRST: the checks dict
    carries neither project-repo, manifest-complete nor determinism --
    those are evaluated per step -- so dropping it would silently
    widen Level 3. The overlap (Dockerfile, lock, snapshot,
    reproduce-script appear in both) is harmless.

    A registry copy of the pinned image is NOT a conjunct (ruled
    2026-09-05, superseding the same day's earlier ruling): Docker Hub
    and GHCR are commercial services with no preservation commitment,
    so like Overleaf and arXiv they are conveniences vaibify
    integrates with, never rungs of the ladder. reproduce.sh still
    tries the registry first and falls back to the deposit.

    The published conjuncts sit here rather than in readiness so a
    researcher can attest a complete LOCAL envelope before publishing
    it -- but the LEVEL is not attained until the copies a third party
    would fetch agree. Because Zenodo deposits are immutable, that
    makes Level 3 a release-time property: any envelope change drops
    it until the researcher publishes a new deposit version.

    ``bHostProject`` denies the level BY CONSTRUCTION rather than
    incidentally. A host project fails the published-artefact
    conjuncts today, which reaches the same answer for the wrong
    reason: the honest statement is that Level 3 is defined by a
    pinned container image and a host project has none, so no amount
    of publishing could change it.
    """
    if bHostProject:
        return False
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    if not fbAtLeastLevel2(dictWorkflow, filesRepo):
        return False
    if not fbL3ReadinessOK(dictWorkflow, filesRepo):
        return False
    if _flistStepScopeBlockers(
        flistLevel3Blockers(dictWorkflow, filesRepo, bHostProject),
    ):
        return False
    return all(
        _fdictL3WorkflowChecks(dictWorkflow, filesRepo).values()
    )


def _flistStepScopeBlockers(listBlockers):
    """Return the per-step entries of a blocker list.

    The scalar Level 3 gate consults these, so a step row that lists
    ``binary-drifted`` or ``script-not-pinned`` can never sit beneath a
    project the chip calls Level 3. They were blockers only: the
    workflow-scope conjuncts and readiness do not cover the per-step
    binary criteria, and the scalar read Level 3 over a red row.
    """
    return [
        dictEntry for dictEntry in listBlockers or []
        if isinstance(dictEntry.get("iStepIndex"), int)
        and dictEntry["iStepIndex"] >= 0
    ]


def fbL3ReadinessOK(dictWorkflow, filesRepo):
    """Return True iff every cheap L3 readiness verifier passes.

    The composition is intentionally short: each verifier owns its
    own gap surface so the dashboard can render per-criterion fix
    links. ``fbL3AttestationCurrent`` is *not* part of readiness —
    readiness answers "is the envelope coherent enough to bother
    attempting a rebuild?", attestation answers "has that rebuild
    actually been done and verified?".
    """
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    if not fbWorkflowHasProjectRepo(filesRepo):
        return False
    return (
        fbVerifyManifestComplete(filesRepo, dictWorkflow)
        and fbVerifyManifestMatchesTheFiles(filesRepo)
        and fbVerifyDependencyLock(filesRepo)
        and fbVerifyEnvironmentSnapshot(filesRepo)
        and fbVerifyDockerfilePinned(filesRepo)
        and fbVerifyReproduceScript(filesRepo, dictWorkflow)
        and fbVerifyDeterminismDeclared(filesRepo, dictWorkflow)
        and fbWorkflowDeclaresBinaries(dictWorkflow)
    )


def fbWorkflowDeclaresBinaries(dictWorkflow):
    """Return True iff the workflow has a coherent binary-declaration state.

    Exactly one of two states is valid:

    * Waiver: ``bNoStandaloneBinaries`` is True AND
      ``listDeclaredBinaries`` is empty.
    * Declaration: ``bNoStandaloneBinaries`` is False AND
      ``listDeclaredBinaries`` is a non-empty list of entries with
      string ``sBinaryPath``, ``sPurpose``, and ``sExpectedVersion``.

    Any other shape — waiver with a non-empty declaration list, an
    unset waiver with no declaration, or malformed entries — fails
    so the L3 gate cannot close on a half-answered question.
    """
    if not isinstance(dictWorkflow, dict):
        return False
    bWaiver = bool(dictWorkflow.get("bNoStandaloneBinaries", False))
    listDeclared = dictWorkflow.get("listDeclaredBinaries") or []
    if not isinstance(listDeclared, list):
        return False
    if bWaiver:
        return len(listDeclared) == 0
    if not listDeclared:
        return False
    return all(_fbBinaryDeclarationEntryValid(e) for e in listDeclared)


def _fbBinaryDeclarationEntryValid(dictEntry):
    """Return True iff a single declared-binary entry has all three fields."""
    if not isinstance(dictEntry, dict):
        return False
    for sKey in ("sBinaryPath", "sPurpose", "sExpectedVersion"):
        sValue = dictEntry.get(sKey)
        if not isinstance(sValue, str) or not sValue.strip():
            return False
    return True


def fbVerifyManifestComplete(filesRepo, dictWorkflow):
    """Return True iff every workflow-declared path is in the manifest.

    A missing manifest is treated as failure (no envelope at all),
    a populated manifest with zero declared-but-missing entries is
    a pass. The check delegates to ``manifestWriter`` so the
    completeness rule stays in one place.
    """
    try:
        listMissing = flistDeclaredButMissingFromManifest(
            filesRepo, dictWorkflow,
        )
    except FileNotFoundError:
        return False
    except (OSError, ValueError) as error:
        fnReRaiseControlPlaneRefusal(error)
        return False
    return not listMissing


def flistManifestEntriesContradictingTheFiles(filesRepo):
    """Return pinned entries whose file is PRESENT and hashes differently.

    The manifest row asked only whether every declared path was
    LISTED. Whether the listed hashes were TRUE was asked by exactly
    one thing in the product -- the Level 3 rerun -- and only after a
    researcher had spent a full workflow re-run to get there. So a
    manifest that misdescribed its own files was green on every
    surface and reported as a reproduction FAILURE at the end of the
    ladder, naming the files as diverged. That is what the envelope
    generator's write order produced for every project it ever wrote
    (fixed 2026-09-16); this gate is what makes the next such skew
    visible where it happens instead of a rerun later.

    ONLY a positive contradiction counts. An entry whose hash the
    adapter could not produce -- a file that is gone, a path the poll
    snapshot did not sample -- is NOT reported: unchecked is never
    red, and a manifest row reddened because nobody could look would
    be the inverse of the bug this exists for. Absence is already the
    business of the gates that own those files.
    """
    from . import manifestWriter
    try:
        listMismatches = manifestWriter.flistVerifyManifest(filesRepo)
    except FileNotFoundError:
        return []
    except (OSError, ValueError, KeyError, NotImplementedError) as error:
        fnReRaiseControlPlaneRefusal(error)
        return []
    return [
        dictEntry for dictEntry in listMismatches
        if dictEntry.get("sActual")
    ]


def fbVerifyManifestMatchesTheFiles(filesRepo):
    """Return False only when the manifest is KNOWN to misdescribe a file."""
    return not flistManifestEntriesContradictingTheFiles(filesRepo)


def fbVerifyDependencyLock(filesRepo):
    """Return True iff ``requirements.lock`` exists and every entry is hashed."""
    listIssues = flistVerifyRequirementsLock(filesRepo)
    return not listIssues


def fbVerifyEnvironmentSnapshot(filesRepo):
    """Return True iff ``.vaibify/environment.json`` records a sha256 digest."""
    return fbEnvironmentDigestPinned(filesRepo)


def fbVerifyImagePublished(filesRepo):
    """Return True iff the recorded image digest is pullable on a fresh host.

    Informational only. It feeds the OPTIONAL registry row on the PROOF
    tab through the readiness payload and is consulted by no gate: a
    container registry is a commercial convenience with no preservation
    commitment, so it can never be what a Level rests on.
    """
    return fbImageDigestPullable(filesRepo)


def fbVerifyDockerfilePinned(filesRepo):
    """Return True iff the Dockerfile passes the L3 pin lint."""
    listIssues = flistLintDockerfile(filesRepo)
    return not listIssues


def fbVerifyReproduceScript(filesRepo, dictWorkflow):
    """Return True iff ``reproduce.sh`` exists, is manifested, and can run.

    Presence-on-disk alone is insufficient: an unhashed copy could
    be tampered with. The script's repo-relative path must appear
    in the parsed manifest entries so a downstream consumer's
    ``sha256sum -c`` would detect drift.

    Nor is presence-plus-manifest sufficient, which is what this gate
    used to ask. A script whose commands still carry vaibify template
    tokens is hashed, pinned, and unrunnable -- it creates a literal
    ``{sPlotDirectory}`` directory and fails on the first cross-step
    path. Reporting that green sends the researcher into an
    hours-long rebuild to discover it, so the residue is checked here
    too. Renderer-side rejection alone would not cover it: scripts
    emitted before the renderer resolved tokens are already on disk.
    """
    from vaibify.gui.workflowManager import flistResidualWorkflowTokens
    from vaibify.reproducibility.rerunAssessment import (
        S_RERUN_ASSESSMENT_REPO_PATH,
    )
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    # The script runs the assessor beside it, so a script without its
    # assessor, or with an unpinned one, cannot grade what it reruns.
    if not (filesRepo.fbIsFile(S_REPRODUCE_SCRIPT_FILENAME)
            and filesRepo.fbIsFile(S_RERUN_ASSESSMENT_REPO_PATH)):
        return False
    try:
        listEntries = flistParseManifestLines(filesRepo)
        sScript = filesRepo.fsReadText(S_REPRODUCE_SCRIPT_FILENAME)
    except (FileNotFoundError, OSError, ValueError) as error:
        fnReRaiseControlPlaneRefusal(error)
        return False
    if flistResidualWorkflowTokens(sScript):
        return False
    setPaths = {dictEntry["sPath"] for dictEntry in listEntries}
    return (S_REPRODUCE_SCRIPT_FILENAME in setPaths
            and S_RERUN_ASSESSMENT_REPO_PATH in setPaths)


def fbVerifyReproduceScriptCurrent(filesRepo, dictWorkflow):
    """Return True iff ``reproduce.sh`` is what vaibify would write now.

    A SEPARATE criterion from ``fbVerifyReproduceScript``, because the
    two name different problems with different remedies: that one asks
    whether a script exists, is pinned, and carries no unresolved
    tokens; this one asks whether the script on disk still matches the
    generator that made it. A script can satisfy every part of the
    first and still be unrunnable by a stranger.

    That is not hypothetical. A script generated before the image
    archive existed opens with a bare ``docker pull`` of the pinned
    digest and stops. For a locally built image no registry serves
    that digest, so the reproduction dies on its first line -- while
    the project's own Zenodo deposit holds the image the script needed
    and it never learns to ask. Nothing in the older checks can see
    this: the file exists, it is hashed, it carries no tokens.

    The comparison is exact because the renderer is pure and
    idempotent (``fsRenderReproduceScript``): the generator IS the
    rule, so there is no second description of "current" to drift.

    ABSENCE passes, because ``reproduce-script-missing`` owns it --
    two red criteria over one missing file would charge the header
    count twice for a single remedy. A render that RAISES passes too:
    refusing to render means the workflow cannot produce a script at
    all, which is a different failure owned by different gates, and
    naming it staleness would send the researcher at the wrong fix.

    The assessor the script runs (``.vaibify/rerunAssessment.py``) is
    held to the same rule, against its render under the CURRENT
    comparison policy: a project assessed under an older policy, or
    with a hand-edited assessor, is regenerated to move forward.

    "What vaibify would write" includes an earlier version vaibify
    still ACCEPTS, exactly as that version writes it for this workflow
    (``reproduceScriptGenerator.ftJudgeReproductionFile``): an upgrade
    that changes nothing a reproduction runs or grades must not take a
    published project's level, and one that does is recorded as
    revoking the earlier version, which then reads stale here.
    """
    from vaibify.reproducibility.rerunAssessment import S_FILE_STALE
    return all(
        tJudged[1] != S_FILE_STALE
        for tJudged in flistJudgeReproductionFiles(filesRepo, dictWorkflow))


def flistJudgeReproductionFiles(filesRepo, dictWorkflow):
    """Return ``[(sRelativePath, sStatus, sReason)]`` for the files on disk.

    Empty when ``reproduce.sh`` is absent or the workflow cannot
    render, and stopping at a file that cannot be read: none of those
    is staleness, and each is owned by another criterion. What was
    judged before an unreadable file stands.
    """
    from vaibify.reproducibility.reproduceScriptGenerator import (
        ftJudgeReproductionFile, ftRenderReproductionFiles,
    )
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    if not filesRepo.fbIsFile(S_REPRODUCE_SCRIPT_FILENAME):
        return []
    listJudged = []
    try:
        tRendered = ftRenderReproductionFiles(dictWorkflow)
        for sRelativePath, sCurrent in tRendered:
            if filesRepo.fbIsFile(sRelativePath):
                listJudged.append((sRelativePath,) + ftJudgeReproductionFile(
                    sRelativePath, filesRepo.fsReadText(sRelativePath),
                    sCurrent, dictWorkflow))
    except (OSError, ValueError) as error:
        fnReRaiseControlPlaneRefusal(error)
    return listJudged


def fsDescribeAcceptedReproductionFiles(filesRepo, dictWorkflow):
    """Return the sentence the dashboard shows for accepted earlier files.

    Empty when every file is today's (or one is stale, which the row's
    own mark already says). A file kept at an accepted earlier version
    counts as current, and the researcher is told which and why.
    """
    from vaibify.reproducibility.rerunAssessment import S_VERSION_ACCEPTED
    listAccepted = [
        f"{tJudged[0]} ({tJudged[2]})"
        for tJudged in flistJudgeReproductionFiles(filesRepo, dictWorkflow)
        if tJudged[1] == S_VERSION_ACCEPTED]
    if not listAccepted:
        return ""
    return ("Written by an earlier vaibify whose version is recorded as "
            "still sound, so counted as current: " + "; ".join(listAccepted)
            + ". Generate reproduce.sh keeps them.")


def fbVerifyDeterminismDeclared(filesRepo, dictWorkflow):
    """Return True iff no step warns about unseeded RNG and the question is answered.

    The check rejects any step carrying ``bUnseededRandomnessWarning``
    in addition to requiring an answer to the one determinism question
    in the workflow-level ``dictDeterminism`` block. ``filesRepo`` is
    accepted for symmetry with the other verifiers; the audit is
    workflow-level so the repo is only used by future per-script
    extensions.
    """
    del filesRepo  # noqa: F841 — reserved for future per-script audit
    listIssues = flistAuditWorkflow(dictWorkflow)
    return not listIssues


def _fdictCollectL3ReadinessFlags(dictWorkflow, filesRepo, bRepo):
    """Return the per-verifier booleans that gate L3 readiness."""
    return {
        "bManifestComplete": bRepo and fbVerifyManifestComplete(
            filesRepo, dictWorkflow,
        ),
        "bManifestMatchesTheFiles": bRepo and fbVerifyManifestMatchesTheFiles(
            filesRepo,
        ),
        "bDependencyLockHashed": bRepo and fbVerifyDependencyLock(
            filesRepo,
        ),
        "bEnvironmentDigestPinned": bRepo and fbVerifyEnvironmentSnapshot(
            filesRepo,
        ),
        "bDockerfilePinned": bRepo and fbVerifyDockerfilePinned(
            filesRepo,
        ),
        "bReproduceScriptPinned": bRepo and fbVerifyReproduceScript(
            filesRepo, dictWorkflow,
        ),
        "bDeterminismDeclared": bRepo and fbVerifyDeterminismDeclared(
            filesRepo, dictWorkflow,
        ),
        "bBinariesDeclaredOrWaived": bRepo and fbWorkflowDeclaresBinaries(
            dictWorkflow,
        ),
    }


def fdictL3ReadinessGaps(dictWorkflow, filesRepo):
    """Return per-verifier pass/fail for the L3 readiness card.

    The shape matches what the PROOF tab's L3 readiness card binds
    against; missing entries are explicit so the rendering code can
    iterate keys directly. The ``bL3AttestationCurrent`` entry is a
    separate read so the UI can render the "Verify L3 Reproducibility"
    button state independently of the readiness verifiers.
    """
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    bRepo = fbWorkflowHasProjectRepo(filesRepo)
    dictFlags = _fdictCollectL3ReadinessFlags(
        dictWorkflow, filesRepo, bRepo,
    )
    bAllReadiness = all(dictFlags.values())
    dictResult = {sKey: bool(bValue) for sKey, bValue in dictFlags.items()}
    dictResult["bL3AttestationCurrent"] = (
        fbL3AttestationCurrent(filesRepo, dictWorkflow) if bRepo else False
    )
    # Reported, but deliberately OUTSIDE the readiness all(): readiness
    # asks whether the LOCAL envelope is complete and pinned, which is
    # what attesting is about. Whether the PUBLISHED copies agree is a
    # publication question — the pair blocks L3 attainment (they are
    # conjuncts of `fbAtLeastLevel3`) without making a researcher push
    # or publish before they can attest locally. They ride this
    # payload so the PROOF tab can show each criterion; a blocker with
    # no row is one the researcher meets as an unexplained dash.
    dictResult["bEnvelopeInGithubMirror"] = (
        fbEnvelopeMatchesGithubMirror(filesRepo) if bRepo else False
    )
    dictResult["bEnvelopeInZenodoArchive"] = (
        fbEnvelopeMatchesZenodoArchive(filesRepo) if bRepo else False
    )
    # Reported and never counted: a registry copy is a convenience,
    # not a PROOF criterion (ruled 2026-09-05), so this flag feeds the
    # optional registry row on the PROOF tab and nothing else.
    dictResult["bImagePublished"] = (
        fbVerifyImagePublished(filesRepo) if bRepo else False
    )
    # The environment archive rides beside the published-envelope
    # pair for the same reason: it is a publication question, so it
    # blocks ATTAINMENT without blocking a researcher from attesting
    # a complete local envelope first. The issue list travels with the
    # verdict because "not archived" and "archived, but the deposit
    # covers a different platform" are different problems with
    # different remedies, and a bare false says neither.
    dictResult["bImageArchived"] = (
        fbImageArchiveDeposited(filesRepo) if bRepo else False
    )
    dictResult["listImageArchiveIssues"] = (
        flistDescribeImageArchiveIssues(filesRepo) if bRepo else []
    )
    # Whether either archive is a SANDBOX deposit. Its own criterion
    # and its own row: a blocker with no row is one the researcher
    # meets as an unexplained dash, and this one blocks for a reason
    # nothing else on the card states -- the bytes match, and the
    # place holding them promises nothing. The issue list travels
    # with the verdict so the row can name WHICH archive.
    # Whether reproduce.sh still matches its generator. Its own
    # readiness flag and its own row: "there is no script" and "the
    # script predates the archive fallback" are different problems
    # with different remedies, and a researcher meeting the second as
    # the first would write a script that already exists.
    dictResult["bReproduceScriptCurrent"] = (
        fbVerifyReproduceScriptCurrent(filesRepo, dictWorkflow)
        if bRepo else True
    )
    dictResult["bNoArchiveKnownSandbox"] = (
        fbNoArchiveIsKnownSandbox(dictWorkflow, filesRepo)
        if bRepo else True
    )
    dictResult["listPermanenceIssues"] = (
        flistDescribeSandboxArchives(dictWorkflow, filesRepo)
        if bRepo else []
    )
    # The determinism row's own detail. bDeterminismDeclared is a
    # verdict with no subject: an agent asked "what is wrong with
    # determinism here" had a false boolean and nothing else, so
    # audit-determinism could only echo the readiness card. These are
    # the issues the verdict is computed FROM.
    dictResult["listDeterminismIssues"] = flistAuditWorkflow(dictWorkflow)
    # What the steps last took, so the confirmation can say this
    # project's actual cost instead of warning about "hours" at a
    # workflow that finishes in seconds.
    from vaibify.reproducibility import rerunEstimate
    dictResult["dictRerunCost"] = rerunEstimate.fdictEstimateRerunCost(
        dictWorkflow,
    )
    dictResult["bL3ReadinessOK"] = bool(bAllReadiness)
    dictResult["sManifestDigest"] = (
        fsCurrentManifestDigest(filesRepo) if bRepo else ""
    )
    return dictResult


def flistDescribeImageArchiveIssues(filesRepo):
    """Return why the environment archive does not cover this envelope.

    An empty list means either that it does, or that nothing could be
    compared -- the caller distinguishes those through
    ``bImageArchived`` and the row state, because a comparison nobody
    could make is UNCHECKED and must never be rendered as a
    divergence.
    """
    try:
        return imageArchive.flistDescribeArchiveMismatch(
            fdictReadEnvironmentJson(filesRepo),
        )
    except LookupError:
        return []


def fbWorkflowHasAiDeclarationStep(dictWorkflow):
    """Return True iff the workflow lists at least one ai-declaration step."""
    if not isinstance(dictWorkflow, dict):
        return False
    for dictStep in dictWorkflow.get("listSteps", []) or []:
        if fbStepIsAiDeclaration(dictStep):
            return True
    return False


def fbWorkflowAiDeclarationAttested(dictWorkflow, filesRepo):
    """Return True iff an ai-declaration step exists, is signed, and is fresh.

    The declaration only has meaning at publication, so its
    researcher sign-off is a LEVEL 2 requirement (ruling 2026-07-02).
    AI-declaration steps are excluded from the L1 gate entirely and
    their L1 cell reads not-applicable.

    A sign-off counts only while it is still about the work: another
    step's scripts, outputs or input data changing afterwards makes it
    stale, and evidence that cannot be read makes it unknown — both
    fail here (ruling 2026-10-08). ``filesRepo`` is required, never
    defaulted, because a caller that could omit it would be a second
    derivation that skips the freshness half.
    """
    if not isinstance(dictWorkflow, dict):
        return False
    bFound = False
    for dictStep in dictWorkflow.get("listSteps", []) or []:
        if not fbStepIsAiDeclaration(dictStep):
            continue
        bFound = True
        if not fbStepUserApproved(dictStep):
            return False
    if not bFound:
        return False
    return fbDeclarationFreshnessPasses(
        fdictDeclarationFreshness(dictWorkflow, filesRepo))


def fdictDeclarationFreshness(dictWorkflow, filesRepo):
    """Return the freshness verdict, once per active gate evaluation.

    Every gate in one poll asks the same question of the same files,
    so the answer is memoized in the per-call memo when one is active;
    outside one, it is computed afresh. Never cached across calls.
    """
    dictMemo = _fdictActiveLevelMemo()
    if dictMemo is not None and "dictDeclarationFreshness" in dictMemo:
        return dictMemo["dictDeclarationFreshness"]
    dictVerdict = fdictEvaluateDeclarationFreshness(
        dictWorkflow, ffilesEnsureRepoFiles(filesRepo))
    if dictMemo is not None:
        dictMemo["dictDeclarationFreshness"] = dictVerdict
    return dictVerdict


def _fbCachedSyncStatusFresh(dictStatus, fMaxStaleHours):
    """Return True iff the cached verify timestamp is within the budget.

    Treats a missing or malformed timestamp as stale so the gate
    cannot be lit by a never-verified cache file. Tolerates the ISO
    ``Z`` suffix used by ``_fsBuildIsoTimestamp``.
    """
    sLastVerified = (dictStatus or {}).get("sLastVerified")
    if not sLastVerified:
        return False
    try:
        sNormalized = sLastVerified.replace("Z", "+00:00")
        dtVerified = datetime.fromisoformat(sNormalized)
    except (TypeError, ValueError):
        return False
    if dtVerified.tzinfo is None:
        dtVerified = dtVerified.replace(tzinfo=timezone.utc)
    fDeltaHours = (
        _fdatetimeEvaluationInstant() - dtVerified
    ).total_seconds() / 3600.0
    return fDeltaHours <= fMaxStaleHours


def _fbCachedSyncStatusFullMatch(dictStatus):
    """Return True iff every LEVEL 2 file matched the remote.

    Scope-aware since 2026-08-26, and the reason is the whole point of
    the split. The verify now compares the reproducibility envelope in
    the same pass, so the aggregate ``iMatching``/``iTotalFiles`` this
    used to read covers BOTH levels — reading them here would make
    Level 2 fail because ``requirements.lock`` had drifted, which is
    exactly the coupling the split exists to prevent. Level 2 asks
    only about the paths Level 2 owns.

    The counts are still consulted for the vacuity floor: a verify
    that compared nothing must not read as a full match, which is the
    property the old ``iTotal == 0`` guard supplied and which a purely
    divergence-based reading would lose.

    And the cache must have been written under the CURRENT scope. This
    function can only ask "did anything that WAS compared diverge?" --
    a Level 2 file the verify never looked at is absent from
    ``listDiverged`` in exactly the way a file that matched is absent.
    So when ``project.json`` joined Level 2, every project's GitHub row
    showed a green check with ``project.json`` sitting beside it
    orange, never compared by anything. The scope version is what
    separates "we looked and it agreed" from "we never looked", and
    absence of evidence is answered with a re-verify, not a pass.
    """
    from . import publicationScope
    if not dictStatus:
        return False
    iTotal = dictStatus.get("iTotalFiles", 0) or 0
    if iTotal == 0:
        return False
    if not publicationScope.fbCachedScopeIsCurrent(dictStatus):
        return False
    # A writer always sets iMatching = iTotal - len(listDiverged), so a
    # cache where they disagree has been hand-edited or truncated. Its
    # divergence list cannot be trusted to be the whole story, and a
    # publication claim is the wrong place to give a corrupt file the
    # benefit of the doubt.
    #
    # Stated as the RELATION, never as `iMatching == iTotal`. Those
    # counts are aggregates over both levels, so an envelope
    # divergence legitimately drives iMatching below iTotal while
    # Level 2 remains fully matched — demanding equality here would
    # fail Level 2 for a stale requirements.lock, re-coupling the two
    # rungs through the back door the split exists to close.
    if dictStatus.get("iMatching") != iTotal - len(
        dictStatus.get("listDiverged") or [],
    ):
        return False
    setLevel2 = publicationScope.fsetSelectLevel2Paths(
        dictStatus.get("listComparedPaths") or [],
    )
    if not setLevel2:
        return False
    return not (setLevel2 & _fsetDivergedPathsOf(dictStatus))


def _fsetDivergedPathsOf(dictStatus):
    """Return the repo-relative paths the last verify found diverged."""
    return {
        dictEntry.get("sPath", "")
        for dictEntry in (dictStatus.get("listDiverged") or [])
        if isinstance(dictEntry, dict)
    }


def _flistLevel2CanonicalPaths(dictWorkflow):
    """Return the declared Level 2 files a verify compares, workflow-only.

    Derived from the workflow alone (no directory listing), so it is
    answerable against the poll's read-only snapshot as well as a live
    adapter. The project-definition file is not in it: the snapshot
    cannot list directories, and a changed definition is re-checked by
    the next verify.
    """
    from . import publicationScope
    listCanonical = [
        sPath for sPath in flistCollectCanonicalRepoPaths(dictWorkflow)
        if publicationScope.fbPathIsCompared(sPath)
    ]
    return sorted(publicationScope.fsetSelectLevel2Paths(listCanonical))


def _fdictLevel2LiveHashes(dictWorkflow, filesRepo):
    """Return ``{sPath: sSha256}`` for the Level 2 files hashable NOW.

    A file the adapter cannot hash -- absent, or not sampled by the
    poll snapshot -- is omitted: the caller makes no claim about it.
    ``None`` means the hashing itself failed, which the caller reads as
    "cannot prove unchanged".
    """
    listPaths = _flistLevel2CanonicalPaths(dictWorkflow)
    if not listPaths:
        return {}
    try:
        dictHashed = ffilesEnsureRepoFiles(filesRepo).fdictHashFiles(
            listPaths,
        )
    except (OSError, ValueError) as error:
        fnReRaiseControlPlaneRefusal(error)
        return None
    return {
        sPath: (dictHashed.get(sPath) or {}).get("sSha256")
        for sPath in listPaths
        if (dictHashed.get(sPath) or {}).get("sSha256")
    }


def _fbLevel2UnchangedSinceVerify(dictWorkflow, filesRepo, dictStatus):
    """Return True iff each Level 2 file still IS the bytes the verify graded.

    The cache's divergence list says whether the copies agreed at verify
    time; it says nothing about the file on disk now. A published file
    edited after the verify, or an output declared after it, passed
    Level 2 until the next verify -- the Level 3 envelope gate was fixed
    for exactly this and Level 2 was not. Neither is proven divergent
    (nobody compared it), so the answer is the stale cache's: verify
    again.

    A cache without ``dictComparedHashes`` predates the field and
    leaves nothing to compare, so it keeps its verified row (no project
    loses one by upgrading; the Level 3 gate is the one that blocks on
    such a cache). Files the adapter cannot hash are not claimed about.
    """
    dictRecorded = (dictStatus or {}).get("dictComparedHashes")
    if not isinstance(dictRecorded, dict):
        return True
    dictLive = _fdictLevel2LiveHashes(dictWorkflow, filesRepo)
    if dictLive is None:
        return False
    return all(
        dictRecorded.get(sPath) == sLiveSha
        for sPath, sLiveSha in dictLive.items()
    )


def fbWorkflowFullySyncedWithGithub(
    dictWorkflow, filesRepo,
):
    """Return True iff every manifest file matches the GitHub mirror.

    The check is the conjunction of: a fresh cached verify
    (``sLastVerified`` within :data:`F_MAX_STALE_HOURS`), every file
    matched, and the verification captured the commit SHA that the
    project repo is currently at. The last clause prevents an old
    successful verify from lighting the gate after the researcher has
    made (but not yet pushed) new commits.
    """
    dictStatus = scheduledReverify.fdictReadCachedSyncStatus(
        filesRepo, "github",
    )
    if not _fbCachedSyncStatusFullMatch(dictStatus):
        return False
    if not _fbCachedSyncStatusFresh(dictStatus, F_MAX_STALE_HOURS):
        return False
    if not _fbLevel2UnchangedSinceVerify(
        dictWorkflow, filesRepo, dictStatus,
    ):
        return False
    return _fbGithubHeadMatchesVerifiedSha(
        dictWorkflow, dictStatus,
    ) and _fbCachedVerifyCoversRemote(dictWorkflow, dictStatus, "github")


def _fbGithubHeadMatchesVerifiedSha(dictWorkflow, dictStatus):
    """Return True iff the workflow's GitHub config records the verified SHA.

    The verified SHA is captured during ``fdictVerifyRemoteService``
    from the workflow's ``dictRemotes['github']['sCommittedSha']``;
    L2 requires the live workflow config to still carry the same value
    (i.e., the researcher has not committed-and-not-pushed since the
    last verify). When the workflow has no SHA at all, we treat the
    check as permissive — verify will have run against the branch HEAD
    and the cache being fresh is the strongest signal we have.
    """
    sVerifiedSha = dictStatus.get("sCommittedShaVerified") or ""
    dictRemotes = (dictWorkflow or {}).get("dictRemotes") or {}
    dictGithub = dictRemotes.get("github") or {}
    sLiveSha = dictGithub.get("sCommittedSha") or ""
    if not sVerifiedSha and not sLiveSha:
        return True
    return sVerifiedSha == sLiveSha


def fbWorkflowFullySyncedWithZenodo(
    dictWorkflow, filesRepo,
):
    """Return True iff every manifest file matches the Zenodo deposit.

    In addition to the freshness + full-match check, the workflow must
    list a non-empty DOI and the cached verification must have run
    against the same endpoint (``sandbox`` vs production) that the
    workflow is currently configured for. Endpoint mismatch indicates
    the researcher published to one service and verified against the
    other.
    """
    dictStatus = scheduledReverify.fdictReadCachedSyncStatus(
        filesRepo, "zenodo",
    )
    if not _fbCachedSyncStatusFullMatch(dictStatus):
        return False
    if not _fbCachedSyncStatusFresh(dictStatus, F_MAX_STALE_HOURS):
        return False
    if not _fbLevel2UnchangedSinceVerify(
        dictWorkflow, filesRepo, dictStatus,
    ):
        return False
    if not (dictStatus.get("sZenodoDoi") or ""):
        return False
    return _fbZenodoEndpointMatches(
        dictWorkflow, dictStatus,
    ) and _fbCachedVerifyCoversRemote(dictWorkflow, dictStatus, "zenodo")


def _fbZenodoEndpointMatches(dictWorkflow, dictStatus):
    """Return True iff the verified endpoint matches the workflow's config."""
    sVerifiedEndpoint = (
        dictStatus.get("sEndpointVerified") or ""
    )
    sLiveEndpoint = syncBookkeeping.fsResolveRecordedZenodoService(
        dictWorkflow,
    )
    if not sVerifiedEndpoint:
        return False
    return sVerifiedEndpoint == sLiveEndpoint


# ------------------------------------------------------------------------
# What a reader can retrieve, and whether the published copy matches.
#
# Two AUTHORITIES answer, for GitHub and Zenodo, the two questions the
# paper's Level 2 table asks of each: is the copy public, and does it
# match. Everything else -- the predicates, the gaps dict, the blockers,
# the poll and both dashboard surfaces -- reads these two and never
# re-derives them. Each answers "unknown", with the reason named, when
# the evidence cannot answer: no record, a stale one, one written before
# the reader question existed, or one about a remote other than the one
# the project publishes to now.
# ------------------------------------------------------------------------

S_ACCESS_PUBLIC = "public"
S_ACCESS_NOT_PUBLIC = "not-public"
S_EVIDENCE_UNKNOWN = "unknown"
S_COPY_MATCHED = "matched"
S_COPY_DIFFERS = "differs"
T_READER_ACCESS_SERVICES = ("github", "zenodo")
_DICT_READER_SERVICE_NAMES = {"github": "GitHub", "zenodo": "Zenodo"}


def _fdictEvidenceState(sState, sReason):
    """Return one authority's answer in its wire shape."""
    return {"sState": sState, "sReason": sReason}


def fdictDescribePublicAccess(dictWorkflow, filesRepo, sService):
    """Return ``{sState, sReason}``: can a READER retrieve this remote's copy?

    ``public`` or ``not-public`` as the last verify observed it without
    credentials, or ``unknown`` when that evidence cannot answer.
    """
    dictStatus = scheduledReverify.fdictReadCachedSyncStatus(
        filesRepo, sService,
    )
    sGap = _fsDescribeEvidenceGap(dictWorkflow, dictStatus, sService)
    if sGap:
        return _fdictEvidenceState(S_EVIDENCE_UNKNOWN, sGap)
    dictAccess = dictStatus.get("dictPublicAccess")
    if not isinstance(dictAccess, dict):
        # Absent is never public: a record written before the verify
        # asked what a reader is served answered nothing about readers.
        return _fdictEvidenceState(S_EVIDENCE_UNKNOWN, (
            f"The last {_DICT_READER_SERVICE_NAMES[sService]} check was "
            "made before vaibify asked what a reader is served — verify "
            "again."
        ))
    sState = dictAccess.get("sState")
    if sState in (S_ACCESS_PUBLIC, S_ACCESS_NOT_PUBLIC):
        return _fdictEvidenceState(sState, str(dictAccess.get("sReason") or ""))
    return _fdictEvidenceState(S_EVIDENCE_UNKNOWN, (
        f"The last {_DICT_READER_SERVICE_NAMES[sService]} check recorded "
        "no verdict about readers — verify again."
    ))


def fdictDescribePublishedCopy(dictWorkflow, filesRepo, sService):
    """Return ``{sState, sReason}``: does this remote's copy match the files?

    ``matched``, ``differs`` (a proven divergence, or Zenodo's "nothing
    deposited"), or ``unknown`` -- which includes a WITHHELD comparison,
    where no file was compared because a reader cannot open the archive.
    :func:`fbWorkflowFullySyncedWithGithub` and
    :func:`fbWorkflowFullySyncedWithZenodo` are True exactly when this
    answers ``matched``.
    """
    sName = _DICT_READER_SERVICE_NAMES[sService]
    dictStatus = scheduledReverify.fdictReadCachedSyncStatus(
        filesRepo, sService,
    )
    sGap = _fsDescribeEvidenceGap(dictWorkflow, dictStatus, sService)
    if sGap:
        return _fdictEvidenceState(S_EVIDENCE_UNKNOWN, sGap)
    if dictStatus.get("bComparisonWithheld"):
        return _fdictEvidenceState(S_EVIDENCE_UNKNOWN, "Not compared: " + str(
            (dictStatus.get("dictPublicAccess") or {}).get("sReason") or ""))
    if not _fbLevel2UnchangedSinceVerify(dictWorkflow, filesRepo, dictStatus):
        return _fdictEvidenceState(S_EVIDENCE_UNKNOWN, (
            "Published files changed (or were declared) after the last "
            f"{sName} check — verify again to compare them."
        ))
    return _fdictJudgeComparedCopy(dictWorkflow, filesRepo, dictStatus, sService)


def _fdictJudgeComparedCopy(dictWorkflow, filesRepo, dictStatus, sService):
    """Judge a current, covering record whose comparison actually ran."""
    from . import publicationScope
    sName = _DICT_READER_SERVICE_NAMES[sService]
    listDiffering = sorted(publicationScope.fsetSelectLevel2Paths(
        dictStatus.get("listComparedPaths") or [],
    ) & _fsetDivergedPathsOf(dictStatus))
    if listDiffering:
        return _fdictEvidenceState(S_COPY_DIFFERS, (
            f"{len(listDiffering)} published file(s) differ from {sName}: "
            + ", ".join(listDiffering[:5])
            + (" …" if len(listDiffering) > 5 else "")
        ))
    if sService == "zenodo" and not dictStatus.get("sZenodoDoi"):
        return _fdictEvidenceState(S_COPY_DIFFERS, (
            "No Zenodo DOI is recorded for this project — archive to a "
            "deposit, then verify again."
        ))
    fbSynced = (fbWorkflowFullySyncedWithGithub if sService == "github"
                else fbWorkflowFullySyncedWithZenodo)
    if fbSynced(dictWorkflow, filesRepo):
        return _fdictEvidenceState(
            S_COPY_MATCHED, f"Every published file matches {sName}.")
    return _fdictEvidenceState(S_EVIDENCE_UNKNOWN, (
        f"The last {sName} check no longer answers for this project (a "
        "commit recorded since, or a record that contradicts itself) — "
        "verify again."
    ))


def _fsDescribeEvidenceGap(dictWorkflow, dictStatus, sService):
    """Return why a record cannot answer either question now, or ``""``."""
    sName = _DICT_READER_SERVICE_NAMES[sService]
    if not (dictStatus or {}).get("sLastVerified"):
        return f"{sName} has not been checked yet — verify to check it."
    if _fbSyncCacheStale(dictStatus):
        return (
            f"The last {sName} check is out of date — verify again to "
            "refresh it."
        )
    return _fsDescribeUncoveredRemote(dictWorkflow, dictStatus, sService)


def _fbCachedVerifyCoversRemote(dictWorkflow, dictStatus, sService):
    """Return True iff the record is evidence about this project's remote NOW."""
    return not _fsDescribeUncoveredRemote(dictWorkflow, dictStatus, sService)


def _fsDescribeUncoveredRemote(dictWorkflow, dictStatus, sService):
    """Return why a record is not evidence about the current remote, or ``""``.

    A record with no ``dictRemoteIdentity`` was written before the
    verify recorded which remote it compared, so it covers nothing it
    can name -- every record written before the reader question existed
    is one.
    """
    dictRecorded = (dictStatus or {}).get("dictRemoteIdentity")
    if not isinstance(dictRecorded, dict):
        return (
            f"The last {_DICT_READER_SERVICE_NAMES[sService]} check did "
            "not record which remote it compared — verify again."
        )
    if sService == "github":
        return _fsDescribeUncoveredGithubRemote(dictWorkflow, dictRecorded)
    return _fsDescribeUncoveredZenodoArchive(dictWorkflow, dictRecorded)


def _fbGithubRemotesAgree(dictReference, dictCandidate):
    """Apply the verify's binding rule to two GitHub remotes.

    Owner and repository compare case-insensitively wherever the
    reference names them; the branch compares exactly when both do --
    ``scheduledReverify._fnRequireGithubConfigBoundToThePush``'s rule.
    """
    for sField in ("sOwner", "sRepo"):
        sReference = (dictReference.get(sField) or "").lower()
        if sReference and sReference != (
                dictCandidate.get(sField) or "").lower():
            return False
    sReferenceBranch = dictReference.get("sBranch") or ""
    sCandidateBranch = dictCandidate.get("sBranch") or ""
    return not (sReferenceBranch and sCandidateBranch
                and sReferenceBranch != sCandidateBranch)


def _fsDescribeUncoveredGithubRemote(dictWorkflow, dictRecorded):
    """Name the GitHub remote the record is NOT about, or answer ``""``.

    Judged against the host-held push binding, which records where the
    copy actually landed; a declared ``dictRemotes.github`` must also
    agree with it. A workflow carrying no binding (a library caller, a
    unit fixture) is compared with its declaration, as the verify does.
    ``.git/config`` is never read: the poll cannot, and the next verify
    refuses an ``origin`` that disagrees with the binding.
    """
    dictWorkflow = dictWorkflow or {}
    dictDeclared = (dictWorkflow.get("dictRemotes") or {}).get("github") or {}
    sBindingKey = scheduledReverify.S_HOST_GITHUB_BINDING_KEY
    dictBound = {}
    if sBindingKey in dictWorkflow:
        dictBound = (dictWorkflow[sBindingKey] or {}).get(
            dictWorkflow.get("sProjectRepoPath") or "") or {}
        if not dictBound.get("sOwner"):
            return scheduledReverify.S_GITHUB_NOT_BOUND
        if not _fbGithubRemotesAgree(dictDeclared, dictBound):
            return scheduledReverify._fsDescribeBindingMismatch(dictBound)
    dictExpected = dict(
        dictBound or dictDeclared,
        sBranch=_fsEffectiveGithubBranch(dictDeclared, dictBound),
    )
    if not _fbGithubRemotesAgree(dictExpected, dictRecorded):
        return _fsDescribeOtherGithubRemote(dictRecorded)
    return ""


def _fsEffectiveGithubBranch(dictDeclared, dictBound):
    """Return the branch the next verify reads, its default included.

    The binding's branch when it names one, else the declared one, else
    the verify's default -- the order ``_fnRequireGithubConfigBoundToThePush``
    and ``_fdictFetchGithubHashes`` resolve it in. An omitted branch is
    never a wildcard: removing a declared branch moves the next verify to
    the default, and a record about the old branch answers nothing.
    """
    return (dictBound.get("sBranch") or dictDeclared.get("sBranch")
            or scheduledReverify.S_DEFAULT_GITHUB_BRANCH)


def _fsDescribeOtherGithubRemote(dictRecorded):
    """Say the last GitHub check was about a remote this project no longer uses."""
    return (
        "Not compared: the last GitHub check compared "
        f"{dictRecorded.get('sOwner')}/{dictRecorded.get('sRepo')}, branch "
        f"{dictRecorded.get('sBranch')}, which is not the remote this "
        "project publishes to now — verify again to check the current one."
    )


def _fsDescribeUncoveredZenodoArchive(dictWorkflow, dictRecorded):
    """Name the archive the record is NOT about, or answer ``""``.

    The endpoint and the declared record set must both be the ones the
    project declares now: declaring a second record, or moving to the
    other instance, leaves the old record answering for a different
    archive.
    """
    dictZenodo = ((dictWorkflow or {}).get("dictRemotes") or {}).get(
        "zenodo") or {}
    sEndpoint = syncBookkeeping.fsResolveRecordedZenodoService(dictWorkflow)
    listRecordIds = scheduledReverify.flistSortedZenodoRecordIds(dictZenodo)
    if (dictRecorded.get("sEndpoint") == sEndpoint
            and dictRecorded.get("listRecordIds") == listRecordIds):
        return ""
    return (
        "Not compared: the last Zenodo check covered record(s) "
        f"{', '.join(dictRecorded.get('listRecordIds') or []) or 'none'} on "
        f"{dictRecorded.get('sEndpoint') or 'an unrecorded instance'}, not "
        f"the record(s) this project declares now "
        f"({', '.join(listRecordIds) or 'none'} on {sEndpoint}) — verify "
        "again to check them."
    )


def fbGithubRepositoryIsPublic(dictWorkflow, filesRepo):
    """Return True iff a reader is known to be served the GitHub repository."""
    return fdictDescribePublicAccess(
        dictWorkflow, filesRepo, "github")["sState"] == S_ACCESS_PUBLIC


def fbZenodoArchiveIsPublic(dictWorkflow, filesRepo):
    """Return True iff a reader is known to be served every declared record."""
    return fdictDescribePublicAccess(
        dictWorkflow, filesRepo, "zenodo")["sState"] == S_ACCESS_PUBLIC


def fbWorkflowHasOverleafBinding(dictWorkflow):
    """Return True iff the workflow has a non-empty Overleaf binding.

    The per-step ``figure-not-frozen`` criterion is suppressed when
    this returns False: a data-only workflow is L2-publishable without
    a manuscript. The L2 arXiv criteria key on
    :func:`fbWorkflowHasArxivConnection` instead — binding a
    manuscript for figure tracking must not force an arXiv submission.
    """
    dictRemotes = (dictWorkflow or {}).get("dictRemotes") or {}
    dictOverleaf = dictRemotes.get("overleaf") or {}
    return bool(dictOverleaf.get("sProjectId") or "")


def fbWorkflowHasArxivConnection(dictWorkflow):
    """Return True iff the workflow records an arXiv submission ID.

    This is the opt-in trigger for every L2 arXiv criterion: recording
    an ID claims correspondence with the posted e-print, so the claim
    is checked; a workflow without one is "not tracked" — neutral,
    never a gap. arXiv verification is only possible after a posting
    exists, so an unconfigured connection must not block L2.
    """
    return bool(_fdictArxivConfig(dictWorkflow).get("sArxivId") or "")


def fbWorkflowFullySyncedWithArxiv(dictWorkflow, filesRepo):
    """Return True iff the workflow's arXiv submission matches the manuscript.

    True trivially when no arXiv submission is recorded — the arXiv
    criterion is an opt-in claim, not a publication prerequisite. With
    a recorded ``sArxivId``, requires every Overleaf-pushed figure's
    arXiv-tarball hash to equal the hash of its current local content
    (the same live authority the L2 verifies use — the L3 manifest
    plays no role at this level) and an ``sArxivVersion`` equal to
    the latest arXiv advertises. ``ArxivError`` from the client is
    treated as "not synced".
    """
    if not fbWorkflowHasArxivConnection(dictWorkflow):
        return True
    dictArxiv = _fdictArxivConfig(dictWorkflow)
    if not _fbArxivTarballMatchesPushManifest(
        dictWorkflow, filesRepo,
    ):
        return False
    return _fbArxivVersionCurrent(dictArxiv)


def _fdictArxivConfig(dictWorkflow):
    """Return the workflow's ``dictRemotes.arxiv`` config, or an empty dict."""
    dictRemotes = (dictWorkflow or {}).get("dictRemotes") or {}
    dictArxiv = dictRemotes.get("arxiv") or {}
    return dictArxiv if isinstance(dictArxiv, dict) else {}


def _fbArxivTarballMatchesPushManifest(dictWorkflow, filesRepo):
    """Return True iff the e-print matches every pushed figure's content."""
    from .overleafSync import flistOverleafPushedFiguresAt
    sCommit = _fsOverleafRecordedCommit(dictWorkflow)
    listPushed = flistOverleafPushedFiguresAt(
        filesRepo, sCommit,
    )
    if not listPushed:
        return False
    return _fbArxivHashesCoverPushList(
        dictWorkflow, filesRepo, listPushed,
    )


def _fbArxivHashesCoverPushList(
    dictWorkflow, filesRepo, listPushed,
):
    """Return True iff the e-print matches every pushed figure's live hash.

    The expected side is each pushed figure's CURRENT local content —
    the same authority the L2 verifies use — so the gate demands
    content equality with the figures as they exist now, never
    name-level presence and never the L3 manifest's possibly-lagging
    pins. Conservative on every error path: an unhashable or missing
    local figure, or any client failure, returns False.
    """
    from . import arxivClient
    dictExpected = _fdictLiveHashesOrNone(filesRepo, listPushed)
    if dictExpected is None:
        return False
    dictArxiv = _fdictArxivConfig(dictWorkflow)
    sArxivId = dictArxiv.get("sArxivId") or ""
    dictPathMap = dictArxiv.get("dictPathMap") or None
    sCacheDir = scheduledReverify.fsArxivCacheDir(filesRepo)
    try:
        dictHashes = _fgenericAskArxivOnce(
            ("remote-hashes", sArxivId, tuple(listPushed),
             json.dumps(dictPathMap, sort_keys=True), sCacheDir),
            lambda: arxivClient.fdictFetchRemoteHashes(
                sArxivId, listPushed,
                dictPathMap=dictPathMap, sCacheDir=sCacheDir,
            ),
        )
    except arxivClient.ArxivError:
        return False
    return all(
        dictExpected.get(sPath)
        and dictHashes.get(sPath) == dictExpected.get(sPath)
        for sPath in listPushed
    )


def _fdictLiveHashesOrNone(filesRepo, listRelPaths):
    """Hash the current local content of the paths, or None on error.

    Ensures the adapter BEFORE the guarded call: callers hand in raw
    path strings on some routes, and letting the resulting
    ``AttributeError`` disappear into the conservative None would
    silently fail every gate evaluation on those routes.
    """
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    try:
        dictEntries = filesRepo.fdictHashFiles(listRelPaths)
    except (OSError, ValueError) as error:
        fnReRaiseControlPlaneRefusal(error)
        return None
    return {
        sPath: dictEntry.get("sSha256")
        for sPath, dictEntry in dictEntries.items()
        if isinstance(dictEntry, dict) and dictEntry.get("sSha256")
    }


def _fbArxivVersionCurrent(dictArxiv):
    """Return True iff the recorded ``sArxivVersion`` is the latest published."""
    from . import arxivClient
    sRecorded = dictArxiv.get("sArxivVersion") or ""
    if not sRecorded:
        return False
    sArxivId = dictArxiv.get("sArxivId") or ""
    try:
        sLatest = _fgenericAskArxivOnce(
            ("latest-version", sArxivId),
            lambda: arxivClient.fsResolveLatestVersion(sArxivId),
        )
    except arxivClient.ArxivError:
        return False
    return sRecorded == sLatest


def _fsOverleafRecordedCommit(dictWorkflow):
    """Return the git commit hash recorded for the last Overleaf push."""
    dictRemotes = (dictWorkflow or {}).get("dictRemotes") or {}
    dictOverleaf = dictRemotes.get("overleaf") or {}
    return dictOverleaf.get("sLastPushCommit") or ""


def _fdictRecomputeSupervisionEvidence(dictWorkflow, filesRepo):
    """Return the supervision evidence recomputed from the repo files.

    Read from the append-only attribution log rather than the
    workflow's persisted flag count, so the PROOF row cannot be turned
    green by editing ``project.json``. An unreadable repo yields
    ``None``, which the gate treats as fail-closed.
    """
    from vaibify.gui.attributionLog import (
        fdictSummarizeSupervisionEvidence,
    )
    try:
        return fdictSummarizeSupervisionEvidence(
            ffilesEnsureRepoFiles(filesRepo), dictWorkflow,
        )
    except (OSError, ValueError) as error:
        fnReRaiseControlPlaneRefusal(error)
        return None


def fdictLevel2Gaps(dictWorkflow, filesRepo):
    """Return per-criterion pass/fail for the L2 readiness card.

    Returned shape::

        {
            "bAtLeastLevel1": bool,
            "bGithubFullySynced": bool,
            "bZenodoFullySynced": bool,
            "bGithubRepositoryPublic": bool,
            "bZenodoArchivePublic": bool,
            "dictPublicAccessStates": {sService: {sState, sReason}},
            "dictPublishedCopyStates": {sService: {sState, sReason}},
            "bArxivFullySynced": bool,
            "bAiDeclarationAttested": bool,
            "bAiModelsDeclared": bool,
            "bPersonalLayerDeclared": bool,
            "bImageArchiveAnswered": bool,
            "bPromptRecordCurrent": bool,
            "bSupervisionClean": bool,
            "bProjectContextFileExists": bool,
            "bNoBasenameCollisions": bool,
            "bOverleafFullySynced": bool,
            "bAtLeastLevel2": bool,
        }

    The frontend PROOF tab consumes this dict directly; each False
    entry maps to a red row with a "fix here" link, except the four
    GitHub and Zenodo rows, which render the state their authority gave
    (``dictPublicAccessStates`` from :func:`fdictDescribePublicAccess`,
    ``dictPublishedCopyStates`` from :func:`fdictDescribePublishedCopy`,
    each keyed by ``github`` and ``zenodo``): an ``unknown`` record is
    evidence that cannot answer, never a failure, and its reason is
    shown. ``bGithubRepositoryPublic`` and ``bZenodoArchivePublic`` are
    True only for ``public``. ``bArxivFullySynced``
    is True trivially when the workflow records no arXiv submission so
    an untracked manuscript does not surface a fake gap.
    ``bAiDeclarationAttested`` requires the step to exist AND carry
    the researcher's sign-off — the declaration is a publication
    artifact, so both halves are L2 requirements. Since the
    2026-08-27 double-count ruling no PROJECT-LEVEL row renders it —
    the AI Declaration is a step and displays only on its own step
    row (or the step-list ghost row when absent) — but it stays in
    this wire dict and in the ``bAtLeastLevel2`` conjunction: the
    boolean is the aggregate over every requirement wherever it is
    homed, exactly as L1 aggregates per-step verification.
    ``bAiModelsDeclared`` gates L2 the same way (undeclared is its
    only failing state), as does ``bPersonalLayerDeclared`` (the
    personal-layer question answered with any of its three statuses —
    disclosure is never required); both also count in the
    workflow-scope L2 header cell via the ``ai-models-undeclared`` /
    ``personal-layer-unanswered`` blockers.
    ``bProjectContextFileExists`` and
    ``bPromptRecordCurrent`` are informational only — they feed the
    optional PROOF rows and never join the conjunction (the Prompt
    Record follows the arXiv rule: unconfigured is trivially True).
    ``bAtLeastLevel2`` is the gate's own verdict, never a conjunction
    rebuilt here: the rebuilt one omitted the basename-collision and
    Overleaf conjuncts and could read True below Level 2. Those two
    conjuncts carry keys of their own, so every False verdict has a
    False key beside it naming why.
    """
    with fcontextLevelComputation():
        return _fdictCollectLevel2Gaps(dictWorkflow, filesRepo)


def _fdictCollectLevel2Gaps(dictWorkflow, filesRepo):
    """Build the gaps dict inside one level-computation memo."""
    bL1 = fbAtLeastLevel1(dictWorkflow, filesRepo)
    bGithub = fbWorkflowFullySyncedWithGithub(
        dictWorkflow, filesRepo,
    )
    bZenodo = fbWorkflowFullySyncedWithZenodo(
        dictWorkflow, filesRepo,
    )
    bArxiv = fbWorkflowFullySyncedWithArxiv(
        dictWorkflow, filesRepo,
    )
    bDecl = fbWorkflowAiDeclarationAttested(dictWorkflow, filesRepo)
    bModels = replayGate.fbWorkflowDeclaresAiModels(dictWorkflow)
    bPersonal = replayGate.fbWorkflowDeclaresPersonalLayer(dictWorkflow)
    bArchiveAnswered = fbImageArchiveQuestionSettled(
        dictWorkflow, filesRepo,
    )
    dictPublicAccessStates = {
        sService: fdictDescribePublicAccess(dictWorkflow, filesRepo, sService)
        for sService in T_READER_ACCESS_SERVICES
    }
    return {
        "bAtLeastLevel1": bL1,
        "bGithubFullySynced": bGithub,
        "bZenodoFullySynced": bZenodo,
        "bGithubRepositoryPublic": fbGithubRepositoryIsPublic(
            dictWorkflow, filesRepo),
        "bZenodoArchivePublic": fbZenodoArchiveIsPublic(
            dictWorkflow, filesRepo),
        "dictPublicAccessStates": dictPublicAccessStates,
        "dictPublishedCopyStates": {
            sService: fdictDescribePublishedCopy(
                dictWorkflow, filesRepo, sService)
            for sService in T_READER_ACCESS_SERVICES
        },
        "bArxivFullySynced": bArxiv,
        "bAiDeclarationAttested": bDecl,
        "bAiModelsDeclared": bModels,
        "bPersonalLayerDeclared": bPersonal,
        "bImageArchiveAnswered": bArchiveAnswered,
        "bPromptRecordCurrent": replayGate.fbPromptRecordCurrent(
            dictWorkflow,
        ),
        "bSupervisionClean": replayGate.fbSupervisionClean(
            dictWorkflow,
            _fdictRecomputeSupervisionEvidence(dictWorkflow, filesRepo),
        ),
        "bProjectContextFileExists": ffilesEnsureRepoFiles(
            filesRepo,
        ).fbIsFile(".vaibify/AGENTS.md"),
        "bNoBasenameCollisions": not flistLevel2BasenameCollisions(
            dictWorkflow),
        "bOverleafFullySynced": not _flistOverleafLevel2Blockers(
            dictWorkflow, filesRepo),
        "bAtLeastLevel2": fbAtLeastLevel2(dictWorkflow, filesRepo),
    }


# ------------------------------------------------------------------------
# L2 per-step blocker surface (Stage 3 of the PROOF-ladder plan).
#
# ``flistLevel2Blockers`` mirrors ``flistLevel1Blockers`` but for the
# Publication gate. It does NOT change the boolean ``_fbComputeLevel2``;
# its purpose is *visibility* — the dashboard's banner glyphs and per-step
# rows want per-step granularity for "your A09 output diverged from the
# Zenodo deposit" without re-running the boolean gate.
#
# Per-step criteria emitted here:
#   - ``not-in-github-mirror`` — any output file of the step appears in
#     the cached GitHub-sync ``listDiverged``.
#   - ``not-in-zenodo-deposit`` — same, against the Zenodo cache.
#
# Workflow-scope criteria (``iStepIndex=-1``, ``sScope="workflow"``):
#   - ``github-verify-stale`` / ``zenodo-verify-stale`` — cached
#     ``sLastVerified`` older than ``F_MAX_STALE_HOURS``. When firing,
#     suppresses the per-step ``not-in-*`` row for that endpoint
#     (single root cause; the per-step rows would be misleading because
#     the cache itself is untrustworthy).
#   - ``missing-ai-declaration-step`` — workflow has no
#     ``sType: ai-declaration`` step. Reuses
#     ``fbWorkflowHasAiDeclarationStep``.
# ------------------------------------------------------------------------


_S_WORKFLOW_SCOPE_LABEL = "(workflow)"


def flistLevel2Blockers(dictWorkflow, filesRepo):
    """Return per-step + workflow-scope L2 blockers, unified schema.

    The list is sorted by ``iStepIndex`` (workflow-scope entries with
    ``iStepIndex=-1`` sort to the front). Returns ``[]`` when the
    workflow has no project repo. Stage 4 adds the Overleaf
    ``figure-not-frozen`` per-step criterion (suppressed when the
    workflow has no Overleaf binding — data-only workflows pass) and
    the workflow-scope arXiv criteria (``arxiv-mismatch`` /
    ``arxiv-version-stale``, suppressed when no arXiv submission is
    recorded — the arXiv claim is opt-in).
    """
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    if _fbEvaluationIsPinned():
        return _flistComputeLevel2Blockers(dictWorkflow, filesRepo)
    tCacheKey = (
        "L2",
        _fsWorkflowBlockerFingerprint(dictWorkflow),
        _fsRepoFingerprint(filesRepo),
        _fsSyncStatusFingerprint(filesRepo),
        # And the clock: the same record turns stale with time alone.
        _fsSyncFreshnessFingerprint(filesRepo),
        # The environment-archive criterion reads environment.json, so
        # a deposit (or an envelope regeneration that drops the
        # record) must be able to clear or raise this blocker. Without
        # this component the cached list keeps quoting the old answer
        # -- the masked-transition class the L3 key already guards.
        _fsEnvelopeStateFingerprint(filesRepo),
        # And the published files themselves: an edit after the verify
        # must be able to raise the changed-since-verify blocker.
        _fsLevel2ContentFingerprint(dictWorkflow, filesRepo),
        # The AI Declaration's freshness reads files the workflow
        # fingerprint cannot see (input data among them), so its own
        # verdict joins the key; otherwise a cached list would keep
        # saying "signed" over a change.
        json.dumps(
            fdictDeclarationFreshness(dictWorkflow, filesRepo),
            sort_keys=True),
    )
    listCached = _flistBlockerCacheLookup(tCacheKey)
    if listCached is not None:
        return listCached
    listResult = _flistComputeLevel2Blockers(dictWorkflow, filesRepo)
    _fnBlockerCacheStore(tCacheKey, listResult)
    return listResult


def _flistComputeLevel2Blockers(dictWorkflow, filesRepo):
    """Uncached L2-blocker evaluation — the body of the original gate."""
    if not fbWorkflowHasProjectRepo(filesRepo):
        return []
    listBlockers = []
    listBlockers.extend(_flistGithubLevel2Blockers(
        dictWorkflow, filesRepo,
    ))
    listBlockers.extend(_flistPublicAccessLevel2Blockers(
        dictWorkflow, filesRepo, "github",
    ))
    listBlockers.extend(_flistZenodoLevel2Blockers(
        dictWorkflow, filesRepo,
    ))
    listBlockers.extend(_flistPublicAccessLevel2Blockers(
        dictWorkflow, filesRepo, "zenodo",
    ))
    listBlockers.extend(_flistBasenameCollisionLevel2Blockers(dictWorkflow))
    listBlockers.extend(_flistAiDeclarationLevel2Blockers(
        dictWorkflow, filesRepo,
    ))
    listBlockers.extend(_flistAiProvenanceLevel2Blockers(
        dictWorkflow,
    ))
    listBlockers.extend(_flistImageArchiveLevel2Blockers(
        dictWorkflow, filesRepo,
    ))
    listBlockers.extend(_flistOverleafLevel2Blockers(
        dictWorkflow, filesRepo,
    ))
    listBlockers.extend(_flistArxivLevel2Blockers(
        dictWorkflow, filesRepo,
    ))
    return sorted(
        listBlockers, key=lambda dictEntry: dictEntry["iStepIndex"],
    )


def _flistGithubLevel2Blockers(dictWorkflow, filesRepo):
    """Return github-related L2 blockers (workflow stale suppresses per-step)."""
    dictStatus = scheduledReverify.fdictReadCachedSyncStatus(
        filesRepo, "github",
    )
    if _fbSyncCacheStale(dictStatus):
        return [_fdictGithubVerifyStaleBlocker()]
    sUncovered = _fsDescribeUncoveredRemote(dictWorkflow, dictStatus, "github")
    if sUncovered:
        return [_fdictStaleBlockerSaying(
            _fdictGithubVerifyStaleBlocker(), sUncovered)]
    if not _fbLevel2UnchangedSinceVerify(
        dictWorkflow, filesRepo, dictStatus,
    ):
        return [_fdictChangedSinceVerifyBlocker(
            _fdictGithubVerifyStaleBlocker(), "GitHub")]
    listBlockers = _flistPerStepSyncBlockers(
        dictWorkflow, dictStatus,
        sCriterion="not-in-github-mirror",
        sRemediationHint=(
            "Published files differ from the GitHub mirror — push to "
            "clear blocker"
        ),
    )
    if listBlockers or fbWorkflowFullySyncedWithGithub(
        dictWorkflow, filesRepo,
    ):
        return listBlockers
    # The gate refuses for a reason no divergence names -- a commit
    # pushed since the verify, or a cache whose counts contradict its
    # own divergence list. Whatever the gate can refuse for, the
    # blockers must be able to name, or the header cell outranks it.
    return [_fdictGithubVerifyStaleBlocker()]


def _flistZenodoLevel2Blockers(dictWorkflow, filesRepo):
    """Return zenodo-related L2 blockers (workflow stale suppresses per-step)."""
    dictStatus = scheduledReverify.fdictReadCachedSyncStatus(
        filesRepo, "zenodo",
    )
    if _fbSyncCacheStale(dictStatus):
        return [_fdictZenodoVerifyStaleBlocker()]
    sUncovered = _fsDescribeUncoveredRemote(dictWorkflow, dictStatus, "zenodo")
    if sUncovered:
        return [_fdictStaleBlockerSaying(
            _fdictZenodoVerifyStaleBlocker(), sUncovered)]
    if dictStatus.get("bComparisonWithheld"):
        # Nothing was compared, so no copy claim either way: the archive's
        # not-public blocker is this service's one charge.
        return []
    if not _fbLevel2UnchangedSinceVerify(
        dictWorkflow, filesRepo, dictStatus,
    ):
        return [_fdictChangedSinceVerifyBlocker(
            _fdictZenodoVerifyStaleBlocker(), "Zenodo")]
    listBlockers = _flistPerStepSyncBlockers(
        dictWorkflow, dictStatus,
        sCriterion="not-in-zenodo-deposit",
        sRemediationHint=(
            "Published files differ from the Zenodo deposit — archive "
            "to clear blocker"
        ),
    )
    if listBlockers or fbWorkflowFullySyncedWithZenodo(
        dictWorkflow, filesRepo,
    ):
        return listBlockers
    return [_fdictZenodoUnexplainedRefusalBlocker(dictStatus)]


def _flistPublicAccessLevel2Blockers(dictWorkflow, filesRepo, sService):
    """Return the workflow-scope blocker for a copy that is not known public.

    ``not-public`` fires its own criterion, whose hint is the reason the
    verify recorded and names the remedy. ``unknown`` is charged to the
    service's stale criterion exactly once (see
    :func:`_flistUnchargedUnknownAccessBlockers`), because the scalar gate
    refuses it and a refusal no blocker names lets the header outrank
    the row.
    """
    dictAccess = fdictDescribePublicAccess(dictWorkflow, filesRepo, sService)
    if dictAccess["sState"] == S_EVIDENCE_UNKNOWN:
        return _flistUnchargedUnknownAccessBlockers(
            dictWorkflow, filesRepo, sService, dictAccess["sReason"])
    if dictAccess["sState"] != S_ACCESS_NOT_PUBLIC:
        return []
    if sService == "github":
        return [_fdictWorkflowScopeLevel2Blocker(
            sCriterion="github-repository-not-public",
            sRemediationHint=dictAccess["sReason"],
        )]
    return [_fdictWorkflowScopeLevel2Blocker(
        sCriterion="zenodo-archive-not-public",
        sRemediationHint=dictAccess["sReason"],
    )]


def _flistUnchargedUnknownAccessBlockers(
    dictWorkflow, filesRepo, sService, sReason,
):
    """Charge an unknown reader verdict to the stale criterion, unless done.

    When the record cannot answer at all (none, stale, about another
    remote) the copy blockers have already emitted this service's stale
    blocker, and a second would say the same thing twice. A record that
    names its remote but never asked what a reader is served is NOT
    caught there: its copy may match, so nothing else blocks, and the
    header painted Level 2 over a row that read "?".
    """
    dictStatus = scheduledReverify.fdictReadCachedSyncStatus(
        filesRepo, sService)
    if _fsDescribeEvidenceGap(dictWorkflow, dictStatus, sService):
        return []
    fdictStaleBlocker = (_fdictGithubVerifyStaleBlocker if sService == "github"
                         else _fdictZenodoVerifyStaleBlocker)
    return [_fdictStaleBlockerSaying(fdictStaleBlocker(), sReason)]


def _fdictStaleBlockerSaying(dictStaleBlocker, sReason):
    """Return a stale blocker that names why the evidence cannot answer."""
    dictStaleBlocker["sRemediationHint"] = sReason
    return dictStaleBlocker


S_BASENAME_COLLISION_CRITERION = "basename-collision"


def flistLevel2BasenameCollisions(dictWorkflow):
    """Return each group of published Level 2 files sharing a basename.

    A Zenodo deposit is FLAT: files upload under their basenames, the
    second of a colliding pair overwrites the first, and the archive
    therefore refuses such a selection (``_fnRefuseBasenameCollisions``).
    This states that refusal before the researcher clicks. Read from
    the workflow alone, so the poll can answer it.
    """
    dictByBasename = {}
    for sPath in _flistLevel2CanonicalPaths(dictWorkflow):
        dictByBasename.setdefault(posixpath.basename(sPath), []).append(sPath)
    return [sorted(listPaths) for _sName, listPaths in sorted(
        dictByBasename.items()) if len(listPaths) > 1]


def _flistBasenameCollisionLevel2Blockers(dictWorkflow):
    """Return a blocker on each step owning a colliding file, homing the rest."""
    listGroups = flistLevel2BasenameCollisions(dictWorkflow)
    if not listGroups:
        return []
    setColliding = {sPath for listGroup in listGroups for sPath in listGroup}
    sHint = (
        "A Zenodo deposit is flat, so files sharing a name overwrite "
        "each other: " + "; ".join(", ".join(listGroup)
                                   for listGroup in listGroups)
        + ". Rename one of each.")
    dictTemplateValues = fdictWorkflowTemplateValues(dictWorkflow)
    listBlockers, setClaimed = [], set()
    for iStepIndex, dictStep in enumerate(
            dictWorkflow.get("listSteps", []) or []):
        if not isinstance(dictStep, dict):
            continue
        listOffending = sorted(setColliding & set(
            _flistStepPublishedPaths(dictStep, dictTemplateValues)))
        if listOffending:
            setClaimed.update(listOffending)
            listBlockers.append(_fdictBuildSyncStepBlocker(
                dictWorkflow, iStepIndex, listOffending,
                S_BASENAME_COLLISION_CRITERION, sHint))
    listUnclaimed = sorted(setColliding - setClaimed)
    if listUnclaimed:
        listBlockers.append({
            "iLevel": 2, "iStepIndex": -1,
            "sStepLabel": _S_WORKFLOW_SCOPE_LABEL, "sScope": "workflow",
            "sCriterion": "basename-collision",
            "listOffendingFiles": listUnclaimed,
            "listOffendingUpstreamSteps": [], "sRemediationHint": sHint,
        })
    return listBlockers


def _flistAiDeclarationLevel2Blockers(dictWorkflow, filesRepo):
    """Return the ai-declaration L2 blocker, or empty list.

    Four failure modes: no ai-declaration step at all (workflow-scope,
    re-homed to the ghost row); the step exists but the researcher has
    not signed it off; the sign-off is STALE because another step's
    files changed afterwards; or whether it is stale could not be
    checked. The last three are per-step and land on the declaration
    step's own row -- the declaration only has meaning at publication,
    so the sign-off is enforced here rather than at L1.
    """
    if not fbWorkflowHasAiDeclarationStep(dictWorkflow):
        return [{
            "iLevel": 2,
            "iStepIndex": -1,
            "sStepLabel": _S_WORKFLOW_SCOPE_LABEL,
            "sScope": "workflow",
            "sCriterion": "missing-ai-declaration-step",
            "listOffendingFiles": [],
            "listOffendingUpstreamSteps": [],
            "sRemediationHint":
                "Add an AI declaration step to record agent involvement",
        }]
    if fbWorkflowAiDeclarationAttested(dictWorkflow, filesRepo):
        return []
    listBlockers = []
    for iStepIndex, dictStep in enumerate(
        (dictWorkflow or {}).get("listSteps") or [],
    ):
        if not fbStepIsAiDeclaration(dictStep):
            continue
        dictFailure = _fdictDeclarationFailure(
            dictWorkflow, dictStep, filesRepo)
        if dictFailure is None:
            continue
        listBlockers.append({
            "iLevel": 2,
            "iStepIndex": iStepIndex,
            "sStepLabel": _fsLabelForStep(dictWorkflow, iStepIndex),
            "sScope": "step",
            "listOffendingUpstreamSteps": [],
            **dictFailure,
        })
    return listBlockers


def _fdictDeclarationFailure(dictWorkflow, dictStep, filesRepo):
    """Return a failing step's criterion, hint and files, or None.

    An unsigned step is ``ai-declaration-unattested``; a signed one
    fails only on the freshness verdict, which names its own cause.
    """
    sUser = ((dictStep or {}).get("dictVerification") or {}).get("sUser")
    if sUser not in ("passed", "stale"):
        return {
            "sCriterion": "ai-declaration-unattested",
            "sRemediationHint": "Attest the AI Declaration step — open it and "
                     "verify the declaration",
            "listOffendingFiles": [],
        }
    dictVerdict = fdictDeclarationFreshness(dictWorkflow, filesRepo)
    if fbDeclarationFreshnessPasses(dictVerdict):
        return None
    if dictVerdict["sVerdict"] == S_FRESHNESS_STALE:
        return {
            "sCriterion": "ai-declaration-stale",
            "sRemediationHint": fsDescribeStaleDeclaration(
                dictWorkflow, dictVerdict["listChanges"]),
            "listOffendingFiles": [
                dictChange["sPath"]
                for dictChange in dictVerdict["listChanges"]],
        }
    return {
        "sCriterion": "ai-declaration-uncheckable",
        "sRemediationHint": (dictVerdict.get("sReason") or "Could not check the "
                  "AI Declaration's coverage.")
        + " Level 2 stays blocked until it can be checked.",
        "listOffendingFiles": [],
    }


def _fsLabelForStepId(dictWorkflow, sStepId):
    """Return the label of the step with this id, or "" when it is gone."""
    for iIndex, dictStep in enumerate(
        (dictWorkflow or {}).get("listSteps") or [],
    ):
        if not isinstance(dictStep, dict):
            continue
        if sStepId in (dictStep.get("sStepId"), dictStep.get("sDirectory")):
            return _fsLabelForStep(dictWorkflow, iIndex)
    return ""


def fdictDeclarationFreshnessForDisplay(dictWorkflow, filesRepo):
    """Return the freshness verdict plus the sentence the dashboard shows.

    The sentence is composed here, beside the blocker that carries the
    same words, so the row and the blocker cannot word one verdict two
    ways and no surface derives it in JavaScript.
    """
    dictVerdict = dict(fdictDeclarationFreshness(dictWorkflow, filesRepo))
    if dictVerdict["sVerdict"] == S_FRESHNESS_STALE:
        dictVerdict["sMessage"] = fsDescribeStaleDeclaration(
            dictWorkflow, dictVerdict["listChanges"])
    else:
        dictVerdict["sMessage"] = dictVerdict.get("sReason", "")
    return dictVerdict


def fsDescribeStaleDeclaration(dictWorkflow, listChanges):
    """Return the sentence naming what changed and what to do about it.

    Changes are grouped by step and kind, so the sentence reads
    "Step A03's outputs and A05's scripts changed ..." rather than
    listing files; the files ride separately as offending files.
    """
    listParts = []
    for dictChange in listChanges or []:
        sLabel = _fsLabelForStepId(dictWorkflow, dictChange.get("sStepId"))
        sOwner = f"{sLabel}'s" if sLabel else "a removed step's"
        sPart = f"{sOwner} {dictChange.get('sKind') or 'files'}"
        if sPart not in listParts:
            listParts.append(sPart)
    if not listParts:
        sWhat = "The covered files"
    elif len(listParts) == 1:
        sWhat = "Step " + listParts[0]
    else:
        sWhat = ("Steps " + ", ".join(listParts[:-1]) + " and "
                 + listParts[-1])
    return (sWhat + " changed after the AI Declaration was signed off "
            "— review the declaration and sign off again.")


def _fbSyncCacheStale(dictStatus):
    """Return True iff the cached verify is too old to trust per-step rows.

    A never-verified cache (``sLastVerified`` is None / absent) counts
    as stale for blocker-surfacing purposes: the dashboard should tell
    the researcher to verify, not silently emit per-step rows from
    empty divergence data.

    So does a cache verified under an EARLIER publication scope. Both
    mean the same thing to the researcher -- the evidence does not
    answer the question now being asked, and the fix is one Verify now
    -- and the criterion is named for the verification being stale,
    not for the clock. Without this the gate refused Level 2 on scope
    while the blocker list said nothing about GitHub at all, which is
    a refusal with no reason attached: exactly the unexplained-dash
    failure the Level 3 envelope row was given a criterion to avoid.
    """
    from . import publicationScope
    if not publicationScope.fbCachedScopeIsCurrent(dictStatus):
        return True
    return not _fbCachedSyncStatusFresh(dictStatus, F_MAX_STALE_HOURS)


def _flistPerStepSyncBlockers(
    dictWorkflow, dictStatus, sCriterion, sRemediationHint,
):
    """Project the divergence list onto steps, and home what is left over.

    The projection alone under-reports, and it did so silently for as
    long as every published path belonged to some step. A Level 2 path
    that no step declares -- ``project.json`` is the standing example,
    and it JOINED Level 2 scope in 2026-08-27 -- falls out of the
    intersection and produces no blocker at all, while
    ``_fbCachedSyncStatusFullMatch`` goes on refusing the level for it.
    The researcher then clears every blocker the dashboard lists, stays
    at Level 1, and is given nothing to act on. That was observed on a
    real project: with the GitHub cache freshly re-verified the blocker
    list came back EMPTY while the gate still answered Level 1.

    So the projection's leftovers are homed at workflow scope rather
    than dropped. The rule is a relationship, not a list: whatever the
    gate can refuse for, the blockers must be able to name.
    """
    setDiverged = _fsetDivergedPaths(dictStatus)
    if not setDiverged:
        return []
    listSteps = dictWorkflow.get("listSteps", []) or []
    listBlockers = []
    setClaimed = set()
    for iStepIndex, dictStep in enumerate(listSteps):
        if not isinstance(dictStep, dict):
            continue
        listOffending = _flistStepDivergedFiles(
            dictStep, setDiverged,
            fdictWorkflowTemplateValues(dictWorkflow),
        )
        if not listOffending:
            continue
        setClaimed.update(listOffending)
        listBlockers.append(_fdictBuildSyncStepBlocker(
            dictWorkflow, iStepIndex,
            listOffending, sCriterion, sRemediationHint,
        ))
    listBlockers.extend(_flistUnclaimedSyncBlockers(
        dictStatus, setClaimed, sCriterion, sRemediationHint,
    ))
    return listBlockers


def _flistUnclaimedSyncBlockers(
    dictStatus, setClaimed, sCriterion, sRemediationHint,
):
    """Return the workflow-scope blocker for diverged paths no step owns.

    The set is derived the way the GATE derives it -- Level 2 paths of
    ``listComparedPaths``, intersected with the divergences -- and not
    from the divergence list alone. That is the difference between
    naming what the gate refuses for and inventing a second opinion
    about it, and the second opinion fails in both directions: a path
    the verify never compared would manufacture a blocker the gate does
    not hold, while a path outside the Level 2 selection would go
    unreported. Mirroring ``_fbCachedSyncStatusFullMatch``'s final line
    is what keeps the two in lockstep.

    Level 2 only, deliberately. An envelope file that diverged is Level
    3's business and already has its own criterion; emitting it here
    would re-couple the two rungs through the blocker list after the
    gates were split apart.
    """
    from . import publicationScope
    setLevel2 = publicationScope.fsetSelectLevel2Paths(
        (dictStatus or {}).get("listComparedPaths") or [],
    )
    listUnclaimed = sorted(
        (setLevel2 & _fsetDivergedPaths(dictStatus)) - setClaimed
    )
    if not listUnclaimed:
        return []
    return [{
        "iLevel": 2,
        "iStepIndex": -1,
        "sStepLabel": _S_WORKFLOW_SCOPE_LABEL,
        "sScope": "workflow",
        "sCriterion": sCriterion,
        "listOffendingFiles": listUnclaimed,
        "listOffendingUpstreamSteps": [],
        "sRemediationHint": sRemediationHint,
    }]


def _fsetDivergedPaths(dictStatus):
    """Return the set of repo-relative paths in ``listDiverged``."""
    setPaths = set()
    for dictEntry in (dictStatus or {}).get("listDiverged", []) or []:
        if isinstance(dictEntry, dict):
            sPath = dictEntry.get("sPath")
            if isinstance(sPath, str) and sPath:
                setPaths.add(sPath)
    return setPaths


def _flistStepDivergedFiles(dictStep, setDiverged, dictTemplateValues):
    """Return the step's published files that intersect ``setDiverged``."""
    listFiles = _flistStepPublishedPaths(dictStep, dictTemplateValues)
    return [sPath for sPath in listFiles if sPath in setDiverged]


def _flistStepPublishedPaths(dictStep, dictTemplateValues):
    """Return every repo-relative path a step declares, any category.

    The set the per-step sync projection intersects with the remote
    divergence list. It must be a SUPERSET of what the reverify
    compares, and until 2026-08-25 it was ``_flistStepOutputFiles`` —
    a strict subset. Everything else the reverify hashes against
    GitHub and Zenodo (inputs, scripts, test standards, generated test
    files, and the AI declaration) was compared, found diverged,
    recorded in ``syncStatus.json`` — and then dropped here, because
    no step's output arrays contained it. No blocker was emitted, the
    ``github-mirror`` requirement read satisfied, and the row rendered
    a check. A researcher whose declaration file did not match GitHub
    was told it did. The declaration made it unmissable because that
    step has NO outputs at all, so its row could never be anything
    but green; a diverged script had the same defect one file at a
    time.

    Over-inclusion is inert and under-inclusion is a false pass, which
    is why this errs wide: ``setDiverged`` holds only paths the
    reverify actually compared, so a path listed here that was never
    compared simply cannot intersect it. That asymmetry is the reason
    this is a separate collector rather than a reuse of
    ``_flistStepDeclaredPaths`` — that one feeds the L3 manifest
    check, where a path the manifest legitimately omits (standards,
    declaration and test files are pinned only when the workflow
    archives tests) would become a false FAILURE. The two sets are
    close today and must be free to diverge; the direction each is
    allowed to be wrong in is opposite.
    """
    from .manifestPaths import (
        flistStepDeclarationRepoPaths,
        flistStepInputRepoPaths,
        flistStepScriptRepoPaths,
        flistStepStandardsRepoPaths,
    )
    from .manifestWriter import flistStepTestFileRepoPaths

    listPaths = list(_flistStepOutputFiles(dictStep, dictTemplateValues))
    for flistCollectCategory in (
        flistStepInputRepoPaths,
        flistStepScriptRepoPaths,
        flistStepStandardsRepoPaths,
        flistStepDeclarationRepoPaths,
        flistStepTestFileRepoPaths,
    ):
        listPaths.extend(flistCollectCategory(dictStep) or [])
    return [sPath for sPath in listPaths if sPath]


def _fdictBuildSyncStepBlocker(
    dictWorkflow, iStepIndex,
    listOffendingFiles, sCriterion, sRemediationHint,
):
    """Build a per-step L2 blocker entry for a sync-divergence criterion."""
    return {
        "iLevel": 2,
        "iStepIndex": iStepIndex,
        "sStepLabel": _fsLabelForStep(dictWorkflow, iStepIndex),
        "sScope": "step",
        "sCriterion": sCriterion,
        "listOffendingFiles": listOffendingFiles,
        "listOffendingUpstreamSteps": [],
        "sRemediationHint": sRemediationHint,
    }


def _fdictGithubVerifyStaleBlocker():
    """Build the workflow-scope ``github-verify-stale`` blocker entry."""
    return {
        "iLevel": 2,
        "iStepIndex": -1,
        "sStepLabel": _S_WORKFLOW_SCOPE_LABEL,
        "sScope": "workflow",
        "sCriterion": "github-verify-stale",
        "listOffendingFiles": [],
        "listOffendingUpstreamSteps": [],
        "sRemediationHint":
            "GitHub sync check is stale — re-verify to refresh status",
    }


def _fdictChangedSinceVerifyBlocker(dictStaleBlocker, sServiceName):
    """Say a published file changed since the last check, via the stale criterion."""
    dictStaleBlocker["sRemediationHint"] = (
        "Published files changed (or were declared) after the last "
        f"{sServiceName} check — re-verify to compare them"
    )
    return dictStaleBlocker


def _fdictZenodoUnexplainedRefusalBlocker(dictStatus):
    """Name why the Zenodo gate refuses when no divergence does.

    Two causes remain once divergence is excluded. No DOI on the
    verified record means nothing has been deposited to publish to
    (``not-in-zenodo-deposit``); anything else -- the verify ran against
    the other Zenodo instance than the project is configured for, or
    the cache contradicts itself -- is evidence that no longer answers
    the question, which the stale criterion already says.
    """
    if not (dictStatus or {}).get("sZenodoDoi"):
        dictBlocker = _fdictZenodoVerifyStaleBlocker()
        dictBlocker["sCriterion"] = "not-in-zenodo-deposit"
        dictBlocker["sRemediationHint"] = (
            "No Zenodo DOI is recorded for this project — archive to "
            "a deposit, then re-verify"
        )
        return dictBlocker
    dictBlocker = _fdictZenodoVerifyStaleBlocker()
    dictBlocker["sRemediationHint"] = (
        "The last Zenodo check ran against a different instance than "
        "this project is configured for, or contradicts itself — "
        "re-verify to refresh status"
    )
    return dictBlocker


def _fdictZenodoVerifyStaleBlocker():
    """Build the workflow-scope ``zenodo-verify-stale`` blocker entry."""
    return {
        "iLevel": 2,
        "iStepIndex": -1,
        "sStepLabel": _S_WORKFLOW_SCOPE_LABEL,
        "sScope": "workflow",
        "sCriterion": "zenodo-verify-stale",
        "listOffendingFiles": [],
        "listOffendingUpstreamSteps": [],
        "sRemediationHint":
            "Zenodo sync check is stale — re-verify to refresh status",
    }


def _flistAiProvenanceLevel2Blockers(dictWorkflow):
    """Return the workflow-scope AI-provenance L2 blockers.

    Two independent project-level declarations gate Level 2 beside the
    published-copy criteria: the models that did the work
    (``ai-models-undeclared``) and the Personal AI Configuration
    answer (``personal-layer-unanswered``). Both count in the
    workflow-scope L2 header cell (2026-08-27 ruling), so a satisfied
    declaration earns the header partial credit even while a verify
    cache is stale. The AI *Declaration* is deliberately absent here:
    it is a step, its attestation surfaces on the step's own row, and
    counting it at this scope as well is the double count the ruling
    removed.
    """
    listBlockers = []
    if not replayGate.fbWorkflowDeclaresAiModels(dictWorkflow):
        listBlockers.append(_fdictWorkflowScopeLevel2Blocker(
            sCriterion="ai-models-undeclared",
            sRemediationHint=(
                "Declare each AI model used in the AI section of "
                "the Project block"
            ),
        ))
    if not replayGate.fbWorkflowDeclaresPersonalLayer(dictWorkflow):
        listBlockers.append(_fdictWorkflowScopeLevel2Blocker(
            sCriterion="personal-layer-unanswered",
            sRemediationHint=(
                "Answer the Personal AI Configuration question in "
                "the AI section of the Project block"
            ),
        ))
    return listBlockers


def _flistImageArchiveLevel2Blockers(dictWorkflow, filesRepo):
    """Return the workflow-scope environment-archive L2 blocker, if any."""
    if fbImageArchiveQuestionSettled(dictWorkflow, filesRepo):
        return []
    return [_fdictWorkflowScopeLevel2Blocker(
        sCriterion="image-archive-unanswered",
        sRemediationHint=(
            "Answer the Environment archive question in the Artifacts "
            "section of the Project block: deposit the container "
            "image, point at a deposit that already holds it, or "
            "decline. Declining passes this requirement — but the "
            "image is a local resource a prune or a rebuild can "
            "remove, so the opportunity may not come back."
        ),
    )]


def _fdictWorkflowScopeLevel2Blocker(sCriterion, sRemediationHint):
    """Build one workflow-scope L2 blocker entry from its two texts."""
    return {
        "iLevel": 2,
        "iStepIndex": -1,
        "sStepLabel": _S_WORKFLOW_SCOPE_LABEL,
        "sScope": "workflow",
        "sCriterion": sCriterion,
        "listOffendingFiles": [],
        "listOffendingUpstreamSteps": [],
        "sRemediationHint": sRemediationHint,
    }


# ----------------------------------------------------------------------
# L2 Overleaf + arXiv blocker surfaces (Stage 4 of the PROOF-ladder plan).
#
# The Overleaf helper emits per-step ``figure-not-frozen`` blockers,
# suppressed when the workflow has no Overleaf binding — a data-only
# workflow is L2-publishable without a manuscript. The arXiv helper
# emits workflow-scope ``arxiv-mismatch`` and ``arxiv-version-stale``
# blockers, suppressed when no arXiv submission is recorded — the
# arXiv criteria are an opt-in claim, so an unconfigured connection
# is neutral ("not tracked"), never a gap.
# ----------------------------------------------------------------------


def _flistOverleafLevel2Blockers(dictWorkflow, filesRepo):
    """Return a bound project's Overleaf L2 blockers, or empty list.

    A per-step ``figure-not-frozen`` for each step with a figure not
    pushed at the recorded commit, and one workflow-scope blocker when
    the Overleaf row is not green. The Level 2 gate reads this list, so
    it is the single authority on what Overleaf requires (ruling F5).
    """
    if not fbWorkflowHasOverleafBinding(dictWorkflow):
        return []
    setPushed = _fsetPushedFigurePaths(dictWorkflow, filesRepo)
    listSteps = (dictWorkflow or {}).get("listSteps", []) or []
    listBlockers = []
    for iStepIndex, dictStep in enumerate(listSteps):
        if not isinstance(dictStep, dict):
            continue
        listOffending = _flistStepFiguresNotFrozen(dictStep, setPushed)
        if listOffending:
            listBlockers.append(_fdictFigureNotFrozenBlocker(
                dictWorkflow, iStepIndex, listOffending,
            ))
    return listBlockers + _flistOverleafVerifyBlockers(filesRepo)


def _flistOverleafVerifyBlockers(filesRepo):
    """Return the workflow-scope blocker while the Overleaf row is not green.

    The row is green on exactly a fresh, scope-current check that
    compared figures and found every one matching, which is what the
    two cached-status predicates the GitHub and Zenodo gates use say.
    """
    dictStatus = scheduledReverify.fdictReadCachedSyncStatus(
        filesRepo, "overleaf",
    )
    if not _fbCachedSyncStatusFresh(dictStatus, F_MAX_STALE_HOURS):
        return [_fdictOverleafWorkflowBlocker(
            sCriterion="overleaf-verify-stale", listOffendingFiles=[],
            sHint=("The Overleaf check is missing or stale — click "
                   "Verify now on the Overleaf manuscript row"))]
    if _fbCachedSyncStatusFullMatch(dictStatus):
        return []
    listDiverged = [
        dictEntry.get("sPath") for dictEntry in
        dictStatus.get("listDiverged") or [] if isinstance(dictEntry, dict)
    ]
    return [_fdictOverleafWorkflowBlocker(
        sCriterion="not-in-overleaf", listOffendingFiles=listDiverged,
        sHint=("The last Overleaf check did not find every figure "
               "matching — push figures from the Repos panel, then "
               "verify again"))]


def _fdictOverleafWorkflowBlocker(sCriterion, listOffendingFiles, sHint):
    """Build one workflow-scope Overleaf blocker entry."""
    return {
        "iLevel": 2,
        "iStepIndex": -1,
        "sStepLabel": _S_WORKFLOW_SCOPE_LABEL,
        "sScope": "workflow",
        "sCriterion": sCriterion,
        "listOffendingFiles": listOffendingFiles,
        "listOffendingUpstreamSteps": [],
        "sRemediationHint": sHint,
    }


def _fsetPushedFigurePaths(dictWorkflow, filesRepo):
    """Return the set of repo-relative figure paths in the push manifest."""
    from .overleafSync import flistOverleafPushedFiguresAt
    sCommit = _fsOverleafRecordedCommit(dictWorkflow)
    return set(flistOverleafPushedFiguresAt(filesRepo, sCommit))


def _flistStepFiguresNotFrozen(dictStep, setPushed):
    """Return declared plot paths absent from the Overleaf push manifest."""
    listOffending = []
    for sPath in dictStep.get("saPlotFiles", []) or []:
        if isinstance(sPath, str) and sPath and sPath not in setPushed:
            listOffending.append(sPath)
    return listOffending


def _fdictFigureNotFrozenBlocker(
    dictWorkflow, iStepIndex, listOffendingFiles,
):
    """Build one per-step ``figure-not-frozen`` blocker entry."""
    return {
        "iLevel": 2,
        "iStepIndex": iStepIndex,
        "sStepLabel": _fsLabelForStep(dictWorkflow, iStepIndex),
        "sScope": "step",
        "sCriterion": "figure-not-frozen",
        "listOffendingFiles": listOffendingFiles,
        "listOffendingUpstreamSteps": [],
        "sRemediationHint":
            "Plot not pushed to Overleaf at recorded commit — "
            "push manuscript figures",
    }


def _flistArxivLevel2Blockers(dictWorkflow, filesRepo):
    """Return workflow-scope arXiv L2 blockers, or empty list.

    Suppressed entirely when no arXiv submission is recorded — an
    unconfigured connection is neutral, not a gap, so it must not
    paint a workflow-scope warning.
    """
    if not fbWorkflowHasArxivConnection(dictWorkflow):
        return []
    dictArxiv = _fdictArxivConfig(dictWorkflow)
    listBlockers = []
    if not _fbArxivTarballMatchesPushManifest(
        dictWorkflow, filesRepo,
    ):
        listBlockers.append(_fdictArxivMismatchBlocker())
    if not _fbArxivVersionCurrent(dictArxiv):
        listBlockers.append(_fdictArxivVersionStaleBlocker())
    return listBlockers


def _fdictArxivMismatchBlocker():
    """Build the workflow-scope ``arxiv-mismatch`` blocker entry."""
    return {
        "iLevel": 2,
        "iStepIndex": -1,
        "sStepLabel": _S_WORKFLOW_SCOPE_LABEL,
        "sScope": "workflow",
        "sCriterion": "arxiv-mismatch",
        "listOffendingFiles": [],
        "listOffendingUpstreamSteps": [],
        "sRemediationHint":
            "arXiv tarball doesn't match Overleaf push at recorded "
            "commit",
    }


def _fdictArxivVersionStaleBlocker():
    """Build the workflow-scope ``arxiv-version-stale`` blocker entry."""
    return {
        "iLevel": 2,
        "iStepIndex": -1,
        "sStepLabel": _S_WORKFLOW_SCOPE_LABEL,
        "sScope": "workflow",
        "sCriterion": "arxiv-version-stale",
        "listOffendingFiles": [],
        "listOffendingUpstreamSteps": [],
        "sRemediationHint":
            "arXiv has a newer version — update sArxivVersion or "
            "re-submit",
    }


# ----------------------------------------------------------------------
# L3 per-step blockers + workflow-scope blockers (Stage 5).
# ----------------------------------------------------------------------

# Allowlist of common scientific binaries scanned for heuristically in
# step commands. The plan calls these out by name as the realistic
# false-waiver defenders; full static parsing of arbitrary commands is
# explicitly out of scope (see plan section E).
TUPLE_COMMON_SCIENTIFIC_BINARIES = (
    "vplanet", "vconverge", "multiplanet", "bigplanet", "vspace",
)


def flistLevel3Blockers(dictWorkflow, filesRepo, bHostProject):
    """Return per-step + workflow-scope L3 blockers with the unified schema.

    Each entry has ``iLevel=3``, ``iStepIndex`` (-1 for workflow scope),
    ``sStepLabel`` ("(workflow)" for workflow scope), ``sCriterion``,
    ``listOffendingFiles``, ``listOffendingUpstreamSteps``, ``sScope``,
    and ``sRemediationHint``. Returns an empty list when the workflow
    has no project repo so the caller treats missing repo the same as
    L1 does.

    ``bHostProject`` has NO DEFAULT, deliberately. Level 3 is defined by
    a pinned container image — a digest, a linted Dockerfile, a
    docker-based reproduce.sh, an in-container rerun attestation — so a
    project that runs on the host cannot reach it by any amount of
    work, and the honest answer is one blocker saying so. A default
    would let a caller that forgot to ask hand a host project the seven
    container criteria instead, each with a remediation hint telling
    the researcher to do something that cannot help. A missing argument
    is a TypeError; a wrong answer is a researcher chasing a Dockerfile
    their project does not have.
    """
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    if bHostProject:
        return [_fdictBuildL3WorkflowBlocker(S_L3_HOST_MODE_CRITERION)]
    tCacheKey = (
        "L3",
        _fsWorkflowBlockerFingerprint(dictWorkflow),
        _fsRepoFingerprint(filesRepo),
        _fsSyncStatusFingerprint(filesRepo),
        _fsBinaryStateFingerprint(dictWorkflow, filesRepo),
        _fsEnvelopeStateFingerprint(filesRepo),
    )
    listCached = _flistBlockerCacheLookup(tCacheKey)
    if listCached is not None:
        return listCached
    listResult = _flistComputeLevel3Blockers(dictWorkflow, filesRepo)
    _fnBlockerCacheStore(tCacheKey, listResult)
    return listResult


def _fsEnvelopeStateFingerprint(filesRepo):
    """SHA over each envelope file's live content hash.

    The envelope-agreement gate now compares each envelope file's
    CURRENT hash against the one the last remote verify graded, so its
    answer changes when an envelope file is regenerated -- an event no
    other cache-key component sees (the sync cache is untouched, the
    mtime fingerprint covers step outputs only). Without this
    component the fixed gate flips and the cached blocker list keeps
    quoting the old answer, which is the masked-transition class
    ``_fsBinaryStateFingerprint`` exists for. Reads the snapshot's
    pre-fetched hashes, so on the poll path it costs no extra exec.
    """
    listOnDisk = _flistEnvelopePathsOnDisk(filesRepo)
    if not listOnDisk:
        return "none"
    try:
        dictLive = filesRepo.fdictHashFiles(listOnDisk)
    except (OSError, ValueError) as error:
        fnReRaiseControlPlaneRefusal(error)
        dictLive = {}
    listEntries = [
        (sPath, (dictLive.get(sPath) or {}).get("sSha256"))
        for sPath in listOnDisk
    ]
    sCanonical = json.dumps(listEntries, sort_keys=True, default=str)
    return hashlib.sha256(sCanonical.encode("utf-8")).hexdigest()


def _fsLevel2ContentFingerprint(dictWorkflow, filesRepo):
    """SHA over each Level 2 file's live content hash (or ``"none"``)."""
    dictLive = _fdictLevel2LiveHashes(dictWorkflow, filesRepo)
    if not dictLive:
        return "none"
    sCanonical = json.dumps(sorted(dictLive.items()))
    return hashlib.sha256(sCanonical.encode("utf-8")).hexdigest()


def _fsBinaryStateFingerprint(dictWorkflow, filesRepo):
    """SHA over each declared binary's live hash + its env.json capture.

    The L3 blocker cache is keyed by workflow content, which does not
    change when a binary is rebuilt. Without this component a
    ``binary-drifted`` transition (or its clearing) would be masked by
    a stale cache — the same class of bug the sync-status fingerprint
    fixes for the remote caches. Reads the snapshot's pre-fetched
    hashes, so on the poll path it costs no extra exec. Returns
    ``"none"`` when the workflow declares no binaries.
    """
    listPaths = flistWorkflowBinaryPaths(dictWorkflow)
    if not listPaths:
        return "none"
    dictCaptured = _fdictCapturedBinaryHashes(filesRepo)
    try:
        dictLive = filesRepo.fdictHashAbsolutePaths(listPaths)
    except (OSError, ValueError) as error:
        fnReRaiseControlPlaneRefusal(error)
        dictLive = {}
    listEntries = [
        (sPath, dictLive.get(sPath), dictCaptured.get(sPath))
        for sPath in listPaths
    ]
    sCanonical = json.dumps(listEntries, sort_keys=True, default=str)
    return hashlib.sha256(sCanonical.encode("utf-8")).hexdigest()


def _flistComputeLevel3Blockers(dictWorkflow, filesRepo):
    """Uncached L3-blocker evaluation — the body of the original gate."""
    if not fbWorkflowHasProjectRepo(filesRepo):
        return []
    listBlockers = []
    listBlockers.extend(
        _flistL3WorkflowScopeBlockers(dictWorkflow, filesRepo),
    )
    listBlockers.extend(
        _flistL3PerStepBlockers(dictWorkflow, filesRepo),
    )
    return listBlockers


def _flistL3WorkflowScopeBlockers(dictWorkflow, filesRepo):
    """Return the workflow-scope L3 blocker entries."""
    dictChecks = _fdictL3WorkflowChecks(dictWorkflow, filesRepo)
    listBlockers = []
    for sCriterion, bPassed in dictChecks.items():
        if not bPassed:
            listBlockers.append(
                _fdictBuildL3WorkflowBlocker(sCriterion),
            )
    return listBlockers


def _fdictL3WorkflowChecks(dictWorkflow, filesRepo):
    """Return ``{sCriterion: bPassed}`` for every workflow-scope L3 check."""
    return {
        "dockerfile-not-pinned": fbVerifyDockerfilePinned(filesRepo),
        "dependency-lock-missing": fbVerifyDependencyLock(filesRepo),
        "environment-snapshot-missing": fbVerifyEnvironmentSnapshot(
            filesRepo,
        ),
        "reproduce-script-missing": fbVerifyReproduceScript(
            filesRepo, dictWorkflow,
        ),
        "l3-attestation-stale": fbL3AttestationCurrent(
            filesRepo, dictWorkflow,
        ),
        "binaries-not-declared-or-waived": fbWorkflowDeclaresBinaries(
            dictWorkflow,
        ),
        "envelope-not-in-github-mirror":
            fbEnvelopeMatchesGithubMirror(filesRepo),
        "envelope-not-in-zenodo-archive":
            fbEnvelopeMatchesZenodoArchive(filesRepo),
        "attestation-not-in-zenodo-archive":
            fbAttestationIsPubliclyArchived(filesRepo),
        "image-not-archived": fbImageArchiveDeposited(filesRepo),
        "an-archive-is-a-sandbox-deposit": fbNoArchiveIsKnownSandbox(
            dictWorkflow, filesRepo,
        ),
        "reproduce-script-stale": fbVerifyReproduceScriptCurrent(
            filesRepo, dictWorkflow,
        ),
    }


def fbImageArchiveDeposited(filesRepo):
    """Return True iff a deposit covers the image the envelope pins.

    NEVER reads the Level 2 answer. It asks one thing: is there an
    archive that matches? A decline is simply an absent archive, so
    declining is not a lock -- change the answer, deposit, and Level 3
    opens with nothing to undo.
    """
    return imageArchive.fbImageArchiveMatchesEnvelope(
        fdictReadEnvironmentJson(filesRepo),
    )


def fbNoArchiveIsKnownSandbox(dictWorkflow, filesRepo):
    """Return False iff an archive is KNOWN to be a sandbox deposit.

    Zenodo's sandbox mints test DOIs under no preservation
    commitment and may be cleaned at any time, so a deposit there is
    not an archive however exactly its bytes match. A rebuild
    attestation carried by one proves the rebuild happened and proves
    nothing about permanence, which is why the credit is withheld
    rather than the attestation disbelieved.

    Fails CLOSED in the researcher's favour: ``unknown`` passes. Only
    positive evidence of a test instance blocks, because a gate that
    blocked on silence would refuse every deposit vaibify cannot
    classify -- and there is no harm this criterion prevents that an
    abstention causes.
    """
    return not flistDescribeSandboxArchives(dictWorkflow, filesRepo)


def flistDescribeSandboxArchives(dictWorkflow, filesRepo):
    """Return one sentence per archive known to be a sandbox deposit.

    Empty means nothing is known to be one -- which is not the same
    as "both are permanent", and no caller may render it as such. The
    row states the positive from the per-archive verdicts instead.
    """
    listIssues = []
    dictRecord = imageArchive.fdictReadArchiveRecord(
        fdictReadEnvironmentJson(filesRepo),
    )
    if archivePermanence.fsClassifyDepositRecord(dictRecord) == (
        archivePermanence.S_PERMANENCE_SANDBOX
    ):
        listIssues.append(
            "The environment archive is a Zenodo SANDBOX deposit."
        )
    if archivePermanence.fsClassifyDepositRecord(
        _fdictPrimaryZenodoRecord(dictWorkflow),
    ) == archivePermanence.S_PERMANENCE_SANDBOX:
        listIssues.append(
            "This project's Zenodo deposit is a SANDBOX deposit."
        )
    return listIssues


def fdictArchivePermanenceState(dictWorkflow, filesRepo):
    """Return the permanence payload the attestation row renders.

    Ships the per-archive verdicts alongside the gate's answer
    deliberately: the row must be able to say WHICH archive is a
    sandbox deposit, and where it states the positive it reads a
    verdict rather than inferring permanence from a gate that also
    passes on ``unknown``.
    """
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    listIssues = flistDescribeSandboxArchives(dictWorkflow, filesRepo)
    return {
        "bNoArchiveKnownSandbox": not listIssues,
        "listPermanenceIssues": listIssues,
        "sImageArchivePermanence":
            archivePermanence.fsClassifyDepositRecord(
                imageArchive.fdictReadArchiveRecord(
                    fdictReadEnvironmentJson(filesRepo),
                ),
            ),
        "sProjectArchivePermanence":
            archivePermanence.fsClassifyDepositRecord(
                _fdictPrimaryZenodoRecord(dictWorkflow),
            ),
    }


def _fdictPrimaryZenodoRecord(dictWorkflow):
    """Return the CURRENT primary Zenodo deposit record, or ``None``."""
    dictRemotes = (dictWorkflow or {}).get("dictRemotes") or {}
    return dictRemotes.get("zenodo")


def fbAttestationIsPubliclyArchived(filesRepo):
    """Return True iff the archive carries an attestation covering it.

    Level 3 asserts that a stranger can re-fetch and re-execute this
    work. Until this criterion existed, the evidence that the author's
    OWN re-execution passed lived only in
    ``.vaibify/l3_attestation.json`` on the author's disk -- so the
    strongest claim on the ladder rested on a record nobody else could
    read, and a reader had no way to distinguish a project whose
    rebuild had been demonstrated from one where it never had.

    The check is SEMANTIC, and that is the whole design. It asks
    whether the attestation IN THE ARCHIVE truthfully describes the
    manifest IN THE ARCHIVE -- not whether its bytes equal the local
    file's. Byte equality would mean that re-running an unchanged
    project, which rewrites the local attestation's timestamp and
    duration while changing no verdict, dropped Level 3 until a new
    immutable Zenodo version was minted. Re-checking that a years-old
    result still reproduces is the behaviour this ladder exists to
    encourage; it must not cost a DOI.

    ``None`` (a cache predating the check) reads as NOT satisfied,
    like every other criterion here: unproven is not passed. It
    becomes satisfied on the next Zenodo verify. The ROW beside it
    must keep the three states apart -- see
    :func:`fdictArchivedAttestationState` -- because "we looked and it
    is not there" and "nobody has looked" are different sentences and
    only one of them is red.
    """
    return fdictArchivedAttestationState(filesRepo)[
        "bCoversArchivedManifest"
    ] is True


def fdictArchivedAttestationState(filesRepo):
    """Return the TRI-state coverage verdict the Zenodo archive row renders.

    ``bCoversArchivedManifest`` is True (the attestation in the
    archive truthfully describes the manifest in the archive), False
    (a verify compared them and it does not), or ``None`` -- NOBODY
    LOOKED: no Zenodo verify has run, or the cached one predates this
    check. The criterion above collapses ``None`` onto False, which is
    right for a gate (unproven is not passed) and wrong for a colour:
    red is a claim about the archive that nobody earned.
    """
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    dictCached = scheduledReverify.fdictReadCachedSyncStatus(
        filesRepo, "zenodo",
    )
    dictArchived = (dictCached or {}).get("dictArchivedAttestation")
    if not isinstance(dictArchived, dict):
        return {"bCoversArchivedManifest": None}
    return {
        "bCoversArchivedManifest":
            dictArchived.get("bCoversArchivedManifest") is True,
    }


def fdictAttestationPublicationState(filesRepo):
    """Return ``{sService: True | False | None}`` for the attestation copy.

    Answers a question no criterion asks: is the rebuild attestation
    published, per remote. The Level 3 criterion covers the ARCHIVE
    copy only, because GitHub is not an archive -- a repository can be
    renamed, made private, force-pushed or deleted -- so a GitHub copy
    cannot support a permanence claim. It is still the copy a reader
    who clones the repo will look for, which is why the dashboard
    nudges toward it without gating on it.

    THREE states, and the third is the one that must not collapse.
    ``True`` is compared and matching; ``False`` is compared and
    absent-or-diverged; ``None`` is NOT COMPARED -- no verify has run,
    or the cached one predates this path joining the compared set.
    Reading ``None`` as ``False`` would nag a researcher about a file
    the hub has never looked for, and reading it as ``True`` would
    claim a publication nobody checked. The caller renders each
    differently or renders nothing.
    """
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    return {
        sService: _fbAttestationPublishedTo(filesRepo, sService)
        for sService in ("github", "zenodo")
    }


def _fbAttestationPublishedTo(filesRepo, sService):
    """Return the tri-state publication verdict for one remote."""
    from . import publicationScope
    sPath = publicationScope.S_ATTESTATION_REPO_PATH
    dictStatus = scheduledReverify.fdictReadCachedSyncStatus(
        filesRepo, sService,
    )
    if not dictStatus or not dictStatus.get("sLastVerified"):
        return None
    if sPath not in set(dictStatus.get("listComparedPaths") or []):
        return None
    return sPath not in _fsetDivergedPathsOf(dictStatus)


def fbEnvelopeMatchesGithubMirror(filesRepo):
    """Return True iff the published envelope matches the local one.

    The Level 3 half of the published-copy question (2026-08-26). The
    other L3 artifact criteria ask whether the envelope EXISTS and is
    pinned; none of them asked whether the copy on GitHub is the same
    file. A pushed ``reproduce.sh`` that has drifted from the local
    one means a third party's reproduction runs something the
    researcher never ran, and every surface reported Level 3 attained.
    """
    return _fbEnvelopeMatchesRemote(filesRepo, "github")


def fbEnvelopeMatchesZenodoArchive(filesRepo):
    """Return True iff the envelope is in the Zenodo archive, matching.

    The permanent-archive half of the same question (2026-08-26,
    superseding the same day's GitHub-only ruling). GitHub is not an
    archive — repositories are renamed, made private, force-pushed,
    deleted — so an envelope that lives only there gives the Level 3
    claim the lifetime of a mutable host. Within v1.0's closed world
    of two remotes, "the envelope is in the permanent archive"
    reduces to "the envelope is in Zenodo". The verify consults every
    DECLARED record (``scheduledReverify.flistZenodoDeclaredRecords``),
    so a software deposit made by Zenodo's own GitHub integration
    counts once it is declared.

    Zenodo deposits are immutable, so restoring agreement costs a new
    published deposit version rather than a push. Level 3 is therefore
    a release-time property — red through most of a project's life and
    green at publication moments — which is judged correct:
    "reproducible" describes a published artifact, not a state the
    working tree drifts through.
    """
    return _fbEnvelopeMatchesRemote(filesRepo, "zenodo")


def _fbEnvelopeMatchesRemote(filesRepo, sService):
    """Shared envelope-agreement check against one remote's sync cache.

    Unproven is a block, symmetric with the Level 2 gate: an envelope
    nobody has compared cannot support a reproducibility claim. That
    includes a cache from a hub whose verify did not yet cover the
    envelope — detected by asking whether every envelope file that
    exists on disk actually appears in the compared set, rather than
    by trusting a non-empty list.

    Vacuously true when the project has no envelope files at all,
    deliberately: their absence is already reported by
    ``dockerfile-not-pinned`` and its siblings, and a second blocker
    saying the same thing would send the researcher looking for a
    sync problem they do not have.
    """
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    dictStatus = scheduledReverify.fdictReadCachedSyncStatus(
        filesRepo, sService,
    )
    if not dictStatus or not dictStatus.get("sLastVerified"):
        return False
    if not _fbCachedSyncStatusFresh(dictStatus, F_MAX_STALE_HOURS):
        return False
    setCompared = set(dictStatus.get("listComparedPaths") or [])
    listOnDisk = _flistEnvelopePathsOnDisk(filesRepo)
    if not listOnDisk:
        return True
    if not set(listOnDisk).issubset(setCompared):
        return False
    if set(listOnDisk) & _fsetDivergedPathsOf(dictStatus):
        return False
    return _fbEnvelopeUnchangedSinceVerify(
        filesRepo, listOnDisk, dictStatus,
    )


def _fbEnvelopeUnchangedSinceVerify(filesRepo, listOnDisk, dictStatus):
    """Return True iff each envelope file still IS the bytes verify graded.

    The cache's divergence list answers "did the copies agree at
    verify time". It says nothing about the file on disk NOW: an
    envelope file regenerated after the verify left this gate quoting
    a comparison of bytes that no longer existed -- the per-file
    Zenodo badge went red (it compares live blob SHAs) while the
    Level 3 cell stayed green off this cache, and the two truths sat
    on one screen (researcher-reported, 2026-09-01). Verify time and
    read time are different moments, and only the recorded local hash
    connects them.

    A cache without ``dictComparedHashes`` predates the field and
    proves nothing about the current bytes -- unproven blocks, exactly
    as an uncompared path does, and the next verify writes the new
    shape (the ``listComparedPaths`` precedent: honest and
    self-correcting). A live hash the adapter cannot answer blocks the
    same way, never guesses.
    """
    dictRecorded = dictStatus.get("dictComparedHashes") or {}
    try:
        dictLive = filesRepo.fdictHashFiles(listOnDisk)
    except (OSError, ValueError) as error:
        fnReRaiseControlPlaneRefusal(error)
        return False
    for sPath in listOnDisk:
        sLiveSha = (dictLive.get(sPath) or {}).get("sSha256")
        if not sLiveSha:
            return False
        if dictRecorded.get(sPath) != sLiveSha:
            return False
    return True


def _flistEnvelopePathsOnDisk(filesRepo):
    """Return the envelope paths that actually exist in the repo."""
    from . import publicationScope
    return publicationScope.flistSelectEnvelopePathsPresent(filesRepo)


# The single criterion a host project reports, in place of the seven
# container ones. Level 3 is DEFINED by a pinned image; there is no
# host equivalent, and emitting `dockerfile-not-pinned` for a project
# with no Dockerfile would be a lie the researcher could act on.
S_L3_HOST_MODE_CRITERION = "host-mode"

_DICT_L3_REMEDIATION_HINTS = {
    "envelope-not-in-github-mirror":
        "The reproduce script, manifest, dependency lock, environment "
        "snapshot or Dockerfile differs from the copy on GitHub, or "
        "has not been compared against it. Push the current envelope, "
        "then click Verify now on the GitHub mirror row.",
    "attestation-not-in-zenodo-archive":
        "The Zenodo archive carries no rebuild attestation covering "
        "its own manifest, so a reader cannot see that this project "
        "was demonstrated to rebuild. Run the Level 3 verification, "
        "commit .vaibify/l3_attestation.json, and publish a Zenodo "
        "version containing it; then click Verify now on the Zenodo "
        "row.",
    "envelope-not-in-zenodo-archive":
        "The reproduce script, manifest, dependency lock, environment "
        "snapshot or Dockerfile is not in the Zenodo archive, differs "
        "from the archived copy, or has not been compared against it. "
        "Zenodo versions are immutable, so publish a new deposit "
        "version containing the envelope (or declare the Zenodo "
        "record that already holds it), then click Verify now on the "
        "Zenodo row.",
    "reproduce-script-stale":
        "reproduce.sh, or the rerun assessor beside it "
        "(.vaibify/rerunAssessment.py), is not what vaibify would "
        "generate for this workflow now, nor what an earlier version "
        "vaibify still accepts would generate, so it predates the "
        "machinery it needs. A script written before the environment "
        "archive existed opens with a bare 'docker pull' and stops -- "
        "and for "
        "a locally built image no registry serves that digest, so a "
        "stranger's reproduction dies on its first line while your own "
        "Zenodo deposit holds the image it wanted. A script written "
        "before the assessed rerun compares bytes alone, so it does not "
        "run the checks the dashboard runs, and an assessor that was "
        "edited, or written under an older comparison policy, grades by "
        "rules this version of vaibify does not use. Regenerate "
        "reproduce.sh, then commit and publish it and its assessor.",
    "an-archive-is-a-sandbox-deposit":
        "An archive backing this project is a Zenodo SANDBOX deposit. "
        "The sandbox mints test DOIs, promises no preservation, and "
        "may be cleared at any time, so it cannot carry a Level 3 "
        "claim. Sandbox and production are separate systems and "
        "nothing transfers between them: use Make Permanent on the "
        "affected row to deposit again on zenodo.org and record the "
        "new DOI.",
    "image-not-archived":
        "The container image that produced these results is not in a "
        "permanent archive, or the deposit on record covers a "
        "different image or platform. A registry digest names bytes "
        "somebody else is storing; when the registry forgets them, "
        "reproduce.sh fails. Deposit the image from the Artifacts "
        "section of the Project block, or point at the deposit that "
        "already holds it.",
    S_L3_HOST_MODE_CRITERION:
        "Level 3 requires a containerized project: it is defined by a "
        "pinned image digest and an in-container rerun. This project "
        "runs directly on this machine. Create a containerized "
        "project to reach Level 3.",
    "dockerfile-not-pinned":
        "Pin every FROM line to '@sha256:...' in the Dockerfile.",
    "dependency-lock-missing":
        "requirements.lock with hash pins is missing or unhashed. "
        + S_LOCK_TOOL_INSTALL_HINT,
    "environment-snapshot-missing":
        "Capture the container image digest into "
        ".vaibify/environment.json.",
    "reproduce-script-missing":
        "Generate reproduce.sh and pin it, with the rerun assessor "
        "written beside it, in MANIFEST.sha256. A "
        "script already present fails this too when its commands "
        "still carry unresolved {token} references; regenerating it "
        "resolves them, and resolve-commands reports any that name "
        "no declared output.",
    "l3-attestation-stale":
        "Re-run the L3 verification to refresh the attestation.",
    "binaries-not-declared-or-waived":
        "Open 'Declare standalone binaries' and either waive or list "
        "each binary with sBinaryPath / sPurpose / sExpectedVersion.",
    "missing-from-manifest":
        "Run 'vaibify manifest refresh' so every declared output, "
        "script, and standard appears in MANIFEST.sha256.",
    "script-not-pinned":
        "Step script changed since manifest write — rerun the step "
        "or regenerate the manifest.",
    "nondeterminism-undeclared":
        "Seed every RNG explicitly or extend dictDeterminism to "
        "cover the offending step.",
    "binary-not-declared":
        "Step invokes an external binary missing from "
        "listDeclaredBinaries — open the binary-declaration modal.",
    "binary-not-captured":
        "Declared binary lacks an environment.json entry — click "
        "'Capture version + SHA' next to it.",
    "binary-drifted":
        "The binary on disk no longer matches the hash captured in "
        ".vaibify/environment.json — it was rebuilt or replaced after "
        "the outputs were produced. Re-run the step with the current "
        "binary and re-capture, or restore the published binary.",
}


def _fdictBuildL3WorkflowBlocker(sCriterion):
    """Build one workflow-scope L3 blocker entry."""
    return {
        "iLevel": 3,
        "iStepIndex": -1,
        "sStepLabel": "(workflow)",
        "sScope": "workflow",
        "sCriterion": sCriterion,
        "listOffendingFiles": [],
        "listOffendingUpstreamSteps": [],
        "sRemediationHint": _DICT_L3_REMEDIATION_HINTS.get(
            sCriterion, "",
        ),
    }


def _flistL3PerStepBlockers(dictWorkflow, filesRepo):
    """Return per-step L3 blockers, one dominant criterion per step."""
    listSteps = (dictWorkflow or {}).get("listSteps", []) or []
    dictContext = _fdictL3PerStepContext(
        dictWorkflow, filesRepo,
    )
    listBlockers = []
    for iStepIndex, dictStep in enumerate(listSteps):
        dictEntry = _fdictBuildL3StepBlocker(
            dictWorkflow, iStepIndex, dictStep, dictContext,
        )
        if dictEntry is not None:
            listBlockers.append(dictEntry)
    return listBlockers


def _fdictL3PerStepContext(dictWorkflow, filesRepo):
    """Pre-compute manifest + environment state shared across all steps.

    Every step script is hashed in ONE adapter batch
    (``dictScriptHashesOnDisk``) so the per-step drift check is a pure
    dict lookup rather than a per-file IO call.
    """
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    dictManifestHashes = _fdictReadManifestPathHashes(filesRepo)
    return {
        "dictManifestPathHashes": dictManifestHashes,
        "setManifestPaths": set(dictManifestHashes.keys()),
        # Carried on the context so the per-step collectors resolve
        # declared outputs exactly as the manifest writer wrote them.
        # Computed once per poll rather than per step.
        "dictTemplateValues": fdictWorkflowTemplateValues(dictWorkflow),
        "bArchiveTests": fbWorkflowArchivesTests(dictWorkflow or {}),
        "setNondeterministicSteps": _fsetNondeterministicSteps(
            dictWorkflow,
        ),
        "dictEnvironment": _fdictReadEnvironmentForL3(filesRepo),
        "dictScriptHashesOnDisk": filesRepo.fdictHashFiles(
            _flistAllStepScriptPaths(dictWorkflow),
        ),
        "listDeclaredBinaries": _flistDeclaredBinariesNormalized(
            dictWorkflow,
        ),
        "setDriftedBinaryPaths": _fsetDriftedBinaryPaths(
            dictWorkflow, filesRepo,
        ),
        "bWaiver": bool(
            (dictWorkflow or {}).get("bNoStandaloneBinaries", False),
        ),
    }


def _fsetDriftedBinaryPaths(dictWorkflow, filesRepo):
    """Return declared-binary paths whose live hash != the env snapshot.

    "Reproducible" (L3) means a third party rebuilding gets the same
    bytes, so the binary present must match the hash captured in
    ``environment.json``. This recomputes each declared binary's live
    hash (via the poll snapshot's pre-fetched batch, or a live adapter
    off the poll path) and compares. A binary with no captured hash is
    NOT reported here — ``binary-not-captured`` owns that gap; drift is
    only meaningful against a real captured hash. On a fresh clone this
    doubles as a build-reproducibility test: a rebuilt binary that does
    not match the published hash correctly drifts.
    """
    listPaths = flistWorkflowBinaryPaths(dictWorkflow)
    if not listPaths:
        return set()
    dictCaptured = _fdictCapturedBinaryHashes(filesRepo)
    if not dictCaptured:
        return set()
    try:
        dictLive = filesRepo.fdictHashAbsolutePaths(listPaths)
    except (OSError, ValueError) as error:
        fnReRaiseControlPlaneRefusal(error)
        return set()
    setDrifted = set()
    for sPath in listPaths:
        sCaptured = dictCaptured.get(sPath)
        sLive = dictLive.get(sPath)
        if sCaptured and sLive and sLive != sCaptured:
            setDrifted.add(sPath)
    return setDrifted


def _fdictCapturedBinaryHashes(filesRepo):
    """Return ``{sBinaryPath: sSha256}`` recorded in environment.json."""
    from .environmentSnapshot import (
        _flistResolveCapturedBinaries,
        fdictReadEnvironmentJson,
    )
    try:
        dictEnv = fdictReadEnvironmentJson(filesRepo) or {}
    except (OSError, ValueError) as error:
        fnReRaiseControlPlaneRefusal(error)
        return {}
    dictResult = {}
    for dictCapture in _flistResolveCapturedBinaries(dictEnv):
        if not isinstance(dictCapture, dict):
            continue
        sPath = dictCapture.get("sBinaryPath") or ""
        sSha = dictCapture.get("sSha256") or ""
        if sPath and sSha:
            dictResult[sPath] = sSha
    return dictResult


def _flistAllStepScriptPaths(dictWorkflow):
    """Return the deduplicated script paths across every workflow step."""
    from .manifestPaths import flistStepScriptRepoPaths
    setPaths = set()
    for dictStep in (dictWorkflow or {}).get("listSteps", []) or []:
        if isinstance(dictStep, dict):
            setPaths.update(flistStepScriptRepoPaths(dictStep))
    return sorted(sPath for sPath in setPaths if sPath)


def _fdictReadManifestPathHashes(filesRepo):
    """Return ``{sPath: sExpected}`` for every manifest entry, or {}."""
    try:
        listEntries = flistParseManifestLines(filesRepo)
    except (FileNotFoundError, OSError, ValueError) as error:
        fnReRaiseControlPlaneRefusal(error)
        return {}
    return {d["sPath"]: d["sExpected"] for d in listEntries}


def _fsetReadManifestPaths(filesRepo):
    """Return the set of paths declared in MANIFEST.sha256."""
    return set(_fdictReadManifestPathHashes(filesRepo).keys())


def _fsetNondeterministicSteps(dictWorkflow):
    """Return the set of 0-based step indices flagged for unseeded RNG."""
    from vaibify.gui.pipelineUtils import fbStepHasUnseededRandomnessWarning
    setIndices = set()
    listSteps = (dictWorkflow or {}).get("listSteps", []) or []
    for iIndex, dictStep in enumerate(listSteps):
        if not isinstance(dictStep, dict):
            continue
        if fbStepHasUnseededRandomnessWarning(dictStep):
            setIndices.add(iIndex)
    return setIndices


def _fdictReadEnvironmentForL3(filesRepo):
    """Return the parsed environment.json or an empty dict."""
    from .environmentSnapshot import fdictReadEnvironmentJson
    dictEnv = fdictReadEnvironmentJson(filesRepo)
    return dictEnv if isinstance(dictEnv, dict) else {}


def _flistDeclaredBinariesNormalized(dictWorkflow):
    """Return the declared-binaries list filtered to well-formed entries."""
    listRaw = (dictWorkflow or {}).get("listDeclaredBinaries") or []
    if not isinstance(listRaw, list):
        return []
    return [d for d in listRaw if _fbBinaryDeclarationEntryValid(d)]


def _fdictBuildL3StepBlocker(
    dictWorkflow, iStepIndex, dictStep, dictContext,
):
    """Return the dominant L3 blocker entry for one step, or None.

    Priority order: ``missing-from-manifest`` > ``script-not-pinned`` >
    ``nondeterminism-undeclared`` > ``binary-not-declared`` >
    ``binary-not-captured``. The first failing criterion wins so a
    single dashboard glyph has a deterministic source; the entry also
    carries ``listFailingCriteria`` (every failing criterion, in
    priority order) so the level-cell projection can count each unmet
    requirement instead of just the dominant one.
    """
    if not isinstance(dictStep, dict):
        return None
    listFailures = _flistL3StepFailures(
        iStepIndex, dictStep, dictContext,
    )
    if not listFailures:
        return None
    sCriterion, listOffenders = listFailures[0]
    dictEntry = _fdictBuildL3StepEntry(
        dictWorkflow, iStepIndex, sCriterion, listOffenders,
    )
    dictEntry["listFailingCriteria"] = [
        sFailing for sFailing, _ in listFailures
    ]
    return dictEntry


def _flistL3StepFailures(iStepIndex, dictStep, dictContext):
    """Return every failing ``(sCriterion, listOffendingFiles)`` pair.

    Evaluates EVERY criterion — no early return — in priority order,
    so callers see the complete failure set, not just the dominant one.
    """
    listFailures = []
    listMissing = _flistStepPathsMissingFromManifest(dictStep, dictContext)
    if listMissing:
        listFailures.append(("missing-from-manifest", listMissing))
    listDrifted = _flistStepScriptsDriftedFromManifest(
        dictStep, dictContext,
    )
    if listDrifted:
        listFailures.append(("script-not-pinned", listDrifted))
    if iStepIndex in dictContext["setNondeterministicSteps"]:
        listFailures.append(("nondeterminism-undeclared", []))
    listUndeclared = _flistUndeclaredBinaryInvocations(
        dictStep, dictContext,
    )
    if listUndeclared:
        listFailures.append(("binary-not-declared", listUndeclared))
    listUncaptured = _flistDeclaredBinariesNotCaptured(
        dictStep, dictContext,
    )
    if listUncaptured:
        listFailures.append(("binary-not-captured", listUncaptured))
    listDriftedBinaries = _flistStepDriftedBinaries(dictStep, dictContext)
    if listDriftedBinaries:
        listFailures.append(("binary-drifted", listDriftedBinaries))
    return listFailures


def _flistStepDriftedBinaries(dictStep, dictContext):
    """Return the step's depended-on binaries that drifted from the snapshot."""
    setDrifted = dictContext.get("setDriftedBinaryPaths") or set()
    if not setDrifted:
        return []
    listDepended = flistStepDependedBinaryPaths(
        dictStep, dictContext["listDeclaredBinaries"],
    )
    return [sPath for sPath in listDepended if sPath in setDrifted]


def _fdictBuildL3StepEntry(
    dictWorkflow, iStepIndex, sCriterion, listOffenders,
):
    """Build one per-step L3 blocker entry from criterion + offender list."""
    return {
        "iLevel": 3,
        "iStepIndex": iStepIndex,
        "sStepLabel": _fsLabelForStep(dictWorkflow, iStepIndex),
        "sScope": "step",
        "sCriterion": sCriterion,
        "listOffendingFiles": listOffenders,
        "listOffendingUpstreamSteps": [],
        "sRemediationHint": _DICT_L3_REMEDIATION_HINTS.get(
            sCriterion, "",
        ),
    }


def _flistStepDeclaredPaths(
    dictStep, dictTemplateValues, bArchiveTests=True,
):
    """Return repo-relative outputs + scripts + standards for a step.

    Standards follow the workflow's ``bArchiveTests`` opt-out exactly
    as the manifest writer does: a row must never demand what Regenerate
    will not write, or it can never clear.
    """
    from .manifestPaths import (
        flistStepDeclarationRepoPaths,
        flistStepScriptRepoPaths,
        flistStepStandardsRepoPaths,
    )
    listPaths = list(_flistStepOutputFiles(dictStep, dictTemplateValues))
    listPaths.extend(flistStepScriptRepoPaths(dictStep))
    if bArchiveTests:
        listPaths.extend(flistStepStandardsRepoPaths(dictStep))
    listPaths.extend(flistStepDeclarationRepoPaths(dictStep))
    return [sPath for sPath in listPaths if sPath]


def _flistStepPathsMissingFromManifest(dictStep, dictContext):
    """Return step-declared paths absent from MANIFEST.sha256."""
    setManifest = dictContext["setManifestPaths"]
    listMissing = []
    for sPath in _flistStepDeclaredPaths(
        dictStep, dictContext["dictTemplateValues"],
        dictContext.get("bArchiveTests", True),
    ):
        if sPath not in setManifest:
            listMissing.append(sPath)
    return listMissing


def _flistStepScriptsDriftedFromManifest(dictStep, dictContext):
    """Return step scripts whose on-disk hash differs from MANIFEST.sha256."""
    from .manifestPaths import flistStepScriptRepoPaths
    dictHashes = dictContext["dictManifestPathHashes"]
    dictOnDisk = dictContext.get("dictScriptHashesOnDisk") or {}
    listDrifted = []
    for sScriptPath in flistStepScriptRepoPaths(dictStep):
        sExpected = dictHashes.get(sScriptPath)
        if sExpected is None:
            continue
        if _fbScriptHashMatches(dictOnDisk, sScriptPath, sExpected):
            continue
        listDrifted.append(sScriptPath)
    return listDrifted


def _fbScriptHashMatches(dictOnDisk, sScriptPath, sExpected):
    """Return True iff the batched on-disk hash equals ``sExpected``.

    Pure dict lookup against the per-context batch; a missing or
    unhashable script (``sSha256`` of ``None``) counts as drifted so
    the blocker stays visible.
    """
    sActual = (dictOnDisk.get(sScriptPath) or {}).get("sSha256")
    return bool(sActual) and sActual == sExpected


def _flistStepCommandStrings(dictStep):
    """Return the concatenated data + plot command strings for a step."""
    listCommands = []
    for sKey in ("saDataCommands", "saPlotCommands"):
        for sCmd in dictStep.get(sKey, []) or []:
            if isinstance(sCmd, str) and sCmd:
                listCommands.append(sCmd)
    return listCommands


def _flistUndeclaredBinaryInvocations(dictStep, dictContext):
    """Return common-scientific-binary names invoked but not declared.

    Matches the basename or absolute path of each entry in
    :data:`TUPLE_COMMON_SCIENTIFIC_BINARIES` against the step's data
    and plot commands via a word-boundary regex. Suppresses any name
    whose absolute path is already in ``listDeclaredBinaries``.
    """
    setDeclaredBasenames = _fsetDeclaredBasenames(
        dictContext["listDeclaredBinaries"],
    )
    listCommands = _flistStepCommandStrings(dictStep)
    if not listCommands:
        return []
    listOffenders = []
    for sBinary in TUPLE_COMMON_SCIENTIFIC_BINARIES:
        if sBinary in setDeclaredBasenames:
            continue
        if _fbCommandsInvokeBinary(listCommands, sBinary):
            listOffenders.append(sBinary)
    return listOffenders


def _fsetDeclaredBasenames(listDeclared):
    """Return the set of basenames recorded in listDeclaredBinaries."""
    setBasenames = set()
    for dictEntry in listDeclared:
        sPath = dictEntry.get("sBinaryPath", "")
        if not sPath:
            continue
        setBasenames.add(Path(sPath).name)
    return setBasenames


def _fbCommandsInvokeBinary(listCommands, sBinary):
    """Return True iff ``sBinary`` appears as a word in any command.

    Match is case-sensitive: POSIX binary names on Linux/macOS are
    case-sensitive, and matching ``VPLANET`` against ``vplanet`` would
    produce false positives on case-preserving file systems.
    """
    import re as _re
    regexBinary = _re.compile(r"\b" + _re.escape(sBinary) + r"\b")
    for sCommand in listCommands:
        if regexBinary.search(sCommand):
            return True
    return False


def _flistDeclaredBinariesNotCaptured(dictStep, dictContext):
    """Return declared binary paths referenced by step but missing from env."""
    from .environmentSnapshot import fbBinaryCaptured
    listDeclared = dictContext["listDeclaredBinaries"]
    if not listDeclared:
        return []
    listCommands = _flistStepCommandStrings(dictStep)
    if not listCommands:
        return []
    dictEnv = dictContext["dictEnvironment"]
    listUncaptured = []
    for dictEntry in listDeclared:
        sPath = dictEntry.get("sBinaryPath") or ""
        if not _fbStepReferencesDeclaredBinary(listCommands, sPath):
            continue
        if not fbBinaryCaptured(dictEnv, sPath):
            listUncaptured.append(sPath)
    return listUncaptured


def _fbStepReferencesDeclaredBinary(listCommands, sBinaryPath):
    """Return True iff a step command mentions the binary (basename or path)."""
    if not sBinaryPath:
        return False
    sBasename = Path(sBinaryPath).name
    for sCommand in listCommands:
        if sBinaryPath in sCommand:
            return True
        if _fbCommandsInvokeBinary([sCommand], sBasename):
            return True
    return False


def flistWorkflowBinaryPaths(dictWorkflow):
    """Return every declared binary's absolute path for a workflow.

    The poll hashes this set in its single exec so the L3 drift check
    can compare the live binary against the environment snapshot. A
    workflow that declares no binaries yields ``[]`` — the poll then
    hashes nothing extra.
    """
    listPaths = []
    for dictEntry in _flistDeclaredBinariesNormalized(dictWorkflow):
        sPath = dictEntry.get("sBinaryPath") or ""
        if sPath:
            listPaths.append(sPath)
    return sorted(set(listPaths))


def flistStepDependedBinaryPaths(dictStep, listDeclaredBinaries):
    """Return the declared-binary paths a single step depends on.

    A step depends on a declared binary when EITHER its command
    strings invoke it (the historical command scan) OR its explicit
    ``saBinaryDependencies`` list names the binary by path or
    basename. The explicit list is the authority for IMPLICIT
    dependencies — e.g. a step whose command runs ``maxlev`` while
    ``maxlev`` invokes ``vplanet`` internally, which no command scan
    can surface. Shared by the L1 warning and the L3 drift criterion
    so both attribute the same binaries to the same steps.
    """
    if not isinstance(dictStep, dict):
        return []
    listCommands = _flistStepCommandStrings(dictStep)
    setDeclared = {
        (dictEntry.get("sBinaryPath") or "")
        for dictEntry in (listDeclaredBinaries or [])
    }
    setExplicit = {
        str(sItem) for sItem in
        (dictStep.get("saBinaryDependencies") or [])
        if isinstance(sItem, str) and sItem
    }
    listResult = []
    for sPath in setDeclared:
        if not sPath:
            continue
        if _fbStepReferencesDeclaredBinary(listCommands, sPath):
            listResult.append(sPath)
        elif sPath in setExplicit or Path(sPath).name in setExplicit:
            listResult.append(sPath)
    return sorted(set(listResult))


# ----------------------------------------------------------------------
# Per-step and workflow-scope level-state projection (independent levels).
#
# These functions are PURE projections of the already-computed blocker
# lists plus the step dicts — they never re-evaluate a gate or touch
# the repo. Each level cell is computed INDEPENDENTLY per level: a
# blocked lower level never propagates upward, so a step may honestly
# report L1 attained, L2 partial, and L3 attained-with-regression at
# the same time.
#
# Wire cell shape (one per step per level, and per workflow per level)::
#
#     {"sState": "not-started" | "none" | "partial"
#                | "attained" | "unknown" | "not-applicable",
#      "iSatisfied": int,   # requirements of that level currently met
#      "iTotal": int,       # requirements of that level applicable
#      "bRegression": bool} # high-water stamp exists but not attained
#
# ``not-started`` — the step has no activity at all (no run stats,
# every present test axis untested, never attested) AND none of its
# declared outputs exist on disk; all three of its cells read
# not-started. ``unassessed`` — the same total absence of recorded
# activity, but at least one declared output (``saOutputDataFiles`` /
# ``saPlotFiles``) exists on disk: material is present, assessment has
# not begun. The split keeps hours of compute performed outside the
# dashboard visible as progress without ever claiming verification —
# unassessed sits below ``none`` on the ladder because it asserts only
# existence, never quality. ``none`` — activity exists but zero
# requirements satisfied. ``partial`` — some but not all. ``attained``
# — all satisfied. ``unknown`` — ONLY for per-step L2 when the
# github/zenodo verify cache is stale: the per-step sync truth is
# unavailable and must never render as attained from a stale cache.
# ``not-applicable`` — ONLY for per-step L3 when no criterion has a
# domain on the step (no declared paths, scripts, binaries, or
# randomness flag): nothing to reproduce must never render as a
# vacuous attainment.
#
# NOTE the workflow header row is NOT an aggregate of the step rows.
# Its cells cover only the requirements that attach to the workflow
# as a whole (L1: project repo present; L2: sync-verify freshness +
# arXiv; L3: the envelope artifacts). The all-steps aggregate is the
# scalar ``fiProofLevel`` gate rendered by the PROOF chip. A workflow
# L1 check above red step rows is therefore a consistent display.
# ----------------------------------------------------------------------


_T_TIMING_BLOCKER_CRITERIA = (
    "upstream-modified", "outputs-modified", "script-stale",
    "attestation-stale",
)

# Row labels: _DICT_REQUIREMENT_LABELS in scriptStepRenderer.js.
_T_STEP_LEVEL3_CRITERIA = (
    "missing-from-manifest", "script-not-pinned",
    "nondeterminism-undeclared", "binary-not-declared",
    "binary-not-captured", "binary-drifted",
)

_T_WORKFLOW_LEVEL2_BASE_CRITERIA = (
    # Two ways ONE remote's published-copy check fails, and both
    # belong here (2026-08-30). Staleness was listed from the start;
    # divergence was not, so a project whose files demonstrably
    # DIFFERED from GitHub and Zenodo counted 4 of 4 and painted the
    # Project header cell attained while both Published-copies rows
    # correctly sat orange beside it. Reported by the researcher, and
    # the scalar gate (_fbComputeLevel2) was right throughout — only
    # this projection overstated, which is the more insidious half:
    # the chip said Level 1 while the row above it showed a check.
    #
    # Adding them cannot double-count a service. The builders are
    # exclusive by construction: _flistGithubLevel2Blockers returns
    # the STALE blocker and nothing else when the cache is stale, and
    # the divergence blockers otherwise. So at most one of each pair
    # can ever fire.
    "github-verify-stale", "zenodo-verify-stale",
    "not-in-github-mirror", "not-in-zenodo-deposit",
    # Being public and matching are SEPARATE requirements, as in the
    # paper's Level 2 table, so a private repository with a diverged
    # file is charged twice. Staleness still excludes every other
    # criterion for its service: an unknown record emits the stale
    # blocker alone.
    "github-repository-not-public", "zenodo-archive-not-public",
    # The AI-provenance declarations count here (2026-08-27 ruling):
    # they are independent project-level checks, so a green one earns
    # the header cell partial credit — without them a project whose
    # only gap was two stale verify caches read "none" (red) while
    # its AI rows sat green in the Project block.
    "ai-models-undeclared", "personal-layer-unanswered",
    # The environment-archive question, on the same footing: an
    # answered question is a met requirement, and a criterion the
    # gates emit but this tuple omits is invisible to the header
    # rather than merely uncounted.
    "image-archive-unanswered",
)

_T_WORKFLOW_LEVEL2_ARXIV_CRITERIA = (
    "arxiv-mismatch", "arxiv-version-stale",
)

# Counted only while an Overleaf project is bound (ruling F5), exactly
# as the gate reads them; unbound, the row is not applicable.
_T_WORKFLOW_LEVEL2_OVERLEAF_CRITERIA = (
    "overleaf-verify-stale", "not-in-overleaf",
)

# ``image-not-published`` is deliberately ABSENT, and so is every other
# registry criterion (ruled 2026-09-05): a container registry is a
# commercial convenience with no preservation commitment, like Overleaf
# and arXiv, so it gates nothing. The archive criterion at the end is
# the image's only rung. Whatever this tuple omits must also be omitted
# by _fdictL3WorkflowChecks -- a criterion the gates emit but this
# tuple omits is silently dropped from the header count, so the cell
# could paint a check above an orange row.
_T_WORKFLOW_LEVEL3_CRITERIA = (
    "dockerfile-not-pinned", "dependency-lock-missing",
    "environment-snapshot-missing", "reproduce-script-missing",
    "l3-attestation-stale", "binaries-not-declared-or-waived",
    "envelope-not-in-github-mirror", "envelope-not-in-zenodo-archive",
    "attestation-not-in-zenodo-archive", "image-not-archived",
    "an-archive-is-a-sandbox-deposit",
    "reproduce-script-stale",
)


def fdictComputeStepLevelStates(
    dictWorkflow, listLevel1Blockers,
    listLevel2Blockers, listLevel3Blockers,
    dictMaxMtimeByStep=None, dictUnknownFreshnessByStep=None,
):
    """Return ``{iStepIndex: {"s1": dictCell, "s2": ..., "s3": ...}}``.

    Each cell carries the independent-level wire shape documented in
    the section header above. Per-step requirement sets:

    * L1 — each PRESENT test axis green (``passed`` /
      ``passed-from-marker`` / ``unnecessary``), user attestation
      (``sUser`` is ``passed``), and timing clean (no
      upstream-modified / outputs-modified / script-stale /
      attestation-stale signal).
      A green axis whose marker digests the poll could not compare
      with the files (``dictUnknownFreshnessByStep``) is unknown, so
      the cell cannot read attained.
    * L2 — github mirror match, zenodo deposit match, and (when the
      workflow has an Overleaf binding and the step declares plots)
      figure frozen. A stale verify cache makes the cell ``unknown``.
    * L3 — the APPLICABLE per-step criteria from
      :data:`_T_STEP_LEVEL3_CRITERIA`, one requirement each; a step
      to which none applies reads ``not-applicable``.

    ``bRegression`` reads the step's ``dictLevelHighWater`` stamps:
    True when the level was attained before but is not attained now.
    A workflow with no project repo zeroes L2/L3 satisfaction — sync
    and manifest truth cannot exist without a repo.

    ``dictMaxMtimeByStep`` is the poll's ``{sStepIndex: sMaxMtime}``
    over each step's declared outputs — an entry exists only when at
    least one declared output is on disk. It discriminates
    ``unassessed`` (material present) from ``not-started`` (nothing
    yet) for steps with no recorded activity; callers without a poll
    snapshot may omit it, collapsing the split to ``not-started``.
    """
    dictContext = _fdictStepProjectionContext(
        dictWorkflow, listLevel1Blockers,
        listLevel2Blockers, listLevel3Blockers,
    )
    dictContext["setStepsWithOutputsOnDisk"] = {
        int(sIndex) for sIndex in (dictMaxMtimeByStep or {})
        if str(sIndex).isdigit()
    }
    dictContext["dictUnknownFreshnessByStep"] = dict(
        dictUnknownFreshnessByStep or {},
    )
    dictResult = {}
    listSteps = (dictWorkflow or {}).get("listSteps", []) or []
    for iStepIndex, dictStep in enumerate(listSteps):
        dictResult[iStepIndex] = _fdictOneStepLevelCells(
            iStepIndex, dictStep, dictContext,
        )
    return dictResult


def _fdictStepProjectionContext(
    dictWorkflow, listLevel1Blockers,
    listLevel2Blockers, listLevel3Blockers,
):
    """Pre-compute the shared lookups the per-step cell builders read."""
    dictContext = _fdictBuildPerLevelCriteriaLookups(
        listLevel1Blockers, listLevel2Blockers, listLevel3Blockers,
    )
    dictContext["bGithubCacheStale"] = _fbAnyWorkflowCriterion(
        listLevel2Blockers, "github-verify-stale",
    )
    # A withheld comparison compared nothing, so a step's Zenodo cell is
    # as unknowable as under a stale cache; every archive known not to
    # be public is a withheld one.
    dictContext["bZenodoCacheStale"] = _fbAnyWorkflowCriterion(
        listLevel2Blockers, "zenodo-verify-stale",
    ) or _fbAnyWorkflowCriterion(
        listLevel2Blockers, "zenodo-archive-not-public",
    )
    dictContext["bHostMode"] = _fbAnyWorkflowCriterion(
        listLevel3Blockers, S_L3_HOST_MODE_CRITERION,
    )
    dictContext["bOverleafBound"] = fbWorkflowHasOverleafBinding(
        dictWorkflow,
    )
    dictContext["bHasRepo"] = fbWorkflowHasProjectRepo(
        (dictWorkflow or {}).get("sProjectRepoPath") or "",
    )
    dictContext["listDeclaredBinaries"] = (
        _flistDeclaredBinariesNormalized(dictWorkflow)
    )
    # The SECOND context that per-step readers consult (the first is
    # _fdictL3PerStepContext). Both must carry this, because a step's
    # declared outputs have to be spelled the way the manifest writer
    # spelled them no matter which context the reader was handed.
    dictContext["dictTemplateValues"] = fdictWorkflowTemplateValues(
        dictWorkflow,
    )
    dictContext["bArchiveTests"] = fbWorkflowArchivesTests(
        dictWorkflow or {},
    )
    return dictContext


def _fdictBuildPerLevelCriteriaLookups(
    listLevel1Blockers, listLevel2Blockers, listLevel3Blockers,
):
    """Index each level's per-step blocker criteria by step index."""
    return {
        "dictLevel1CriteriaByStep": _fdictLevel1CriteriaByStep(
            listLevel1Blockers,
        ),
        "dictLevel2CriteriaByStep": _fdictCriteriaByStep(
            listLevel2Blockers,
        ),
        "dictLevel3FailingByStep": _fdictLevel3FailingCriteriaByStep(
            listLevel3Blockers,
        ),
    }


def _fdictLevel3FailingCriteriaByStep(listLevel3Blockers):
    """Index each step's FULL failing-criteria set from its L3 entry.

    Reads ``listFailingCriteria`` (every failing criterion, not just
    the dominant glyph source); falls back to the dominant
    ``sCriterion`` for entries minted before that field existed, e.g.
    a warm blocker cache.
    """
    dictResult = {}
    for dictEntry in listLevel3Blockers or []:
        iStepIndex = dictEntry.get("iStepIndex", -1)
        if not (isinstance(iStepIndex, int) and iStepIndex >= 0):
            continue
        listFailing = dictEntry.get("listFailingCriteria") or [
            dictEntry.get("sCriterion"),
        ]
        dictResult.setdefault(iStepIndex, set()).update(
            sCriterion for sCriterion in listFailing if sCriterion
        )
    return dictResult


def _fdictLevel1CriteriaByStep(listLevel1Blockers):
    """Index each step's L1 criteria, plus its carried dependency state.

    The dependency state rides on whichever blocker dominates the step
    (``sDependencyState``), and is added here as its own criterion so
    the dependency requirement reads the same verdict as the gate.
    """
    dictResult = _fdictCriteriaByStep(listLevel1Blockers)
    for dictEntry in listLevel1Blockers or []:
        iStepIndex = dictEntry.get("iStepIndex", -1)
        if not (isinstance(iStepIndex, int) and iStepIndex >= 0):
            continue
        for sPseudo in (
                _DICT_DEPENDENCY_PSEUDO_CRITERIA.get(
                    dictEntry.get("sDependencyState")),
                dictEntry.get("sUpstreamLevelOneCriterion")):
            if sPseudo:
                dictResult.setdefault(iStepIndex, set()).add(sPseudo)
    return dictResult


def _fdictCriteriaByStep(listBlockers):
    """Return ``{iStepIndex: set(sCriterion)}`` for per-step entries.

    Workflow-scope entries (``iStepIndex`` of -1, or absent, treated
    the same defensively) are excluded.
    """
    dictResult = {}
    for dictEntry in listBlockers or []:
        iStepIndex = dictEntry.get("iStepIndex", -1)
        if isinstance(iStepIndex, int) and iStepIndex >= 0:
            dictResult.setdefault(iStepIndex, set()).add(
                dictEntry.get("sCriterion"),
            )
    return dictResult


def _fbAnyWorkflowCriterion(listBlockers, sCriterion):
    """Return True iff any blocker entry carries ``sCriterion``."""
    for dictEntry in listBlockers or []:
        if dictEntry.get("sCriterion") == sCriterion:
            return True
    return False


def _fdictOneStepLevelCells(iStepIndex, dictStep, dictContext):
    """Return the three INDEPENDENT level cells for one step.

    Each cell also carries ``listRequirements`` — the per-criterion
    breakdown (``{"sName", "bMet"}``, with ``bMet`` None when a stale
    verify cache makes the answer unknowable). The counts are DERIVED
    from that list, so the cell state and the requirement rows the
    Step Viewer renders can never disagree.
    """
    sInactivityState = _fsStepInactivityState(
        iStepIndex, dictStep, dictContext,
    )
    dictHighWater = _fdictGetStepLevelHighWater(dictStep)
    dictListsByLevel = _fdictStepLevelRequirementLists(
        iStepIndex, dictStep, dictContext,
    )
    dictResult = {}
    for sLevel in ("1", "2", "3"):
        listRequirements = dictListsByLevel[sLevel]
        iSatisfied, iTotal, bUnknown = _ftCountsFromRequirementList(
            listRequirements,
        )
        dictCell = _fdictBuildLevelCell(
            iSatisfied, iTotal, sInactivityState, bUnknown,
            sLevel in dictHighWater,
        )
        dictCell["listRequirements"] = [
            {"sName": sName, "bMet": bMet}
            for sName, bMet in listRequirements
        ]
        dictResult["s" + sLevel] = dictCell
    return dictResult


def _ftCountsFromRequirementList(listRequirements):
    """Return ``(iSatisfied, iTotal, bUnknown)`` over a breakdown list."""
    iSatisfied = sum(
        1 for _sName, bMet in listRequirements if bMet is True
    )
    bUnknown = any(bMet is None for _sName, bMet in listRequirements)
    return (iSatisfied, len(listRequirements), bUnknown)


def _fsStepInactivityState(iStepIndex, dictStep, dictContext):
    """Return the step's inactivity override, or None when active.

    ``not-started`` — no recorded activity and no declared output on
    disk. ``unassessed`` — no recorded activity but material present:
    the step's declared outputs exist, so work was performed outside
    the dashboard (or before state tracking); assessment has not
    begun. Any recorded activity returns None and the count-derived
    states take over.
    """
    if not _fbStepHasNoActivity(dictStep):
        return None
    setOnDisk = dictContext.get("setStepsWithOutputsOnDisk") or set()
    if iStepIndex in setOnDisk:
        return "unassessed"
    return "not-started"


def _fdictGetStepLevelHighWater(dictStep):
    """Return the step's first-attainment stamps; corrupt steps have none."""
    if isinstance(dictStep, dict):
        return dictStep.get("dictLevelHighWater") or {}
    return {}


def _fdictStepLevelRequirementLists(iStepIndex, dictStep, dictContext):
    """Return ``{sLevel: [(sName, bMet)]}`` — one step's full breakdown.

    ``bMet`` is True/False, or None when a stale verify cache makes
    the criterion unknowable. This list is the single source both the
    cell counts and the Step Viewer's requirement rows derive from.
    """
    return {
        "1": _flistStepLevel1Requirements(
            dictStep,
            dictContext["dictLevel1CriteriaByStep"].get(
                iStepIndex, set()),
            dictContext["dictUnknownFreshnessByStep"].get(iStepIndex),
        ),
        "2": _flistStepLevel2Requirements(
            dictStep,
            dictContext["dictLevel2CriteriaByStep"].get(
                iStepIndex, set()),
            dictContext,
        ),
        "3": _flistStepLevel3Requirements(
            dictStep,
            dictContext["dictLevel3FailingByStep"].get(
                iStepIndex, set()),
            dictContext,
        ),
    }


def _fbStepHasNoActivity(dictStep):
    """Return True iff the step has never run, tested, or been attested.

    The not-started discriminator: no run stats, every present test
    axis still ``untested``, ``sUser`` never moved off ``untested``,
    and no attestation timestamp. A corrupt (non-dict) step entry has
    no readable activity and reads as not-started.
    """
    if not isinstance(dictStep, dict):
        return True
    if dictStep.get("dictRunStats"):
        return False
    dictV = dictStep.get("dictVerification") or {}
    if not isinstance(dictV, dict):
        dictV = {}
    if dictV.get("sLastUserUpdate"):
        return False
    if dictV.get("sUser") not in (None, "untested"):
        return False
    for sAxisKey in _T_TEST_VERIF_KEYS:
        if sAxisKey in dictV and dictV[sAxisKey] != "untested":
            return False
    return True


def _ftCountGreenAxes(dictStep):
    """Return ``(iGreen, iPresent)`` over the step's test requirements."""
    listRequirements = _flistStepTestAxisRequirements(dictStep, False)
    iGreen = sum(1 for _sAxisKey, bMet in listRequirements if bMet is True)
    return (iGreen, len(listRequirements))


def _flistStepTestAxisRequirements(dictStep, bFreshnessUnchecked):
    """Return ``[(sAxisKey, bMet)]`` over the step's test requirements.

    The aggregate, when the step records one or declares any test
    command, and one entry per category. The aggregate of a step with
    a command is listed whether or not its field exists: the blocker
    list demanded a recorded pass of it while a cell that skipped the
    missing field read attained. A category that has tests, a stated
    reason or no answer
    is listed whether or not the verification holds a field for it: a
    missing field once left the category unasked. A category of a step
    that need not answer is listed only when its field is present.

    A recorded pass whose digests could not be compared with the files
    is neither met nor unmet: ``bMet`` is None, which counts in the
    total and never as satisfied, exactly as an unverifiable remote
    does at L2. Anything else stays as it reads however the freshness
    check went: a reason was never a test result.
    """
    dictV = {}
    if isinstance(dictStep, dict):
        dictV = dictStep.get("dictVerification") or {}
    if not isinstance(dictV, dict):
        return []
    listRequirements = []
    if "sUnitTest" in dictV or fbStepHasTestCommands(dictStep):
        bGreen = fbUnitTestAggregateGreen(dictStep)
        bUnchecked = bFreshnessUnchecked and bGreen and (
            fbStepHasTestCommands(dictStep))
        listRequirements.append(("sUnitTest", None if bUnchecked else bGreen))
    for _sCategory, sTestsKey, sAxisKey in T_TEST_CATEGORIES:
        sAnswer = fsTestCategoryAnswer(dictStep, sTestsKey)
        if sAnswer == S_ANSWER_NOT_REQUIRED and sAxisKey not in dictV:
            continue
        bMet = fbTestCategoryAnswerMet(dictStep, sTestsKey, sAxisKey)
        bUnchecked = bFreshnessUnchecked and bMet and (
            sAnswer == S_ANSWER_TESTED)
        listRequirements.append((sAxisKey, None if bUnchecked else bMet))
    return listRequirements


def _flistStepLevel1Requirements(
    dictStep, setCriteria, listUncheckedFreshnessFiles=None,
):
    """Return ``[(sName, bMet)]`` over the step's L1 requirements.

    Requirements: the test aggregate and one per test category that
    has tests, a stated reason or no answer
    (``_flistStepTestAxisRequirements``), plus user attestation,
    plus timing cleanliness, plus an explicit input-data declaration
    (files listed in ``saInputDataFiles`` or the ``bNoInputData``
    flag). The declaration requirement is read directly from the
    step, not from ``setCriteria``, so the dominant-blocker masking
    (which ranks ``input-data-undeclared`` above the timing
    criteria) cannot hide it. An ai-declaration step has NO L1
    requirements (an empty list renders not-applicable): the
    declaration is a publication artifact, so its sign-off is a
    Level 2 requirement.

    ``listUncheckedFreshnessFiles`` is the poll's verdict for this
    step, read DIRECTLY for the same reason: a step that is also
    ``script-stale`` carries only that dominant blocker, and its test
    rows must still say they could not be checked. Each green test
    axis then reads unknown (``bMet`` None).
    """
    if fbStepIsAiDeclaration(dictStep):
        return []
    listRequirements = _flistStepTestAxisRequirements(
        dictStep, bool(listUncheckedFreshnessFiles),
    )
    listRequirements.append(
        ("user-attestation", fbStepUserApproved(dictStep)))
    listRequirements.append(
        ("timing-clean",
         _fbStepTimingRequirementMet(dictStep, setCriteria)))
    listRequirements.append(
        ("input-data-declared",
         not _fbStepInputDataUndeclared(dictStep)))
    if "dependency-unreconciled" in setCriteria:
        listRequirements.append(("dependencies-reconciled", False))
    elif "dependency-scan-not-current" in setCriteria:
        # Unknown: counted in the total, never as satisfied.
        listRequirements.append(("dependencies-reconciled", None))
    # Counted only while it fails, so a step whose upstream steps hold
    # Level 1 keeps the totals it had.
    if S_UPSTREAM_BELOW_LEVEL_ONE_CRITERION in setCriteria:
        listRequirements.append((S_UPSTREAM_REQUIREMENT, False))
    elif S_UPSTREAM_LEVEL_ONE_UNKNOWN_CRITERION in setCriteria:
        listRequirements.append((S_UPSTREAM_REQUIREMENT, None))
    return listRequirements


def _ftStepLevel1Counts(dictStep, setCriteria):
    """Return ``(iSatisfied, iTotal)`` over the step's L1 requirements."""
    listRequirements = _flistStepLevel1Requirements(
        dictStep, setCriteria,
    )
    iSatisfied, iTotal, _bUnknown = _ftCountsFromRequirementList(
        listRequirements,
    )
    return (iSatisfied, iTotal)


def _fbStepTimingRequirementMet(dictStep, setCriteria):
    """Return True iff no timestamp-out-of-order signal hits the step.

    Combines the step-local timing flags (``bUpstreamModified``,
    ``listModifiedFiles``, attestation gone ``stale``) with the
    blocker-only criteria (``script-stale`` needs the poll's script
    status; the dominant-blocker masking cannot hide it because
    every masking criterion is itself a timing criterion).
    """
    if not fbStepTimingClean(dictStep):
        return False
    if set(setCriteria) & set(_T_TIMING_BLOCKER_CRITERIA):
        return False
    return not _fbAttestationStaleOnStep(dictStep)


def _fbAttestationStaleOnStep(dictStep):
    """Return True iff the researcher attested but outputs changed since."""
    if not isinstance(dictStep, dict):
        return False
    dictV = dictStep.get("dictVerification") or {}
    if not isinstance(dictV, dict):
        return False
    return (
        dictV.get("sUser") == "stale"
        and dictV.get("sLastUserUpdate") is not None
    )


def _flistStepLevel2Requirements(dictStep, setCriteria, dictContext):
    """Return ``[(sName, bMet)]`` for one step's L2 requirements.

    Applicable criteria: github mirror match, zenodo deposit match,
    and figure frozen when the workflow has an Overleaf binding and
    the step declares plot files. A stale verify cache makes the
    matching criterion unknowable — ``bMet`` is None, which counts
    in the total but never as satisfied. A missing project repo
    zeroes satisfaction — there is no sync truth to satisfy.
    """
    if not dictContext["bHasRepo"]:
        return [("github-mirror", False), ("zenodo-deposit", False)]
    listRequirements = [
        ("github-mirror",
         None if dictContext["bGithubCacheStale"]
         else "not-in-github-mirror" not in setCriteria),
        ("zenodo-deposit",
         None if dictContext["bZenodoCacheStale"]
         else "not-in-zenodo-deposit" not in setCriteria),
    ]
    if _fbFigureFreezeApplicable(dictStep, dictContext):
        listRequirements.append(
            ("figure-frozen",
             "figure-not-frozen" not in setCriteria))
    if S_BASENAME_COLLISION_CRITERION in setCriteria:
        # Counted only while it fails, so a project with unique names
        # keeps the totals it had; the cell still drops with the row.
        listRequirements.append(("unique-basenames", False))
    if fbStepIsAiDeclaration(dictStep):
        # The declaration's researcher sign-off is a Level 2
        # requirement (its L1 cell reads not-applicable). A sign-off
        # whose freshness could not be checked is UNKNOWN (None), not
        # failed and not met -- the cell and the row agree on it.
        listRequirements.append(
            ("ai-declaration-attested",
             None if "ai-declaration-uncheckable" in setCriteria
             else not ({"ai-declaration-unattested",
                        "ai-declaration-stale"} & setCriteria)))
    return listRequirements


def _ftStepLevel2Counts(dictStep, setCriteria, dictContext):
    """Return ``(iSatisfied, iTotal, bUnknown)`` for one step's L2 cell."""
    return _ftCountsFromRequirementList(
        _flistStepLevel2Requirements(dictStep, setCriteria, dictContext),
    )


def _fbFigureFreezeApplicable(dictStep, dictContext):
    """Return True iff ``figure-not-frozen`` applies to this step."""
    if not dictContext["bOverleafBound"]:
        return False
    if not isinstance(dictStep, dict):
        return False
    for sPath in dictStep.get("saPlotFiles", []) or []:
        if isinstance(sPath, str) and sPath:
            return True
    return False


def _flistStepLevel3Requirements(dictStep, setFailing, dictContext):
    """Return ``[(sName, bMet)]`` over the APPLICABLE L3 criteria.

    Only criteria whose domain is non-empty on this step appear
    (unioned with the blocker-reported failures, defensively), so a
    step failing every applicable criterion reads zero satisfied —
    never a flattering near-complete count — and a step with nothing
    to reproduce yields an empty list, which the cell builder renders
    as ``not-applicable`` rather than a vacuous attainment. A missing
    project repo zeroes satisfaction over the full criteria tuple.
    Entries follow the canonical tuple order so the Step Viewer's
    rows are stable across polls.
    """
    if not dictContext["bHasRepo"] or dictContext.get("bHostMode"):
        return [
            (sCriterion, False)
            for sCriterion in _T_STEP_LEVEL3_CRITERIA
        ]
    setApplicable = _fsetStepApplicableLevel3Criteria(
        dictStep, dictContext["listDeclaredBinaries"],
        dictContext["dictTemplateValues"],
        dictContext.get("bArchiveTests", True),
    )
    setApplicable |= set(setFailing) & set(_T_STEP_LEVEL3_CRITERIA)
    return [
        (sCriterion, sCriterion not in setFailing)
        for sCriterion in _T_STEP_LEVEL3_CRITERIA
        if sCriterion in setApplicable
    ]


def _ftStepLevel3Counts(dictStep, setFailing, dictContext):
    """Return ``(iSatisfied, iTotal)`` over the APPLICABLE L3 criteria."""
    listRequirements = _flistStepLevel3Requirements(
        dictStep, setFailing, dictContext,
    )
    iSatisfied, iTotal, _bUnknown = _ftCountsFromRequirementList(
        listRequirements,
    )
    return (iSatisfied, iTotal)


def _fsetStepApplicableLevel3Criteria(
    dictStep, listDeclaredBinaries, dictTemplateValues,
    bArchiveTests=True,
):
    """Return the L3 criteria with a non-empty domain on this step.

    A criterion applies only when the step owns something it can fail
    on: declared paths for the manifest, scripts for pinning, an
    unseeded-randomness flag for determinism, and binary invocations
    for declaration + capture + drift. Interactive or attestation-only
    steps typically return an empty set. ``binary-drifted`` applies to
    any step that depends on a declared binary — including an IMPLICIT
    dependency named only in ``saBinaryDependencies`` (e.g.
    maxlev->vplanet), which the command scan cannot see.
    """
    from vaibify.gui.pipelineUtils import fbStepHasUnseededRandomnessWarning
    from .manifestPaths import flistStepScriptRepoPaths
    if not isinstance(dictStep, dict):
        return set()
    setApplicable = set()
    if _flistStepDeclaredPaths(
        dictStep, dictTemplateValues, bArchiveTests,
    ):
        setApplicable.add("missing-from-manifest")
    if flistStepScriptRepoPaths(dictStep):
        setApplicable.add("script-not-pinned")
    if fbStepHasUnseededRandomnessWarning(dictStep):
        setApplicable.add("nondeterminism-undeclared")
    listCommands = _flistStepCommandStrings(dictStep)
    if _fbStepInvokesAnyKnownBinary(listCommands, listDeclaredBinaries):
        setApplicable.add("binary-not-declared")
    if _fbStepReferencesAnyDeclaredBinary(
        listCommands, listDeclaredBinaries,
    ):
        setApplicable.add("binary-not-captured")
    if flistStepDependedBinaryPaths(dictStep, listDeclaredBinaries):
        setApplicable.add("binary-drifted")
    return setApplicable


def _fbStepInvokesAnyKnownBinary(listCommands, listDeclaredBinaries):
    """Return True iff a command invokes any recognizable binary."""
    if not listCommands:
        return False
    setNames = set(TUPLE_COMMON_SCIENTIFIC_BINARIES)
    setNames |= _fsetDeclaredBasenames(listDeclaredBinaries)
    return any(
        _fbCommandsInvokeBinary(listCommands, sName)
        for sName in setNames
    )


def _fbStepReferencesAnyDeclaredBinary(listCommands, listDeclaredBinaries):
    """Return True iff a command references any declared binary."""
    if not listCommands:
        return False
    return any(
        _fbStepReferencesDeclaredBinary(
            listCommands, dictEntry.get("sBinaryPath") or "",
        )
        for dictEntry in listDeclaredBinaries
    )


def _fdictBuildLevelCell(
    iSatisfied, iTotal, sInactivityState, bUnknown, bStamped,
):
    """Return one wire cell with state, counts, and regression flag.

    State precedence: ``not-applicable`` (no requirement at this level)
    > the inactivity override (``not-started`` / ``unassessed``) >
    ``attained`` > ``partial`` > ``unknown`` > ``none``. ``bRegression``
    is True when the level holds
    a high-water stamp (the add-only ratchet recorded a first
    attainment) but the current state is not ``attained``; a
    ``not-applicable`` cell never regresses — there is no requirement
    to fall behind on (a stray stamp from the era when such cells read
    as vacuously attained stays inert).
    """
    sState = _fsLevelCellState(
        iSatisfied, iTotal, sInactivityState, bUnknown,
    )
    return {
        "sState": sState,
        "iSatisfied": int(iSatisfied),
        "iTotal": int(iTotal),
        "bRegression": bool(
            bStamped and sState not in ("attained", "not-applicable")
        ),
    }


def _fsLevelCellState(iSatisfied, iTotal, sInactivityState, bUnknown):
    """Map counts plus the override flags onto the seven-state wire.

    ``iTotal`` of 0 means no requirement applies at this level for
    this scope: per-step L3 on a step with nothing to reproduce, and
    per-step L1 on an ai-declaration step (whose sign-off is a Level
    2 requirement). It renders as ``not-applicable`` whatever the
    step's activity, and it is checked FIRST (2026-11-04): a never-run
    declaration step used to read ``not-started`` at Level 1, which
    the Steps banner counts as blocking, so two attained steps and one
    never-run declaration summarized to partial after the project had
    reached Level 1. ``sInactivityState`` (``not-started`` /
    ``unassessed`` / None) is the no-recorded-activity override for
    every level that HAS requirements: a step that was never assessed
    must not render a count-derived judgment, and ``not-applicable``
    is not one. An empty requirement set never reads as a vacuous
    attainment either way.

    ``bUnknown`` ranks BELOW ``partial`` (2026-08-25 ruling). It used
    to short-circuit ahead of the counts, so a single unknowable
    requirement erased every requirement that was positively
    satisfied — a researcher whose GitHub mirror verified and whose
    Zenodo deposit had never been verified saw "?" rather than the
    partial credit they had earned. That short-circuit was never what
    kept an unknown cell out of ``attained``: ``iSatisfied`` counts
    only ``bMet is True``, so any unknown requirement already forces
    ``iSatisfied < iTotal``. It only ever converted ``partial`` (or
    ``none``) into ``unknown``. ``unknown`` therefore now means what
    it says — nothing is known to be satisfied and something is
    unknowable — and ``none`` stays reserved for a positive
    all-failed reading rather than for ignorance.
    """
    if iTotal == 0:
        return "not-applicable"
    if sInactivityState:
        return sInactivityState
    if iSatisfied >= iTotal and not bUnknown:
        return "attained"
    if iSatisfied > 0:
        return "partial"
    if bUnknown:
        return "unknown"
    return "none"


def fiStepProofLevel(dictStepStates):
    """Return the highest contiguous attained level (0-3) for one step.

    Contiguity matters: an attained L3 above a partial L2 is level 1
    — a gap in the ladder caps the climb at the rung below it, even
    though the cells themselves are computed independently. A
    ``not-applicable`` rung counts as satisfied: a step with no
    requirements at a level cannot be blocked by it.
    """
    iLevel = 0
    for iCandidate in (1, 2, 3):
        dictCell = (dictStepStates or {}).get(f"s{iCandidate}")
        if not isinstance(dictCell, dict):
            break
        if dictCell.get("sState") not in ("attained", "not-applicable"):
            break
        iLevel = iCandidate
    return iLevel


def fiLowestNonAttainedLevel(dictStepStates):
    """Return the lowest level (1-3) whose cell is not attained, or 4.

    4 means every level is attained — there is no warning anchor.
    """
    return fiStepProofLevel(dictStepStates) + 1


_S_BINARY_STALE_WARNING_HINT = (
    "A binary this step depends on was modified after the step's "
    "outputs were produced — re-run the step to confirm the results "
    "still hold"
)


def fdictBinaryStaleByStep(
    dictWorkflow, dictBinaryMtimes, dictMaxMtimeByStep,
):
    """Return ``{iStepIndex: bool}`` — a depended binary is newer than
    the step's own outputs.

    A NON-gating Level 1 signal feeding the regression-column warning.
    ``dictBinaryMtimes`` is the poll's absolute-path→mtime map (declared
    binaries live outside the repo, so their keys are absolute);
    ``dictMaxMtimeByStep`` is the per-step newest OUTPUT mtime
    (string-keyed by step index). Mtime only — the authoritative hash
    comparison is the L3 ``binary-drifted`` criterion.
    """
    listDeclared = _flistDeclaredBinariesNormalized(dictWorkflow)
    dictMtimes = dictBinaryMtimes or {}
    dictMaxByStep = dictMaxMtimeByStep or {}
    dictResult = {}
    listSteps = (dictWorkflow or {}).get("listSteps", []) or []
    for iStepIndex, dictStep in enumerate(listSteps):
        dictResult[iStepIndex] = _fbStepBinaryNewerThanOutputs(
            dictStep, listDeclared, dictMtimes,
            dictMaxByStep.get(str(iStepIndex)),
        )
    return dictResult


def _fbStepBinaryNewerThanOutputs(
    dictStep, listDeclared, dictBinaryMtimes, sOutputMtime,
):
    """Return True iff a depended binary's mtime exceeds the step's
    newest output mtime.

    No outputs yet (``sOutputMtime`` is None) → not stale: there is
    nothing produced to be out of date against. A binary absent from
    the mtime map (never built, or the poll could not stat it) is
    skipped rather than treated as stale.
    """
    if not isinstance(dictStep, dict) or sOutputMtime is None:
        return False
    try:
        iOutputMtime = int(sOutputMtime)
    except (TypeError, ValueError):
        return False
    for sPath in flistStepDependedBinaryPaths(dictStep, listDeclared):
        sBinMtime = dictBinaryMtimes.get(sPath)
        if sBinMtime is None:
            continue
        try:
            if int(sBinMtime) > iOutputMtime:
                return True
        except (TypeError, ValueError):
            continue
    return False


def fdictComputeStepLevelWarnings(
    dictWorkflow, dictStepStates, listLevel1Blockers,
    dictBinaryStaleByStep=None,
):
    """Return ``{iStepIndex: dictWarning}`` for the regression column.

    Per-step wire shape::

        {"iLowestNonAttainedLevel": 1-4,
         "iWarningLevel": int or None,
         "sWarningSeverity": "red" | "orange" | None,
         "sWarningHint": str}

    A gate-level warning fires when, AT the lowest non-attained level,
    the cell carries ``bRegression`` or — level 1 only — a
    timestamp-out-of-order blocker (upstream-modified / outputs-modified /
    script-stale / attestation-stale) applies. A regression strictly above the lowest
    non-attained level emits no warning: the researcher's next action
    lives at the lower rung. Severity is ``red`` when the cause
    includes failed tests at that level, ``orange`` for pure
    staleness or regression.

    ``dictBinaryStaleByStep`` (``{iStepIndex: bool}``) adds a NON-gating
    orange Level 1 warning for a step whose depended binary is newer
    than its outputs — surfaced only when no gate-level warning already
    speaks for the step. It never drops the L1 gate (mtime cannot prove
    drift; the L3 ``binary-drifted`` hash check is the authority).
    """
    dictCriteriaByStep = _fdictCriteriaByStep(listLevel1Blockers)
    dictBinaryStale = dictBinaryStaleByStep or {}
    dictResult = {}
    listSteps = (dictWorkflow or {}).get("listSteps", []) or []
    for iStepIndex, dictStep in enumerate(listSteps):
        dictResult[iStepIndex] = _fdictOneStepWarning(
            dictStep,
            (dictStepStates or {}).get(iStepIndex) or {},
            dictCriteriaByStep.get(iStepIndex, set()),
            bool(dictBinaryStale.get(iStepIndex)),
        )
    return dictResult


def _fdictOneStepWarning(
    dictStep, dictStates, setLevel1Criteria, bBinaryStale=False,
):
    """Return one step's consolidated warning dict (or the no-warning shape).

    The gate-level warning (regression / timing at the lowest
    non-attained level) takes precedence. When the gate levels are
    clean, a depended binary newer than the step's outputs raises a
    NON-gating orange Level 1 warning. It is suppressed once every
    level is attained (``iLowest > 3``): an attained L3 means the hash
    already matched, so a newer mtime would be a false alarm.
    """
    iLowest = fiLowestNonAttainedLevel(dictStates)
    dictGateWarning = _fdictGateLevelWarning(
        dictStep, dictStates, setLevel1Criteria, iLowest,
    )
    if dictGateWarning is not None:
        return dictGateWarning
    if bBinaryStale and iLowest <= 3:
        return {
            "iLowestNonAttainedLevel": iLowest,
            "iWarningLevel": 1,
            "sWarningSeverity": "orange",
            "sWarningHint": _S_BINARY_STALE_WARNING_HINT,
        }
    return _fdictNoWarning(iLowest)


def _fdictGateLevelWarning(dictStep, dictStates, setLevel1Criteria, iLowest):
    """Return the regression/timing warning at the lowest non-attained
    level, or None when the gate levels are clean."""
    if iLowest > 3:
        return None
    dictCell = dictStates.get(f"s{iLowest}") or {}
    bTimingBlocker = iLowest == 1 and bool(
        set(setLevel1Criteria) & set(_T_TIMING_BLOCKER_CRITERIA),
    )
    if not (dictCell.get("bRegression") or bTimingBlocker):
        return None
    bFailedTests = iLowest == 1 and _fbStepHasFailedAxis(dictStep)
    sSeverity = "red" if bFailedTests else "orange"
    return {
        "iLowestNonAttainedLevel": iLowest,
        "iWarningLevel": iLowest,
        "sWarningSeverity": sSeverity,
        "sWarningHint": _fsWarningHint(
            iLowest, sSeverity, bTimingBlocker,
        ),
    }


def _fdictNoWarning(iLowestNonAttainedLevel):
    """Return the warning dict for a step with nothing to flag."""
    return {
        "iLowestNonAttainedLevel": iLowestNonAttainedLevel,
        "iWarningLevel": None,
        "sWarningSeverity": None,
        "sWarningHint": "",
    }


def _fbStepHasFailedAxis(dictStep):
    """Return True iff any present test axis on the step reads ``failed``."""
    if not isinstance(dictStep, dict):
        return False
    dictV = dictStep.get("dictVerification") or {}
    if not isinstance(dictV, dict):
        return False
    return any(
        dictV.get(sAxisKey) == "failed"
        for sAxisKey in _T_TEST_VERIF_KEYS
    )


def _fsWarningHint(iWarningLevel, sSeverity, bTimingBlocker):
    """Return the prose remediation hint for one step warning."""
    if sSeverity == "red":
        return (
            "Tests failed at Level 1 — re-run the failing tests, "
            "then verify"
        )
    if bTimingBlocker:
        return (
            "Outputs are out of timestamp order — re-run the step "
            "to clear it"
        )
    return (
        f"Level {iWarningLevel} was previously attained and has "
        "regressed"
    )


def fdictComputeWorkflowScopeLevelStates(
    dictWorkflow, listLevel2Blockers, listLevel3Blockers,
):
    """Return the header-row ``{"s1","s2","s3"}`` workflow-scope cells.

    Same independent-cell wire shape as the per-step projection, over
    the workflow-scope requirement sets: L1 — project repo present
    (one requirement); L2 — github/zenodo verify freshness plus the
    two AI-provenance declarations (models, Personal AI
    Configuration) plus the two arXiv criteria when an arXiv
    submission is recorded, EXCLUDING
    ``missing-ai-declaration-step`` (the AI Declaration is a STEP —
    its state lives on the step's own row and ghost row only, never
    counted at this scope, per the 2026-08-27 double-count ruling);
    L3 — the workflow-scope checks in
    :data:`_T_WORKFLOW_LEVEL3_CRITERIA`, including the
    published-envelope pair. Workflow cells never report
    ``not-started`` or ``unknown``: at this scope a stale verify cache
    is itself the unsatisfied requirement, not missing information.
    ``bRegression`` reads ``dictWorkflowLevelHighWater``. A missing
    repo zeroes satisfaction at every level — the blocker lists are
    empty in that case and must not be mistaken for attainment.
    """
    bHasRepo = fbWorkflowHasProjectRepo(
        (dictWorkflow or {}).get("sProjectRepoPath") or "",
    )
    dictCountsByLevel = {
        "1": (1 if bHasRepo else 0, 1),
        "2": _ftWorkflowLevel2Counts(
            dictWorkflow, listLevel2Blockers, bHasRepo,
        ),
        "3": _ftWorkflowLevel3Counts(listLevel3Blockers, bHasRepo),
    }
    return _fdictBuildWorkflowScopeCells(dictWorkflow, dictCountsByLevel)


def _fdictBuildWorkflowScopeCells(dictWorkflow, dictCountsByLevel):
    """Assemble the three workflow-scope cells from their counts."""
    dictHighWater = (
        (dictWorkflow or {}).get("dictWorkflowLevelHighWater") or {}
    )
    dictResult = {}
    for sLevel in ("1", "2", "3"):
        iSatisfied, iTotal = dictCountsByLevel[sLevel]
        dictResult["s" + sLevel] = _fdictBuildLevelCell(
            iSatisfied, iTotal, None, False, sLevel in dictHighWater,
        )
    return dictResult


def _ftWorkflowLevel2Counts(dictWorkflow, listLevel2Blockers, bHasRepo):
    """Return ``(iSatisfied, iTotal)`` for the workflow-scope L2 cell."""
    tApplicable = _T_WORKFLOW_LEVEL2_BASE_CRITERIA
    if fbWorkflowHasArxivConnection(dictWorkflow):
        tApplicable = tApplicable + _T_WORKFLOW_LEVEL2_ARXIV_CRITERIA
    if fbWorkflowHasOverleafBinding(dictWorkflow):
        tApplicable = tApplicable + _T_WORKFLOW_LEVEL2_OVERLEAF_CRITERIA
    if S_BASENAME_COLLISION_CRITERION in _fsetWorkflowScopeCriteria(
            listLevel2Blockers):
        tApplicable = tApplicable + (S_BASENAME_COLLISION_CRITERION,)
    return _ftCountWorkflowCriteria(
        listLevel2Blockers, tApplicable, bHasRepo,
    )


def _ftWorkflowLevel3Counts(listLevel3Blockers, bHasRepo):
    """Return ``(iSatisfied, iTotal)`` for the workflow-scope L3 cell.

    A host project reports one ``host-mode`` blocker that sits in no
    criteria tuple, so it used to read ``attained 12/12``. Level 3 is
    defined by a pinned container image a host project cannot have, so
    its cell zeroes exactly as a missing repository's does.
    """
    bHostMode = S_L3_HOST_MODE_CRITERION in _fsetWorkflowScopeCriteria(
        listLevel3Blockers,
    )
    return _ftCountWorkflowCriteria(
        listLevel3Blockers, _T_WORKFLOW_LEVEL3_CRITERIA,
        bHasRepo and not bHostMode,
    )


def _ftCountWorkflowCriteria(listBlockers, tApplicable, bHasRepo):
    """Count the applicable workflow-scope criteria not currently blocked."""
    iTotal = len(tApplicable)
    if not bHasRepo:
        return (0, iTotal)
    setBlocked = (
        _fsetWorkflowScopeCriteria(listBlockers) & set(tApplicable)
    )
    return (iTotal - len(setBlocked), iTotal)


def _fsetWorkflowScopeCriteria(listBlockers):
    """Return distinct criteria on workflow-scope blocker entries."""
    setCriteria = set()
    for dictEntry in listBlockers or []:
        iStepIndex = dictEntry.get("iStepIndex", -1)
        if isinstance(iStepIndex, int) and iStepIndex >= 0:
            continue
        setCriteria.add(dictEntry.get("sCriterion"))
    return setCriteria
