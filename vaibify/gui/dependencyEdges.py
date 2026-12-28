"""What the dashboard is told about each dependency of each step.

A step depends on the steps whose outputs its commands name. Whether it
is up to date against one of them is judged in ONE place,
``fileStatusManager._fsJudgeUpstreamEdge``. The Dependencies badge once
decided the same question in the page, by a rule of its own -- the
upstream step's test files being newer than this step's outputs -- so
rewriting an upstream step's tests failed every step below it while the
gate said nothing was wrong.

What that judgment has to do with ``bUpstreamModified``, the flag that
blocks Level 1, is narrower than "the same answer":

* for a step WITH a measured output, the flag is set exactly when one
  of its edges is judged ``stale``;
* a step with NO measured output is not judged at all. Each of its
  edges reads ``unknown``, and its flag is left as it stood, set
  perhaps by an earlier comparison or by the invalidation that follows
  an upstream change. There the flag and the edge can differ, so the
  edge's sentence says the step has nothing to compare and, when the
  flag still stands, that it does.

Every poll therefore ships, for each edge of the server's own graph:

* ``sUpToDate`` -- ``current``, ``stale`` or ``unknown``, the edge's
  judgment;
* ``sReason`` -- for a stale edge, which upstream step wrote which file
  and why that file is not proven to be what this step used; for an
  unknown one, that the step has no output to compare, and whether it
  is flagged all the same;
* ``sUpstreamStatus`` -- whether the upstream step itself holds Level 1,
  read off the Level 1 cell this same poll computed, never derived
  again.

The page draws these and computes none of them. A step with no upstream
step is absent from the answer.

The Dependencies badge is the fold of a step's edges, and the poll
ships that too (``dictDependencyVerdictByStep``): ``failed`` when an
upstream step does not hold Level 1 or an edge is stale, ``untested``
when either is unknown for any edge, ``passed`` otherwise. The page
folded the edges itself until 2026-12-27, a second judge of one badge.
"""

from vaibify.reproducibility import levelGates

from . import fileStatusManager
from .pipelineUtils import fsLabelFromStepIndex


__all__ = [
    "S_EDGES_WIRE_KEY",
    "S_STANDING_FAILED",
    "S_STANDING_PASSED",
    "S_STANDING_UNKNOWN",
    "S_VERDICTS_WIRE_KEY",
    "fdictDescribeEdgesByStep",
    "fdictFoldVerdictsByStep",
    "fsFoldEdgeVerdicts",
    "fsDescribeStaleEdge",
    "fsDescribeUnjudgedEdge",
]

S_EDGES_WIRE_KEY = "dictDependencyEdgesByStep"
S_VERDICTS_WIRE_KEY = "dictDependencyVerdictByStep"

S_VERDICT_FAILED = "failed"
S_VERDICT_UNTESTED = "untested"
S_VERDICT_PASSED = "passed"

S_STANDING_PASSED = levelGates.S_LEVEL_ONE_STANDING_PASSED
S_STANDING_FAILED = levelGates.S_LEVEL_ONE_STANDING_FAILED
S_STANDING_UNKNOWN = levelGates.S_LEVEL_ONE_STANDING_UNKNOWN


def _fsUpstreamStanding(dictStepLevels, iUpstream):
    """Return whether the upstream step holds Level 1, as its cell reads.

    The gate's own reading (``levelGates.fsLevelOneStanding``): the
    step below fails its Level 1 exactly when this row reads failed for
    one of its upstream steps, and is unknown exactly when it reads
    unknown, so the row never fails beside an attained cell.
    """
    dictCell = ((dictStepLevels or {}).get(str(iUpstream)) or {}).get("s1")
    return levelGates.fsLevelOneStanding((dictCell or {}).get("sState"))


def _fsNameOrPronoun(listFiles, listNewer, sPluralPronoun):
    """Return the files' names, or a pronoun when they are the ones just named."""
    if listFiles == listNewer:
        return "it" if len(listFiles) == 1 else sPluralPronoun
    return ", ".join(listFiles)


def _ftSortUnprovenFiles(dictEdge, dictVerify):
    """Return ``(listDiffer, listUnrecorded, listUnread)`` for an edge's files.

    Different bytes, no record of the bytes the step used, and a file
    this poll could not read are three facts, and a sentence that said
    "differs" of all three would be false of two.
    """
    dictConsumed = dictVerify.get(
        fileStatusManager.S_CONSUMED_UPSTREAM_DIGESTS_KEY) or {}
    listUnproven = fileStatusManager._flistFindFilesNotConsumed(
        dictVerify, dictEdge)
    listUnread = [s for s in listUnproven if not dictEdge["dictDigests"][s]]
    listUnrecorded = [s for s in listUnproven
                      if s not in listUnread and s not in dictConsumed]
    listDiffer = [s for s in listUnproven
                  if s not in listUnread and s not in listUnrecorded]
    return (listDiffer, listUnrecorded, listUnread)


def _flistWhyFilesAreNotProven(dictEdge, dictVerify, listNewer):
    """Return one clause per way a file fails to be what the step used.

    A pronoun stands for the files just named only when a single clause
    follows them; with two, each names its own files.
    """
    listDiffer, listUnrecorded, listUnread = _ftSortUnprovenFiles(
        dictEdge, dictVerify)
    if sum(map(bool, (listDiffer, listUnrecorded, listUnread))) > 1:
        listNewer = None
    listClauses = []
    if listDiffer:
        listClauses.append(
            _fsNameOrPronoun(listDiffer, listNewer, "they")
            + (" differs" if len(listDiffer) == 1 else " differ")
            + " from what this step used")
    if listUnrecorded:
        listClauses.append(
            "this step has no record of having used "
            + _fsNameOrPronoun(listUnrecorded, listNewer, "them"))
    if listUnread:
        listClauses.append(
            "vaibify could not read "
            + _fsNameOrPronoun(listUnread, listNewer, "them")
            + " to compare")
    return listClauses


def fsDescribeStaleEdge(sUpstreamLabel, dictEdge, dictVerify, iOutputMtime):
    """Return the sentence for a stale edge: who wrote what, and the remedy.

    ``dictEdge`` is the edge's evidence
    (``fileStatusManager.fdictUpstreamEvidenceByEdge``); without one the
    judgment compared only the two steps' newest outputs, and the
    sentence says no more than that.
    """
    if not dictEdge or not dictEdge.get("dictDigests"):
        return (sUpstreamLabel + "'s outputs are newer than this step's "
                "— re-run this step.")
    listNewer = sorted(
        sPath for sPath, iMtime in (
            dictEdge.get("dictMtimeByPath") or {}).items()
        if iMtime > iOutputMtime)
    sWrote = ", ".join(listNewer) if listNewer else "its outputs"
    return (
        sUpstreamLabel + " wrote " + sWrote + " after this step last "
        "ran, and " + "; ".join(_flistWhyFilesAreNotProven(
            dictEdge, dictVerify, listNewer)) + " — re-run this step.")


def fsDescribeUnjudgedEdge(sUpstreamLabel, bStepIsFlagged):
    """Return the sentence for an edge of a step with no output to compare.

    Nothing was compared, so the step's flag was left as it stood.
    When it still stands the sentence says so: the row would otherwise
    sit beside a flag, and a Level 1 blocker, that it does not explain.
    The flag belongs to the step, not to this edge, so the sentence
    blames no particular upstream step for it.
    """
    sNothingToCompare = ("This step has no output to compare with "
                         + sUpstreamLabel + "'s files.")
    if not bStepIsFlagged:
        return sNothingToCompare
    return (sNothingToCompare + " It is still flagged for a re-run, from "
            "an earlier change in a step it depends on — run this step.")


def _fsDescribeEdge(sUpToDate, sUpstreamLabel, dictEdge, dictVerify,
                    iOutputMtime):
    """Return the sentence that goes with one edge's verdict, or ""."""
    if sUpToDate == fileStatusManager._S_EDGE_STALE:
        return fsDescribeStaleEdge(
            sUpstreamLabel, dictEdge, dictVerify, iOutputMtime)
    if sUpToDate == fileStatusManager._S_EDGE_UNKNOWN:
        return fsDescribeUnjudgedEdge(
            sUpstreamLabel, dictVerify.get("bUpstreamModified") is True)
    return ""


def _fdictDescribeEdge(dictWorkflow, iStep, iUpstream, dictContext):
    """Return one edge's verdict, sentence and upstream standing."""
    dictVerify = (dictWorkflow["listSteps"][iStep] or {}).get(
        "dictVerification") or {}
    sUpToDate = fileStatusManager._fsJudgeUpstreamEdge(
        iStep, iUpstream, dictContext["dictMaxMtimeByStep"], dictVerify,
        dictContext["dictEdges"])
    return {
        "iUpstreamStep": iUpstream,
        "sUpToDate": sUpToDate,
        "sReason": _fsDescribeEdge(
            sUpToDate, fsLabelFromStepIndex(dictWorkflow, iUpstream),
            dictContext["dictEdges"].get((iUpstream, iStep)), dictVerify,
            fileStatusManager._fiOutputMtimeOfStep(
                dictContext["dictMaxMtimeByStep"], iStep)),
        "sUpstreamStatus": _fsUpstreamStanding(
            dictContext["dictStepLevels"], iUpstream),
    }


def fdictDescribeEdgesByStep(
    dictWorkflow, dictMaxMtimeByStep, dictUpstreamEvidenceByEdge,
    dictStepLevels,
):
    """Return ``{str(iStep): [edge, ...]}`` over the server's dependency graph.

    The edges are the ones ``fbReconcileUpstreamFlags`` judges, in
    upstream order. For a step with a measured output its
    ``bUpstreamModified`` is set exactly when one of its edges here
    reads ``stale``; a step with none keeps whatever flag it had, and
    its edges read ``unknown`` and say so. ``dictStepLevels`` is the
    poll's wire map of level cells, keyed by the step index as a
    string.
    """
    dictContext = {
        "dictMaxMtimeByStep": dictMaxMtimeByStep or {},
        "dictEdges": dictUpstreamEvidenceByEdge or {},
        "dictStepLevels": dictStepLevels or {},
    }
    iStepCount = len(dictWorkflow.get("listSteps", []) or [])
    dictResult = {}
    for iStep, setUpstream in sorted(
            fileStatusManager._fdictBuildUpstreamMap(dictWorkflow).items()):
        listUpstream = sorted(
            iUpstream for iUpstream in setUpstream
            if iUpstream != iStep and 0 <= iUpstream < iStepCount)
        if listUpstream and 0 <= iStep < iStepCount:
            dictResult[str(iStep)] = [
                _fdictDescribeEdge(dictWorkflow, iStep, iUpstream, dictContext)
                for iUpstream in listUpstream]
    return dictResult


def fsFoldEdgeVerdicts(listEdges):
    """Return the Dependencies verdict of a step, from its edges.

    ``failed`` when any upstream step does not hold Level 1 or any edge
    is stale; otherwise ``untested`` when a standing or an edge is
    unknown; otherwise ``passed``.
    """
    bAnyUnknown = False
    for dictEdge in listEdges:
        bUpstreamFailed = dictEdge.get("sUpstreamStatus") == S_STANDING_FAILED
        bStale = dictEdge.get("sUpToDate") == fileStatusManager._S_EDGE_STALE
        if bUpstreamFailed or bStale:
            return S_VERDICT_FAILED
        bAnyUnknown = bAnyUnknown or (
            dictEdge.get("sUpstreamStatus") != S_STANDING_PASSED
            or dictEdge.get("sUpToDate") != fileStatusManager._S_EDGE_CURRENT)
    return S_VERDICT_UNTESTED if bAnyUnknown else S_VERDICT_PASSED


def fdictFoldVerdictsByStep(dictEdgesByStep):
    """Return ``{str(iStep): verdict}`` for every step that has an edge."""
    return {
        sStep: fsFoldEdgeVerdicts(listEdges)
        for sStep, listEdges in (dictEdgesByStep or {}).items()}
