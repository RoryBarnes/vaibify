"""Which recorded test runs this hub started.

A step's test marker records every pytest session over its tests,
whoever started it: the hub, or a researcher or an agent at a terminal.
The dashboard announces a run it was not expecting as "external", and
it cannot tell which runs those are. A poll can read the marker while
the hub's own run is still going, before any answer has reached the
page, so the page announced the hub's runs as external too.

Only the hub knows which runs were its own, so it keeps that here, in
memory, and the poll says it of each step's newest run. Every hub
entry point that runs tests reads the marker's run ids before it starts
and again when it has finished (``testCategoryVerdict``). It opens a
watch on the marker with the first reading; the second closes the
watch and records the ids the marker gained in between. While a watch
is open, a run id the marker did not hold when it opened is one the
hub started, which is what lets a poll that lands mid-run answer
correctly.

A marker is named by ``(sContainerId, sProjectRepoPath, sWorkflowSlug,
sStepDirectory)``: where its file lives, which the poll and every run
entry point compute the same way.

Three limits. A run someone else starts on the same step while a hub
run is in flight is counted as the hub's. A run an agent asks the hub
for is the hub's: the hub ran it. And the memory ends with the hub, so
a run it started before a restart reads as not its own afterwards.
"""

import threading


__all__ = [
    "fbHubStartedRun",
    "fnForgetEveryRun",
    "fnMarkNewestRuns",
    "fnRecordRunsSince",
    "fnStopWatching",
    "fnWatchForRuns",
]

_lockRuns = threading.Lock()
# Marker -> the run ids it held when the hub's run over it began.
_dictOpenWatches = {}
# Marker -> the run ids this hub started that the marker still held
# when a watch on it last closed.
_dictRunsStarted = {}


def fnWatchForRuns(tMarker, setRunIdsBefore):
    """Open a watch: from now, a run id the marker gains is the hub's.

    One watch per marker. The hub runs one thing at a time on a
    container, so a watch found open here was left by a run that never
    closed it, and the new one replaces it.
    """
    with _lockRuns:
        _dictOpenWatches[tMarker] = frozenset(setRunIdsBefore or ())


def fnRecordRunsSince(tMarker, setRunIdsNow):
    """Close a watch, recording the run ids the marker gained under it.

    Ids the marker no longer holds are dropped, so what is remembered
    never outgrows the marker itself.
    """
    setRunIdsNow = set(setRunIdsNow or ())
    with _lockRuns:
        setBefore = _dictOpenWatches.pop(tMarker, None)
        if setBefore is None:
            return
        setStarted = _dictRunsStarted.get(tMarker, set()) | (
            setRunIdsNow - setBefore)
        _dictRunsStarted[tMarker] = setStarted & setRunIdsNow


def fnStopWatching(tMarker):
    """Close a watch whose run ended with no second reading of the marker.

    Nothing is recorded: what the marker gained is not known. A watch
    left open would count every later run on the step as the hub's.
    """
    with _lockRuns:
        _dictOpenWatches.pop(tMarker, None)


def fbHubStartedRun(tMarker, sRunId):
    """True when this hub started the run the marker records as ``sRunId``."""
    if not sRunId:
        return False
    with _lockRuns:
        if sRunId in _dictRunsStarted.get(tMarker, ()):
            return True
        setBefore = _dictOpenWatches.get(tMarker)
        return setBefore is not None and sRunId not in setBefore


def fnMarkNewestRuns(dictTestMarkers, dictWorkflow, tMarkerHome):
    """Say, on each step's newest-run summary, whether the hub started it.

    ``tMarkerHome`` is ``(sContainerId, sProjectRepoPath, sWorkflowSlug)``;
    the step's directory completes the marker's name.
    """
    listSteps = (dictWorkflow or {}).get("listSteps", []) or []
    for sIndex, dictEntry in (dictTestMarkers or {}).items():
        dictRun = dictEntry.get("dictMarker") or {}
        sDirectory = listSteps[int(sIndex)].get("sDirectory", "")
        dictRun["bHubStarted"] = fbHubStartedRun(
            tuple(tMarkerHome) + (sDirectory,), dictRun.get("sRunId", ""))


def fnForgetEveryRun():
    """Drop everything remembered; for a test that needs a clean hub."""
    with _lockRuns:
        _dictOpenWatches.clear()
        _dictRunsStarted.clear()
