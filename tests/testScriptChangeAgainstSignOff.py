"""A script the sign-off recorded is judged by its bytes, never by its clock.

A sign-off records the bytes of the scripts its step's commands name.
While that sign-off stands, a script counts as changed only when its
bytes differ from the record, and it asks for a re-run only on evidence
that the outputs were not made by the bytes it has now:

* a script with a newer timestamp and the recorded bytes says nothing;
* a changed script whose output is older than it awaits a re-run;
* a changed script whose outputs were regenerated, byte for byte the
  ones signed off, leaves nothing stale;
* a changed script whose bytes the last successful run vaibify
  performed started from awaits nothing, whatever the output times say;
* a script that changed while a run was under way awaits a re-run even
  though that run's outputs are newer than it;
* a script whose hash this poll did not measure says nothing;
* the manifest shortcut never clears a script found changed and not yet
  run, and never suppresses anything when it pins a script whose bytes
  have since changed;
* a sign-off with no script record keeps the timestamp rule exactly.

Every case runs the REAL snapshot program over a real repository, asks
the poll's own producers which paths to hash, and reads the verdict
through the Level 1 gate. The step under test is not at index 0, and
each file carries a distinct mtime set by hand.
"""

import copy
import hashlib
import os

import pytest

from tests.snapshotProgramHarness import LocalSnapshotConnection
from vaibify.gui import fileStatusManager, scriptChangeEvidence
from vaibify.gui.routes import pipelineRoutes
from vaibify.reproducibility import levelGates, repoFiles
from vaibify.reproducibility.repoFiles import SnapshotRepoFiles


S_CONTAINER = "container-id-not-a-name"
I_FIGURE = 1
S_SCRIPT = "MakeFigure/makeFigure.py"
S_FIGURE = "MakeFigure/figure.pdf"
S_SOURCE_SIGNED = "print('draw the figure')\n"
S_SOURCE_EDITED = S_SOURCE_SIGNED + "# a later edit\n"
BA_FIGURE = b"%PDF the figure as signed off\n"
BA_FIGURE_REDRAWN = b"%PDF the figure after the edit\n"
BA_TABLE = b"a,b\n1,2\n"

# 2023-11-14 22:13:20 UTC, written out so the test does not derive the
# stamp with the code that parses it.
I_SIGNED_AT = 1_700_000_000
S_SIGNED_AT = "2023-11-14 22:13:20 UTC"
I_SCRIPT_WRITTEN = I_SIGNED_AT - 200
I_FIGURE_WRITTEN = I_SIGNED_AT - 100
I_SCRIPT_EDITED = I_SIGNED_AT + 300
I_FIGURE_REWRITTEN = I_SIGNED_AT + 400

S_AFTER_OUTPUTS = (
    S_SCRIPT + " changed after this step's outputs were made — "
    "re-run the step")
S_DURING_RUN = (
    S_SCRIPT + " changed while the step was running, so its outputs "
    "came from the earlier version — re-run the step")
S_SINCE_SIGN_OFF = (
    S_SCRIPT + " changed since you signed off, and the step's outputs "
    "now differ from what you signed — review them and sign off again")
S_OUTPUTS_CHANGED = "Outputs changed since you verified — re-verify or re-run"
S_FIT_SCRIPT = "MakeFigure/fitModel.py"
S_FIT_OUTPUT = "MakeFigure/fit.json"
BA_FIT_SIGNED = b"print('fit the model')\n"
BA_FIT_EDITED = BA_FIT_SIGNED + b"# a later edit, never run\n"
BA_FIT_OUTPUT = b'{"slope": 2.0}\n'
S_FIT_NEVER_RUN = (
    S_FIT_SCRIPT + " changed since you signed off, and vaibify has no "
    "record of the step running it — run the step from vaibify, or "
    "sign off again to accept it")
S_FIGURE_SCRIPT_NEVER_RUN = (
    S_SCRIPT + " changed since you signed off, and vaibify has no "
    "record of the step running it — run the step from vaibify, or "
    "sign off again to accept it")
S_CLOCK_SENTENCE = "Script edited after output — re-run step to clear blocker"


def _fsSha256(baContent):
    return hashlib.sha256(baContent).hexdigest()


def _fnWrite(sRepo, sRelPath, baContent, iMtimeSeconds):
    """Write a file and set its mtime, so no test depends on the wall clock."""
    sPath = os.path.join(sRepo, sRelPath)
    os.makedirs(os.path.dirname(sPath), exist_ok=True)
    with open(sPath, "wb") as fileOut:
        fileOut.write(baContent)
    os.utime(sPath, ns=(iMtimeSeconds * 10**9, iMtimeSeconds * 10**9))


def _fdictPassed(dictExtra=None):
    dictVerification = {
        "sUnitTest": "passed", "sIntegrity": "passed",
        "sQualitative": "passed", "sQuantitative": "passed",
        "sUser": "passed", "sLastUserUpdate": S_SIGNED_AT}
    dictVerification.update(dictExtra or {})
    return dictVerification


def _fdictWorkflow(sRepo, bRecordScripts=True):
    """prepare-data first; make-figure, the step under test, second."""
    dictSignOff = {"dictUserVerifiedHashes": {S_FIGURE: _fsSha256(BA_FIGURE)}}
    if bRecordScripts:
        dictSignOff["dictUserVerifiedScriptHashes"] = {
            S_SCRIPT: _fsSha256(S_SOURCE_SIGNED.encode("utf-8"))}
    return {"sProjectRepoPath": sRepo, "listSteps": [
        {"sStepId": "prepare-data", "sName": "PrepareData",
         "sDirectory": "PrepareData", "bNoInputData": True,
         "saDataCommands": ["python prepare.py"],
         "saOutputDataFiles": ["table.csv"], "saPlotFiles": [],
         "dictVerification": _fdictPassed({"dictUserVerifiedHashes": {
             "PrepareData/table.csv": _fsSha256(BA_TABLE)}})},
        {"sStepId": "make-figure", "sName": "MakeFigure",
         "sDirectory": "MakeFigure", "bNoInputData": True,
         "saDataCommands": [], "saOutputDataFiles": [],
         "saPlotCommands": ["python makeFigure.py"],
         "saPlotFiles": ["figure.pdf"],
         "dictVerification": _fdictPassed(dictSignOff)},
    ]}


@pytest.fixture
def sRepo(tmp_path):
    """A repository as it stood when the figure step was signed off."""
    sRoot = str(tmp_path / "repo")
    _fnWrite(sRoot, "PrepareData/prepare.py", b"print('prepare')\n",
             I_SCRIPT_WRITTEN)
    _fnWrite(sRoot, "PrepareData/table.csv", BA_TABLE, I_FIGURE_WRITTEN)
    _fnWrite(sRoot, S_SCRIPT, S_SOURCE_SIGNED.encode("utf-8"),
             I_SCRIPT_WRITTEN)
    _fnWrite(sRoot, S_FIGURE, BA_FIGURE, I_FIGURE_WRITTEN)
    return sRoot


def _fnEditScript(sRepo, iMtimeSeconds=I_SCRIPT_EDITED):
    _fnWrite(sRepo, S_SCRIPT, S_SOURCE_EDITED.encode("utf-8"), iMtimeSeconds)


def _ffilesSnapshot(dictWorkflow, sRepo, sManifestText=None):
    """One poll's snapshot, over the paths the poll itself asks to hash."""
    filesPoll = SnapshotRepoFiles.ffilesFetch(
        LocalSnapshotConnection(), S_CONTAINER, sRepo,
        listScriptRelPaths=levelGates._flistAllStepScriptPaths(dictWorkflow),
        listHashRelPaths=pipelineRoutes._flistPollHashRelPaths(
            dictWorkflow, sRepo, "", None),
        bHashManifestEntries=True)
    if sManifestText is not None:
        repoFiles.fnInjectManifestTextIntoSnapshot(filesPoll, sManifestText)
    return filesPoll


def _fdictBlockerOf(listBlockers, iStepIndex):
    return next((dictBlocker for dictBlocker in listBlockers
                 if dictBlocker.get("iStepIndex") == iStepIndex), None)


def _ftPoll(dictWorkflow, sRepo, dictModTimes=None, sManifestText=None):
    """Return ``(script-status entry, Level 1 blocker)`` of the figure step."""
    filesPoll = _ffilesSnapshot(dictWorkflow, sRepo, sManifestText)
    dictScriptStatus = fileStatusManager._fdictBuildScriptStatus(
        dictWorkflow, dictModTimes or {}, None, filesRepo=filesPoll)
    listBlockers = levelGates.flistLevel1Blockers(
        dictWorkflow, {}, filesPoll, dictScriptStatus)
    return dictScriptStatus[I_FIGURE], _fdictBlockerOf(listBlockers, I_FIGURE)


def _fdictClockTimes(iScriptSeconds):
    """The poll's stat map, saying when the script was last written."""
    return {S_SCRIPT: str(iScriptSeconds)}


def _fsManifestOf(dictHashByPath):
    return "".join(
        sSha256 + "  " + sPath + "\n"
        for sPath, sSha256 in sorted(dictHashByPath.items()))


def _fsScriptStaleHint(dictBlocker):
    assert dictBlocker is not None
    assert dictBlocker["sCriterion"] == "script-stale"
    return dictBlocker["sRemediationHint"]


# ------------------------------------------ a sign-off with no record


@pytest.mark.falsification
def testASignOffWithNoScriptRecordKeepsTheTimestampRule(sRepo):
    """A script newer than the sign-off blocks, and a re-run cannot clear it.

    This is the behavior that predates script records, kept exactly: the
    outputs match the sign-off and drop out of the comparison, the
    script is hashed by nothing, and it stays newer than the sign-off
    however often the step runs. Only a new sign-off clears it.

    Kills: judging a sign-off that recorded no scripts by the content
    rule, which would stop the timestamp rule for it.
    """
    dictWorkflow = _fdictWorkflow(sRepo, bRecordScripts=False)
    os.utime(os.path.join(sRepo, S_SCRIPT),
             ns=(I_SCRIPT_EDITED * 10**9, I_SCRIPT_EDITED * 10**9))
    dictEntry, dictBlocker = _ftPoll(
        dictWorkflow, sRepo, _fdictClockTimes(I_SCRIPT_EDITED))
    assert dictEntry == {"sStatus": "modified", "listStaleArtifacts": [
        {"sValidator": "user", "sCategory": "plotScript", "sPath": S_SCRIPT}]}
    assert _fsScriptStaleHint(dictBlocker) == S_CLOCK_SENTENCE
    _fnWrite(sRepo, S_FIGURE, BA_FIGURE, I_FIGURE_REWRITTEN)
    dictEntry, dictBlocker = _ftPoll(
        dictWorkflow, sRepo, _fdictClockTimes(I_SCRIPT_EDITED))
    assert dictEntry["sStatus"] == "modified"
    assert _fsScriptStaleHint(dictBlocker) == S_CLOCK_SENTENCE


# ------------------------------------------------- the recorded bytes


@pytest.mark.falsification
def testARecordedScriptWithANewerTimestampAndTheSameBytesSaysNothing(sRepo):
    """A checkout or a touch moves the timestamp and changes nothing.

    Kills: falling back to the timestamp rule for a script the sign-off
    recorded.
    """
    dictWorkflow = _fdictWorkflow(sRepo)
    os.utime(os.path.join(sRepo, S_SCRIPT),
             ns=(I_SCRIPT_EDITED * 10**9, I_SCRIPT_EDITED * 10**9))
    dictEntry, dictBlocker = _ftPoll(
        dictWorkflow, sRepo, _fdictClockTimes(I_SCRIPT_EDITED))
    assert dictEntry == {"sStatus": "unchanged", "listStaleArtifacts": []}
    assert dictBlocker is None


def testAScriptWhoseHashWasNotMeasuredSaysNothing(sRepo):
    """Only evidence of change counts: a vanished script proves no change."""
    dictWorkflow = _fdictWorkflow(sRepo)
    os.remove(os.path.join(sRepo, S_SCRIPT))
    dictEntry, dictBlocker = _ftPoll(
        dictWorkflow, sRepo, _fdictClockTimes(I_SCRIPT_EDITED))
    assert dictEntry == {"sStatus": "unchanged", "listStaleArtifacts": []}
    assert dictBlocker is None


# ------------------------------------------------------ changed bytes


@pytest.mark.falsification
def testAChangedScriptWithAnOlderOutputAwaitsARerun(sRepo):
    """The figure predates the edit, so it was not drawn by this script.

    Kills: dropping the comparison of the output's age with the script's.
    """
    dictWorkflow = _fdictWorkflow(sRepo)
    _fnEditScript(sRepo)
    dictEntry, dictBlocker = _ftPoll(dictWorkflow, sRepo)
    assert dictEntry == {
        "sStatus": "modified",
        "listStaleArtifacts": [{
            "sValidator": "user", "sCategory": "plotScript",
            "sPath": S_SCRIPT}],
        "listScriptsAwaitingRerun": [{
            "sPath": S_SCRIPT, "sCategory": "plotScript",
            "sEvidence": "output-older-than-script"}],
        "listScriptsChangedSinceSignOff": [S_SCRIPT],
    }
    assert _fsScriptStaleHint(dictBlocker) == S_AFTER_OUTPUTS


@pytest.mark.falsification
def testAChangedScriptWhoseOutputsWereRedrawnIdenticalLeavesNothingStale(
    sRepo,
):
    """A re-run that reproduces the signed bytes needs no new sign-off.

    Kills: asking for a re-run of every changed script, evidence or not.
    """
    dictWorkflow = _fdictWorkflow(sRepo)
    _fnEditScript(sRepo)
    _fnWrite(sRepo, S_FIGURE, BA_FIGURE, I_FIGURE_REWRITTEN)
    dictEntry, dictBlocker = _ftPoll(dictWorkflow, sRepo)
    assert dictEntry == {
        "sStatus": "unchanged", "listStaleArtifacts": [],
        "listScriptsChangedSinceSignOff": [S_SCRIPT]}
    assert dictBlocker is None
    filesPoll = _ffilesSnapshot(dictWorkflow, sRepo)
    assert fileStatusManager.fbReconcileUserVerificationByContentHash(
        dictWorkflow, filesPoll, sRepo) is False
    assert dictWorkflow["listSteps"][I_FIGURE]["dictVerification"][
        "sUser"] == "passed"


@pytest.mark.falsification
def testARunThatStartedFromTheseBytesNeedsNoFurtherRun(sRepo):
    """The run recorded these bytes; the figure's time never moved.

    A script that rewrites nothing when nothing changed leaves its
    output older than itself, and the run's own record is the evidence
    that it ran.

    Kills: dropping the run's record as evidence the step ran.
    """
    dictWorkflow = _fdictWorkflow(sRepo)
    _fnEditScript(sRepo)
    dictWorkflow["listSteps"][I_FIGURE]["dictRunStats"] = {
        "iExitCode": 0, "dictScriptHashes": {
            S_SCRIPT: _fsSha256(S_SOURCE_EDITED.encode("utf-8"))}}
    dictEntry, dictBlocker = _ftPoll(dictWorkflow, sRepo)
    assert dictEntry == {
        "sStatus": "unchanged", "listStaleArtifacts": [],
        "listScriptsChangedSinceSignOff": [S_SCRIPT]}
    assert dictBlocker is None


def testARunThatStartedFromOtherBytesIsNoEvidence(sRepo):
    """A record of the signed bytes vouches for nothing about the edit.

    The record is kept per script, and a run that fails drops its own
    scripts' entries when it is written (``testRunRecordsItsScripts``),
    so an entry is never read against the newest run's exit code.
    """
    dictWorkflow = _fdictWorkflow(sRepo)
    _fnEditScript(sRepo)
    dictStep = dictWorkflow["listSteps"][I_FIGURE]
    dictStep["dictRunStats"] = {"iExitCode": 0, "dictScriptHashes": {
        S_SCRIPT: _fsSha256(S_SOURCE_SIGNED.encode("utf-8"))}}
    assert _ftPoll(dictWorkflow, sRepo)[0]["sStatus"] == "modified"


@pytest.mark.falsification
def testAScriptChangedDuringARunAwaitsARerunThoughItsOutputsAreNewer(sRepo):
    """The run started from the signed bytes and found other bytes at its end.

    Its figure is newer than the edit and was still drawn by the earlier
    version, so the figure's age is no evidence here.

    Kills: accepting outputs newer than the script as a re-run when the
    run that made them saw the script change.
    """
    dictWorkflow = _fdictWorkflow(sRepo)
    _fnEditScript(sRepo)
    _fnWrite(sRepo, S_FIGURE, BA_FIGURE, I_FIGURE_REWRITTEN)
    dictStep = dictWorkflow["listSteps"][I_FIGURE]
    dictStep["dictRunStats"] = {"iExitCode": 0, "dictScriptHashes": {
        S_SCRIPT: _fsSha256(S_SOURCE_SIGNED.encode("utf-8"))}}
    assert _ftPoll(dictWorkflow, sRepo)[0]["sStatus"] == "unchanged"
    dictStep["dictRunStats"]["listScriptsChangedDuringRun"] = [S_SCRIPT]
    dictEntry, dictBlocker = _ftPoll(dictWorkflow, sRepo)
    assert dictEntry["listScriptsAwaitingRerun"] == [{
        "sPath": S_SCRIPT, "sCategory": "plotScript",
        "sEvidence": "changed-during-run"}]
    assert _fsScriptStaleHint(dictBlocker) == S_DURING_RUN


def testAScriptTheSignOffNeverRecordedIsJudgedButNeverNamedAsChanged(sRepo):
    """A second script, absent from the record, awaits a run on the same evidence.

    It is never listed as changed since the sign-off: the record holds
    no bytes to say it changed.
    """
    dictWorkflow = _fdictWorkflow(sRepo)
    dictStep = dictWorkflow["listSteps"][I_FIGURE]
    dictStep["saPlotCommands"].append("python annotate.py")
    _fnWrite(sRepo, "MakeFigure/annotate.py", b"print('annotate')\n",
             I_SCRIPT_EDITED)
    dictEntry, dictBlocker = _ftPoll(dictWorkflow, sRepo)
    assert dictEntry["listScriptsAwaitingRerun"] == [{
        "sPath": "MakeFigure/annotate.py", "sCategory": "plotScript",
        "sEvidence": "output-older-than-script"}]
    assert "listScriptsChangedSinceSignOff" not in dictEntry
    assert _fsScriptStaleHint(dictBlocker) == (
        "MakeFigure/annotate.py changed after this step's outputs were "
        "made — re-run the step")


# ------------------------- one section's outputs never vouch for the other


def _fdictWorkflowWithADataScript(sRepo, listDataFiles):
    """The figure step also runs a data script, declaring ``listDataFiles``."""
    dictWorkflow = _fdictWorkflow(sRepo)
    dictStep = dictWorkflow["listSteps"][I_FIGURE]
    dictStep["saDataCommands"] = ["python fitModel.py"]
    dictStep["saOutputDataFiles"] = list(listDataFiles)
    dictStep["dictVerification"]["dictUserVerifiedScriptHashes"][
        S_FIT_SCRIPT] = _fsSha256(BA_FIT_SIGNED)
    _fnWrite(sRepo, S_FIT_SCRIPT, BA_FIT_SIGNED, I_SCRIPT_WRITTEN)
    _fnWrite(sRepo, S_FIT_OUTPUT, BA_FIT_OUTPUT, I_FIGURE_WRITTEN)
    return dictWorkflow


def _fnRunPlotsOnly(dictWorkflow, sRepo):
    """Redraw the figure and record, as a plots-only run does, its script."""
    _fnWrite(sRepo, S_FIGURE, BA_FIGURE, I_FIGURE_REWRITTEN)
    dictWorkflow["listSteps"][I_FIGURE]["dictRunStats"] = {
        "iExitCode": 0, "dictScriptHashes": {
            S_SCRIPT: _fsSha256(S_SOURCE_SIGNED.encode("utf-8"))}}


@pytest.mark.falsification
def testAPlotsOnlyRunNeverVouchesForADataScriptItDidNotRun(sRepo):
    """The data script declares no data file, so no file can say it ran.

    It is edited and never run. A plots-only run then redraws the
    figure, which is newer than the edit and was drawn by another
    script. The only evidence that the data script ran is a run's own
    record of it, and there is none.

    Kills: taking an output of another kind as evidence a script ran.
    """
    dictWorkflow = _fdictWorkflowWithADataScript(sRepo, [])
    _fnWrite(sRepo, S_FIT_SCRIPT, BA_FIT_EDITED, I_SCRIPT_EDITED)
    listAwaiting = [{
        "sPath": S_FIT_SCRIPT, "sCategory": "dataScript",
        "sEvidence": "no-record-of-a-run"}]
    dictEntry, dictBlocker = _ftPoll(dictWorkflow, sRepo)
    assert dictEntry["listScriptsAwaitingRerun"] == listAwaiting
    assert _fsScriptStaleHint(dictBlocker) == S_FIT_NEVER_RUN
    _fnRunPlotsOnly(dictWorkflow, sRepo)
    dictEntry, dictBlocker = _ftPoll(dictWorkflow, sRepo)
    assert dictEntry["listScriptsAwaitingRerun"] == listAwaiting
    assert _fsScriptStaleHint(dictBlocker) == S_FIT_NEVER_RUN


def testAPlotsOnlyRunLeavesADataScriptWithAnOlderDataFileAwaitingARerun(
    sRepo,
):
    """With a data file declared, that file's age is the evidence."""
    dictWorkflow = _fdictWorkflowWithADataScript(sRepo, ["fit.json"])
    _fnWrite(sRepo, S_FIT_SCRIPT, BA_FIT_EDITED, I_SCRIPT_EDITED)
    _fnRunPlotsOnly(dictWorkflow, sRepo)
    dictEntry, dictBlocker = _ftPoll(dictWorkflow, sRepo)
    assert dictEntry["listScriptsAwaitingRerun"] == [{
        "sPath": S_FIT_SCRIPT, "sCategory": "dataScript",
        "sEvidence": "output-older-than-script"}]
    assert _fsScriptStaleHint(dictBlocker) == (
        S_FIT_SCRIPT + " changed after this step's outputs were made — "
        "re-run the step")


def testARunsOwnRecordOfADataScriptWithNoDataFileIsTheEvidenceItRan(sRepo):
    """The record names the data script at its current bytes: no claim."""
    dictWorkflow = _fdictWorkflowWithADataScript(sRepo, [])
    _fnWrite(sRepo, S_FIT_SCRIPT, BA_FIT_EDITED, I_SCRIPT_EDITED)
    dictWorkflow["listSteps"][I_FIGURE]["dictRunStats"] = {
        "iExitCode": 0, "dictScriptHashes": {
            S_FIT_SCRIPT: _fsSha256(BA_FIT_EDITED)}}
    dictEntry, dictBlocker = _ftPoll(dictWorkflow, sRepo)
    assert dictEntry == {
        "sStatus": "unchanged", "listStaleArtifacts": [],
        "listScriptsChangedSinceSignOff": [S_FIT_SCRIPT]}
    assert dictBlocker is None


def testADataOnlyRunNeverVouchesForAPlotScriptItDidNotRun(sRepo):
    """The mirror case: a step that declares a data file and no figure.

    Its plot script is edited; a data-only run rewrites the data file,
    newer than the edit, and records the data script alone.
    """
    dictWorkflow = _fdictWorkflowWithADataScript(sRepo, ["fit.json"])
    dictStep = dictWorkflow["listSteps"][I_FIGURE]
    dictStep["saPlotFiles"] = []
    dictStep["dictVerification"]["dictUserVerifiedHashes"] = {
        S_FIT_OUTPUT: _fsSha256(BA_FIT_OUTPUT)}
    _fnEditScript(sRepo)
    _fnWrite(sRepo, S_FIT_OUTPUT, BA_FIT_OUTPUT, I_FIGURE_REWRITTEN)
    dictStep["dictRunStats"] = {"iExitCode": 0, "dictScriptHashes": {
        S_FIT_SCRIPT: _fsSha256(BA_FIT_SIGNED)}}
    dictEntry, dictBlocker = _ftPoll(dictWorkflow, sRepo)
    assert dictEntry["listScriptsAwaitingRerun"] == [{
        "sPath": S_SCRIPT, "sCategory": "plotScript",
        "sEvidence": "no-record-of-a-run"}]
    assert _fsScriptStaleHint(dictBlocker) == S_FIGURE_SCRIPT_NEVER_RUN


def testALaterFailedRunOfAnotherSectionDoesNotUnsayAnEarlierRecord(sRepo):
    """The record is per script: the newest run's exit code is not its own."""
    dictWorkflow = _fdictWorkflowWithADataScript(sRepo, [])
    _fnWrite(sRepo, S_FIT_SCRIPT, BA_FIT_EDITED, I_SCRIPT_EDITED)
    dictWorkflow["listSteps"][I_FIGURE]["dictRunStats"] = {
        "iExitCode": 1, "dictScriptHashes": {
            S_FIT_SCRIPT: _fsSha256(BA_FIT_EDITED)}}
    assert _ftPoll(dictWorkflow, sRepo)[1] is None


# ----------------------------- a script the content rule cannot judge


@pytest.mark.falsification
def testAScriptTheContentRuleCannotJudgeKeepsTheTimestampRule(
    sRepo, tmp_path,
):
    """A script outside the repository is hashed by nothing, signed or not.

    A sign-off made now records no bytes for it, and the poll measures
    none, so the content rule has nothing to judge it by. It reads
    exactly as it does under a sign-off that recorded no scripts at all.

    Kills: skipping the timestamp rule for a script the record does not
    hold and the poll did not hash.
    """
    sOutside = str(tmp_path / "sharedTools" / "makeFigure.py")
    _fnWrite(str(tmp_path), "sharedTools/makeFigure.py",
             S_SOURCE_EDITED.encode("utf-8"), I_SCRIPT_EDITED)
    dictExpected = {"sStatus": "modified", "listStaleArtifacts": [
        {"sValidator": "user", "sCategory": "plotScript", "sPath": sOutside}]}
    for bSignedByThisVersion in (False, True):
        dictWorkflow = _fdictWorkflow(sRepo, bRecordScripts=False)
        dictStep = dictWorkflow["listSteps"][I_FIGURE]
        dictStep["saPlotCommands"] = ["python " + sOutside]
        if bSignedByThisVersion:
            dictRecord = scriptChangeEvidence.fdictCaptureSignOffScripts(
                _ffilesSnapshot(dictWorkflow, sRepo), dictWorkflow, dictStep)
            assert dictRecord == {}
            dictStep["dictVerification"][
                "dictUserVerifiedScriptHashes"] = dictRecord
        dictEntry, dictBlocker = _ftPoll(
            dictWorkflow, sRepo, {sOutside: str(I_SCRIPT_EDITED)})
        assert dictEntry == dictExpected, bSignedByThisVersion
        assert _fsScriptStaleHint(dictBlocker) == S_CLOCK_SENTENCE


def testASymlinkedScriptTheSnapshotRefusesKeepsTheTimestampRule(
    sRepo, tmp_path,
):
    """A script that is a link out of the repository is never hashed."""
    _fnWrite(str(tmp_path), "sharedTools/makeFigure.py",
             S_SOURCE_EDITED.encode("utf-8"), I_SCRIPT_EDITED)
    os.remove(os.path.join(sRepo, S_SCRIPT))
    os.symlink(str(tmp_path / "sharedTools" / "makeFigure.py"),
               os.path.join(sRepo, S_SCRIPT))
    dictWorkflow = _fdictWorkflow(sRepo, bRecordScripts=False)
    dictStep = dictWorkflow["listSteps"][I_FIGURE]
    dictStep["dictVerification"]["dictUserVerifiedScriptHashes"] = (
        scriptChangeEvidence.fdictCaptureSignOffScripts(
            _ffilesSnapshot(dictWorkflow, sRepo), dictWorkflow, dictStep))
    assert dictStep["dictVerification"]["dictUserVerifiedScriptHashes"] == {}
    dictEntry, dictBlocker = _ftPoll(
        dictWorkflow, sRepo, _fdictClockTimes(I_SCRIPT_EDITED))
    assert dictEntry == {"sStatus": "modified", "listStaleArtifacts": [
        {"sValidator": "user", "sCategory": "plotScript", "sPath": S_SCRIPT}]}
    assert _fsScriptStaleHint(dictBlocker) == S_CLOCK_SENTENCE


# -------------------------------------------------------- the manifest


def _fsManifestMatchingOutputs(sScriptSha256=None):
    dictPinned = {S_FIGURE: _fsSha256(BA_FIGURE)}
    if sScriptSha256 is not None:
        dictPinned[S_SCRIPT] = sScriptSha256
    return _fsManifestOf(dictPinned)


@pytest.mark.falsification
def testTheManifestNeverClearsAChangedScriptInTheStatusEntry(sRepo):
    """Outputs that still match the manifest are what an un-run edit leaves.

    The same manifest does clear a timestamp-only verdict in this
    repository, so the shortcut is live and reading it.

    Kills: letting the manifest shortcut run over the content rule's rows.
    """
    sManifest = _fsManifestMatchingOutputs()
    dictLegacy = _fdictWorkflow(sRepo, bRecordScripts=False)
    dictEntry, _dictBlocker = _ftPoll(
        dictLegacy, sRepo, _fdictClockTimes(I_SCRIPT_EDITED), sManifest)
    assert dictEntry == {"sStatus": "unchanged", "listStaleArtifacts": []}
    _fnEditScript(sRepo)
    dictEntry, _dictBlocker = _ftPoll(
        _fdictWorkflow(sRepo), sRepo, None, sManifest)
    assert dictEntry["sStatus"] == "modified"
    assert [dictRow["sPath"] for dictRow in dictEntry[
        "listStaleArtifacts"]] == [S_SCRIPT]


@pytest.mark.falsification
def testTheManifestNeverClearsAChangedScriptAtTheGate(sRepo):
    """The Level 1 gate reads the evidence and skips its own shortcut.

    Kills: the gate applying the manifest shortcut to a script the
    content rule found changed and not yet run.
    """
    sManifest = _fsManifestMatchingOutputs()
    dictWorkflow = _fdictWorkflow(sRepo)
    _fnEditScript(sRepo)
    filesPoll = _ffilesSnapshot(dictWorkflow, sRepo, sManifest)
    assert levelGates._fbStepHashesMatchManifest(
        dictWorkflow["listSteps"][I_FIGURE], filesPoll) is True
    _dictEntry, dictBlocker = _ftPoll(dictWorkflow, sRepo, None, sManifest)
    assert _fsScriptStaleHint(dictBlocker) == S_AFTER_OUTPUTS


@pytest.mark.falsification
def testAManifestThatPinsAChangedScriptSuppressesNothing(sRepo):
    """The pinned outputs were made by the script the manifest pinned.

    A sign-off with no script record is on the timestamp rule, which the
    manifest may clear. It clears it when the script is unpinned or
    pinned at its current bytes, and not when the pinned bytes differ.

    Kills: removing the pinned scripts from the manifest comparison.
    """
    dictWorkflow = _fdictWorkflow(sRepo, bRecordScripts=False)
    _fnEditScript(sRepo)
    dictTimes = _fdictClockTimes(I_SCRIPT_EDITED)
    sEdited = _fsSha256(S_SOURCE_EDITED.encode("utf-8"))
    sSigned = _fsSha256(S_SOURCE_SIGNED.encode("utf-8"))
    for sManifest in (_fsManifestMatchingOutputs(),
                      _fsManifestMatchingOutputs(sEdited)):
        assert _ftPoll(dictWorkflow, sRepo, dictTimes, sManifest)[0] == {
            "sStatus": "unchanged", "listStaleArtifacts": []}
    dictEntry, dictBlocker = _ftPoll(
        dictWorkflow, sRepo, dictTimes, _fsManifestMatchingOutputs(sSigned))
    assert dictEntry["sStatus"] == "modified"
    assert _fsScriptStaleHint(dictBlocker) == S_CLOCK_SENTENCE


# ------------------------------------------------------- the sentences


def _fdictStaleSignOff(sRepo):
    """The figure was redrawn differently, and the poll voided the sign-off."""
    dictWorkflow = _fdictWorkflow(sRepo)
    _fnWrite(sRepo, S_FIGURE, BA_FIGURE_REDRAWN, I_FIGURE_REWRITTEN)
    assert fileStatusManager.fbReconcileUserVerificationByContentHash(
        dictWorkflow, _ffilesSnapshot(dictWorkflow, sRepo), sRepo) is True
    assert dictWorkflow["listSteps"][I_FIGURE]["dictVerification"][
        "sUser"] == "stale"
    return dictWorkflow


def _fsShippedReason(dictWorkflow, sRepo):
    filesPoll = _ffilesSnapshot(dictWorkflow, sRepo)
    dictScriptStatus = fileStatusManager._fdictBuildScriptStatus(
        dictWorkflow, {}, None, filesRepo=filesPoll)
    return pipelineRoutes._fdictSignOffByStep(
        dictWorkflow, dictScriptStatus)[str(I_FIGURE)]["sStaleReason"]


@pytest.mark.falsification
def testAStaleSignOffNamesTheScriptThatChanged(sRepo):
    """The blocker and the line beside the sign-off carry one sentence.

    Kills: the stale sign-off's sentence ignoring the changed scripts.
    """
    _fnEditScript(sRepo)
    dictWorkflow = _fdictStaleSignOff(sRepo)
    dictEntry, dictBlocker = _ftPoll(dictWorkflow, sRepo)
    assert dictEntry == {
        "sStatus": "unchanged", "listStaleArtifacts": [],
        "listScriptsChangedSinceSignOff": [S_SCRIPT]}
    assert dictBlocker["sCriterion"] == "attestation-stale"
    assert dictBlocker["sRemediationHint"] == S_SINCE_SIGN_OFF
    assert _fsShippedReason(dictWorkflow, sRepo) == S_SINCE_SIGN_OFF


def testAStaleSignOffWithUnchangedScriptsKeepsItsSentence(sRepo):
    """No script changed, so the sentence names none."""
    dictWorkflow = _fdictStaleSignOff(sRepo)
    _dictEntry, dictBlocker = _ftPoll(dictWorkflow, sRepo)
    assert dictBlocker["sRemediationHint"] == S_OUTPUTS_CHANGED
    assert _fsShippedReason(dictWorkflow, sRepo) == S_OUTPUTS_CHANGED


def testASignOffThatStandsShipsNoStaleReason(sRepo):
    dictWorkflow = _fdictWorkflow(sRepo)
    _fnEditScript(sRepo)
    assert _fsShippedReason(dictWorkflow, sRepo) == ""


# --------------------- the hub's sentence rides with the script status


def _fdictPollResponse(dictWorkflow, sRepo, dictModTimes=None):
    """One poll's answer, built by the poll's own assembly."""
    dictNoReload = {"bReplaced": False, "dictWorkflow": None, "sError": None}
    return pipelineRoutes._fdictBuildPollResponseRest(
        dictWorkflow, dictModTimes or {}, None, dictNoReload, "", {}, sRepo,
        _ffilesSnapshot(dictWorkflow, sRepo), False,
        bVerificationRunning=False, sRunningRecordKind="",
        dictImageCurrency={}, dictImageArchive={},
        dictUnknownFreshnessByStep={}, dictContentVouchedByStep={})


@pytest.mark.falsification
def testTheHubShipsItsScriptStaleSentenceWithTheScriptStatus(sRepo):
    """Another blocker outranks script-stale, and the sentence still ships.

    The figure step's own output is flagged modified, so that criterion
    owns the step's one blocker. The script status carries the sentence
    the script-stale blocker would have carried, for the page to show:
    a page that wrote its own called every cause an edited script.

    Kills: shipping the script status without the gate's sentence.
    """
    dictWorkflow = _fdictWorkflow(sRepo)
    _fnEditScript(sRepo)
    dictWorkflow["listSteps"][I_FIGURE]["dictVerification"][
        "listModifiedFiles"] = [S_FIGURE]
    dictResponse = _fdictPollResponse(dictWorkflow, sRepo)
    assert _fdictBlockerOf(dictResponse["listBlockers"], I_FIGURE)[
        "sCriterion"] == "outputs-modified"
    assert dictResponse["dictScriptStatus"][I_FIGURE][
        "sScriptStaleHint"] == S_AFTER_OUTPUTS
    assert "sScriptStaleHint" not in dictResponse["dictScriptStatus"][0]


@pytest.mark.falsification
def testAStaleDataFileIsNeverCalledAnEditedScript(sRepo):
    """A data file newer than the last test run is named as what it is.

    No script is among the stale rows, so "script edited" would be a
    false cause. The blocker and the shipped sentence are one string.

    Kills: wording every stale row as an edited script.
    """
    dictWorkflow = _fdictWorkflow(sRepo)
    sTable = os.path.join(sRepo, "PrepareData/table.csv")
    filesPoll = _ffilesSnapshot(dictWorkflow, sRepo)
    dictScriptStatus = fileStatusManager._fdictBuildScriptStatus(
        dictWorkflow, {sTable: str(I_FIGURE_REWRITTEN)}, None,
        dictMarkerMtimeByStep={"0": str(I_SIGNED_AT)}, filesRepo=filesPoll)
    assert dictScriptStatus[0]["listStaleArtifacts"] == [
        {"sValidator": "test", "sCategory": "dataFile", "sPath": sTable},
        {"sValidator": "user", "sCategory": "dataFile", "sPath": sTable}]
    sExpected = ("Newer than this step's last test run: table.csv; newer "
                 "than your sign-off: table.csv — re-run the step")
    dictBlocker = _fdictBlockerOf(levelGates.flistLevel1Blockers(
        dictWorkflow, {}, filesPoll, dictScriptStatus), 0)
    assert _fsScriptStaleHint(dictBlocker) == sExpected
    assert levelGates.fdictScriptStatusWithHints(
        dictWorkflow, dictScriptStatus, filesPoll)[0][
            "sScriptStaleHint"] == sExpected


def testAScriptAmongTimestampRowsKeepsTheLongStandingSentence(sRepo):
    """With a script newer than the sign-off, the old sentence stands."""
    dictWorkflow = _fdictWorkflow(sRepo, bRecordScripts=False)
    filesPoll = _ffilesSnapshot(dictWorkflow, sRepo)
    dictScriptStatus = fileStatusManager._fdictBuildScriptStatus(
        dictWorkflow, _fdictClockTimes(I_SCRIPT_EDITED), None,
        filesRepo=filesPoll)
    assert levelGates.fdictScriptStatusWithHints(
        dictWorkflow, dictScriptStatus, filesPoll)[I_FIGURE][
            "sScriptStaleHint"] == S_CLOCK_SENTENCE


def testAClientUpdateCannotMakeAnEditedScriptReadAsRun(sRepo):
    """The reviewer's probe: a PUT carrying only run statistics.

    The update names the edited script at its current bytes with an
    exit code of 0. It passes through the one function every client
    update does, which keeps the stored record (none), so the script
    still awaits a run.
    """
    from vaibify.gui import workflowManager
    dictWorkflow = _fdictWorkflow(sRepo)
    _fnEditScript(sRepo)
    workflowManager.fnUpdateStep(dictWorkflow, I_FIGURE, {"dictRunStats": {
        "iExitCode": 0, "dictScriptHashes": {
            S_SCRIPT: _fsSha256(S_SOURCE_EDITED.encode("utf-8"))}}})
    assert dictWorkflow["listSteps"][I_FIGURE]["dictRunStats"] == {
        "iExitCode": 0}
    dictEntry, dictBlocker = _ftPoll(dictWorkflow, sRepo)
    assert dictEntry["sStatus"] == "modified"
    assert _fsScriptStaleHint(dictBlocker) == S_AFTER_OUTPUTS


# ------------------------------------------------------- the cache key


@pytest.mark.falsification
def testTheLevelOneAnswerMovesWhenOnlyAScriptsBytesChange(sRepo):
    """Same workflow, same repository, same stat map: only the script moved.

    The gate's cache is keyed on what it reads, and the script's bytes
    reach it through the script status alone.

    Kills: dropping the script status from the Level 1 cache key.
    """
    dictWorkflow = _fdictWorkflow(sRepo)
    assert _ftPoll(dictWorkflow, sRepo)[1] is None
    _fnEditScript(sRepo)
    assert _fsScriptStaleHint(
        _ftPoll(copy.deepcopy(dictWorkflow), sRepo)[1]) == S_AFTER_OUTPUTS


# ------------------------------------------- no poll writes a record


def testNoPollGivesAnOldSignOffAScriptRecord(sRepo):
    """A sign-off made before scripts were recorded gains none from a poll.

    The record is made when the researcher signs off; the poll's status
    pass and its content pass both leave an old sign-off as they found it.
    """
    dictWorkflow = _fdictWorkflow(sRepo, bRecordScripts=False)
    _fnEditScript(sRepo)
    _ftPoll(dictWorkflow, sRepo, _fdictClockTimes(I_SCRIPT_EDITED))
    fileStatusManager.fbReconcileUserVerificationByContentHash(
        dictWorkflow, _ffilesSnapshot(dictWorkflow, sRepo), sRepo)
    for dictStep in dictWorkflow["listSteps"]:
        assert "dictUserVerifiedScriptHashes" not in dictStep[
            "dictVerification"]


# --------------------------------------------- what the poll must hash


def testThePollHashesEveryScriptARecordedSignOffNeeds(sRepo):
    """The recorded paths and the commands' scripts, each exactly once."""
    dictWorkflow = _fdictWorkflow(sRepo)
    dictStep = dictWorkflow["listSteps"][I_FIGURE]
    dictStep["dictVerification"]["dictUserVerifiedScriptHashes"][
        "MakeFigure/retired.py"] = "0" * 64
    assert scriptChangeEvidence.flistScriptPathsToHash(dictWorkflow) == [
        S_SCRIPT, "MakeFigure/retired.py"]
    listHashed = pipelineRoutes._flistPollHashRelPaths(
        dictWorkflow, sRepo, "", None)
    assert {S_SCRIPT, "MakeFigure/retired.py"} <= set(listHashed)
    assert scriptChangeEvidence.flistScriptPathsToHash(
        _fdictWorkflow(sRepo, bRecordScripts=False)) == []
