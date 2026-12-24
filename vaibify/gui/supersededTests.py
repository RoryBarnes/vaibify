"""Which earlier test files a regeneration replaces, and which of them may go.

A test category counts every category-named file present in the step's
``tests/`` folder. A regeneration writes ``test_<category>_<step>.py``
and repoints the category at it; a file it leaves behind is run by no
command, so its results go out of date and it holds the category at
untested for good.

A regeneration therefore retires what it replaces, and only that. Two
kinds of pair are superseded, each a test file with the standards file
its name pairs with:

1. the pair the step's own declaration named for the category before
   the regeneration, when it is not the pair just written;
2. the unsuffixed pair an older generator wrote (``test_<category>.py``,
   ``<category>_standards.json``).

Any other file of the category is left alone, generated or not: it may
be a benchmark the researcher added on purpose. A superseded pair is
removed only when BOTH its files are vaibify's own unedited output --
the test by its stamped template hash, the standards by their digest.
A file that cannot be read, a pairing that cannot be read off the
names, or an edit keeps the pair, and the generation says which file
was kept and why. A file that is there and holds nothing is there: an
empty test file or standards file keeps its pair like any other file
that is not vaibify's output. Force overwrite widens none of this.

The check is made twice, and the second time by the program that
deletes. The plan records the digest of the bytes it judged. The
removal (``vaibify.docker.confinedRemove``) walks from the project
repository to the tests folder without following a link, re-hashes
each file through the folder it holds open, and unlinks against that
same folder, so the check and the delete act on one directory and a
linked ancestor cannot carry the delete elsewhere. It never unlinks a
file that IS the replacement just written, whatever the two are
called: a declared name that differs from the replacement's only in
case is the replacement on a case-insensitive file system, and that
is decided by identity there, never by spelling here. The kept list is
built from what the program reports, file by file.
"""

import hashlib
import json
import logging
import posixpath

from vaibify.docker import confinedRemove

from . import standardsFiles
from . import templateManager


__all__ = [
    "S_SUPERSEDED_KEPT_KEY",
    "S_SUPERSEDED_REMOVALS_KEY",
    "fbaEncodeSendableRemovals",
    "flistBuildRemovals",
    "fnPlanSupersededRemovals",
    "fnRecordRemovalReport",
    "fsDescribeKeptFiles",
    "fsPairedStandardsName",
]

logger = logging.getLogger("vaibify")

S_SUPERSEDED_REMOVALS_KEY = "listSupersededToRemove"
S_SUPERSEDED_KEPT_KEY = "listSupersededKept"

S_REASON_EDITED = "it is not vaibify's unedited output"
S_REASON_UNSTAMPED = (
    "it carries no vaibify stamp, so vaibify cannot tell whether it was "
    "edited")
S_REASON_STANDARDS_EDITED = "its standards file was edited"
S_REASON_STANDARDS_UNSTAMPED = (
    "its standards file carries no vaibify digest, so vaibify cannot tell "
    "whether it was edited")
S_REASON_STANDARDS_UNREADABLE = (
    "its standards file is empty or cannot be read as standards")
S_REASON_UNREADABLE = "it could not be read"
S_REASON_PAIRING_UNCLEAR = "its standards file could not be identified"
S_REASON_CHANGED_MEANWHILE = "it changed while the tests were regenerated"
S_REASON_NOT_A_FILE = "it is a symbolic link or not a regular file"
S_REASON_FOLDER_NOT_CONFINED = (
    "its folder could not be reached without following a symbolic link")
S_REASON_NOT_REMOVED = "it could not be removed"

# What the confined delete's word for a file means to the researcher.
# A status in neither table reads as "it could not be removed": only a
# status named quiet is ever taken to need no notice.
_T_QUIET_STATUSES = (
    confinedRemove.S_STATUS_REMOVED, confinedRemove.S_STATUS_ABSENT,
    confinedRemove.S_STATUS_SAME_FILE,
    confinedRemove.S_STATUS_KEPT_WITH_ITS_GROUP,
)
_DICT_REASON_OF_STATUS = {
    confinedRemove.S_STATUS_CHANGED: S_REASON_CHANGED_MEANWHILE,
    confinedRemove.S_STATUS_UNREADABLE: S_REASON_UNREADABLE,
    confinedRemove.S_STATUS_NOT_A_FILE: S_REASON_NOT_A_FILE,
    confinedRemove.S_STATUS_REFUSED: S_REASON_FOLDER_NOT_CONFINED,
}

_DICT_CATEGORY_OF_KEY = {
    "dictIntegrity": "integrity",
    "dictQualitative": "qualitative",
    "dictQuantitative": "quantitative",
}


def _fdictCurrentTemplateHashes():
    """Return each category's current template hash."""
    return {
        "integrity": templateManager.fsIntegrityTemplateHash(),
        "qualitative": templateManager.fsQualitativeTemplateHash(),
        "quantitative": templateManager.fsQuantitativeTemplateHash(),
    }


# ---------------------------------------------------------------------------
# Which pairs a regenerated category supersedes
# ---------------------------------------------------------------------------


def fsPairedStandardsName(sTestName, sCategory):
    """Return the standards file name a test file's name pairs with, or ""."""
    sStem = sTestName[:-len(".py")] if sTestName.endswith(".py") else ""
    sPrefix = "test_" + sCategory
    if not sStem.startswith(sPrefix):
        return ""
    return sCategory + "_standards" + sStem[len(sPrefix):] + ".json"


def _fsAbsolutePath(sPath, sProjectRepoPath):
    """Return a declared test path in container-absolute, normal form."""
    if not sPath:
        return ""
    if not posixpath.isabs(sPath):
        sPath = posixpath.join(sProjectRepoPath or "/", sPath)
    return posixpath.normpath(sPath)


def _fdictDeclaredPair(dictDeclared, sCategory, sProjectRepoPath):
    """Return the pair a category declared before, or {} when it named none.

    ``sStandardsPath`` is "" when the names do not pair, or when the
    declaration records a standards file other than the one the test's
    name pairs with: the pairing is then unclear.
    """
    sTestPath = _fsAbsolutePath(
        (dictDeclared or {}).get("sFilePath", ""), sProjectRepoPath)
    if not sTestPath:
        return {}
    sPairedName = fsPairedStandardsName(
        posixpath.basename(sTestPath), sCategory)
    sRecorded = _fsAbsolutePath(
        (dictDeclared or {}).get("sStandardsPath", ""), sProjectRepoPath)
    sStandardsPath = posixpath.join(
        posixpath.dirname(sTestPath), sPairedName) if sPairedName else ""
    if sRecorded and sRecorded != sStandardsPath:
        sStandardsPath = ""
    return {"sTestPath": sTestPath, "sStandardsPath": sStandardsPath}


def _flistSupersededPairs(dictDeclared, sCategory, sNewTestPath,
                          sProjectRepoPath):
    """Return the pairs a regenerated category supersedes, inside its folder.

    The folder is the one the replacement was just written into. A
    declared pair anywhere else is not this regeneration's to remove.
    """
    sTestsDirectory = posixpath.dirname(sNewTestPath)
    listCandidates = [
        _fdictDeclaredPair(dictDeclared, sCategory, sProjectRepoPath),
        {"sTestPath": posixpath.join(
            sTestsDirectory, "test_" + sCategory + ".py"),
         "sStandardsPath": posixpath.join(
            sTestsDirectory, sCategory + "_standards.json")},
    ]
    listPairs = []
    for dictPair in listCandidates:
        if (dictPair and dictPair["sTestPath"] != sNewTestPath
                and posixpath.dirname(dictPair["sTestPath"])
                == sTestsDirectory
                and dictPair["sTestPath"] not in [
                    dictKept["sTestPath"] for dictKept in listPairs]):
            listPairs.append(dict(dictPair, sTestsDirectory=sTestsDirectory))
    return listPairs


# ---------------------------------------------------------------------------
# Whether a superseded pair is vaibify's own, unedited
# ---------------------------------------------------------------------------


def _ftReadFile(connectionDocker, sContainerId, sPath):
    """Return ``(baContent, sProblem)``; ``baContent`` is None when no file is there.

    Absent and empty are different answers. A file that exists and
    holds nothing comes back as ``b""`` and is judged like any other
    file, so it can never be mistaken for one that is not there.
    """
    from vaibify.config.mutationAdmission import fnReRaiseControlPlaneRefusal
    try:
        return (connectionDocker.fbaFetchFile(sContainerId, sPath), "")
    except FileNotFoundError:
        return (None, "")
    except Exception as error:  # noqa: BLE001 -- an unread file is kept
        fnReRaiseControlPlaneRefusal(error)
        logger.warning("superseded test file not read: %s", error)
        return (None, S_REASON_UNREADABLE)


def _fsDecodeOrEmpty(baContent):
    """Return the bytes as text, or "" when they are not UTF-8."""
    try:
        return baContent.decode("utf-8")
    except UnicodeDecodeError:
        return ""


def _fsWhyTestIsNotOurs(baContent, sCategory):
    """Return why a test file is not shown to be vaibify's unedited output.

    A file with no stamp was written before stamping or by hand.
    Nothing in it says which, so its reason claims neither.
    """
    if not templateManager.fbFileCarriesTemplateStamp(
            _fsDecodeOrEmpty(baContent)):
        return S_REASON_UNSTAMPED
    if templateManager.fbStampedFileIsUnmodified(
            _fsDecodeOrEmpty(baContent),
            _fdictCurrentTemplateHashes()[sCategory]):
        return ""
    return S_REASON_EDITED


def _fbTextIsAJsonObject(sText):
    """True when the text parses as JSON and holds an object."""
    try:
        return isinstance(json.loads(sText), dict)
    except (ValueError, TypeError):
        return False


def _fsWhyStandardsAreNotOurs(baStandards):
    """Return why a standards file is not vaibify's unedited output, or "".

    None is "no standards file", which is no obstacle: the test goes
    alone. A file that is there and cannot be read as standards --
    empty, not UTF-8, not a JSON object -- is kept apart from one that
    parses and was edited, because the two ask different things of the
    researcher. One that parses and holds no digest was written before
    digests or by hand, and its reason claims neither.
    """
    if baStandards is None:
        return ""
    sStandards = _fsDecodeOrEmpty(baStandards)
    if not _fbTextIsAJsonObject(sStandards):
        return S_REASON_STANDARDS_UNREADABLE
    if standardsFiles.S_STANDARDS_DIGEST_KEY not in json.loads(sStandards):
        return S_REASON_STANDARDS_UNSTAMPED
    if standardsFiles.fbStandardsTextIsUnmodified(sStandards):
        return ""
    return S_REASON_STANDARDS_EDITED


def _fdictJudgePair(connectionDocker, sContainerId, dictPair, sCategory):
    """Return what to do with one superseded pair.

    ``{}`` when no test file is there; a removal carrying the digest of
    each file judged unedited; or ``{"sKeptBecause": reason}``. A test
    file that exists and holds nothing is a file, and is kept.
    """
    baTest, sProblem = _ftReadFile(
        connectionDocker, sContainerId, dictPair["sTestPath"])
    if baTest is None and not sProblem:
        return {}
    sProblem = sProblem or _fsWhyTestIsNotOurs(baTest, sCategory)
    if not sProblem and not dictPair["sStandardsPath"]:
        sProblem = S_REASON_PAIRING_UNCLEAR
    if sProblem:
        return {"sKeptBecause": sProblem}
    baStandards, sProblem = _ftReadFile(
        connectionDocker, sContainerId, dictPair["sStandardsPath"])
    sProblem = sProblem or _fsWhyStandardsAreNotOurs(baStandards)
    if sProblem:
        return {"sKeptBecause": sProblem}
    return {"listFiles": _flistDigestedFiles(dictPair, baTest, baStandards)}


def _flistDigestedFiles(dictPair, baTest, baStandards):
    """Return ``[{sPath, sSha256}]`` for the files of a pair that exist."""
    listFiles = [{"sPath": dictPair["sTestPath"],
                  "sSha256": hashlib.sha256(baTest).hexdigest()}]
    if baStandards is not None:
        listFiles.append({
            "sPath": dictPair["sStandardsPath"],
            "sSha256": hashlib.sha256(baStandards).hexdigest()})
    return listFiles


# ---------------------------------------------------------------------------
# The plan a generation carries, and its settlement before the delete
# ---------------------------------------------------------------------------


def _fbCategoryWasWritten(dictCategory):
    """True when a generation result holds a replacement that was written."""
    return (isinstance(dictCategory, dict)
            and bool(dictCategory.get("sFilePath"))
            and not dictCategory.get("sError")
            and not dictCategory.get("sNotApplicableReason")
            and not dictCategory.get("bNeedsOverwriteConfirm"))


def _fsNormalRoot(sProjectRepoPath):
    """Return the project repository in normal form, or "" when there is none."""
    return posixpath.normpath(sProjectRepoPath) if sProjectRepoPath else ""


def _flistNamesOfTheReplacement(dictCategory):
    """Return the file names of the pair a generation just wrote."""
    return [
        posixpath.basename(dictCategory[sKey])
        for sKey in ("sFilePath", "sStandardsPath") if dictCategory.get(sKey)]


def _fnPlanOneCategory(connectionDocker, sContainerId, dictCategory,
                       dictDeclared, sCategory, sProjectRepoPath):
    """Record on a written category the pairs to remove and the ones kept.

    Each removal carries the project repository it is confined to and
    the names of the replacement, which the delete protects by identity.
    """
    listRemovals, listKept = [], []
    for dictPair in _flistSupersededPairs(
            dictDeclared, sCategory,
            posixpath.normpath(dictCategory["sFilePath"]), sProjectRepoPath):
        dictVerdict = _fdictJudgePair(
            connectionDocker, sContainerId, dictPair, sCategory)
        if dictVerdict.get("listFiles"):
            listRemovals.append({
                "sRoot": _fsNormalRoot(sProjectRepoPath),
                "sTestsDirectory": dictPair["sTestsDirectory"],
                "listProtectedNames": _flistNamesOfTheReplacement(
                    dictCategory),
                "listFiles": dictVerdict["listFiles"]})
        elif dictVerdict.get("sKeptBecause"):
            listKept.append({
                "sFile": posixpath.basename(dictPair["sTestPath"]),
                "sReason": dictVerdict["sKeptBecause"]})
    dictCategory[S_SUPERSEDED_REMOVALS_KEY] = listRemovals
    dictCategory[S_SUPERSEDED_KEPT_KEY] = listKept


def fnPlanSupersededRemovals(
    connectionDocker, sContainerId, dictWorkflow, iStepIndex, dictResult,
):
    """Plan, on each category a generation wrote, what it supersedes.

    Called after the replacement is written and before the step's
    declaration is repointed, so the step still names the pair being
    replaced. Reads only; nothing is removed here. A plan that cannot
    be made plans nothing: the generation it follows has already
    landed, and a file left in place is named by the category row.
    """
    from vaibify.config.mutationAdmission import fnReRaiseControlPlaneRefusal
    listSteps = (dictWorkflow or {}).get("listSteps", []) or []
    if not isinstance(dictResult, dict) or not (
            0 <= iStepIndex < len(listSteps)):
        return
    dictTests = listSteps[iStepIndex].get("dictTests") or {}
    for sKey, sCategory in _DICT_CATEGORY_OF_KEY.items():
        if not _fbCategoryWasWritten(dictResult.get(sKey)):
            continue
        try:
            _fnPlanOneCategory(
                connectionDocker, sContainerId, dictResult[sKey],
                dictTests.get(sKey), sCategory,
                dictWorkflow.get("sProjectRepoPath", ""))
        except Exception as error:  # noqa: BLE001 -- see the docstring
            fnReRaiseControlPlaneRefusal(error)
            logger.warning("superseded tests not planned: %s", error)


def _fbPathIsInsideDirectory(sPath, sDirectory):
    """True when a path names a file directly inside the directory."""
    return (bool(sDirectory) and posixpath.isabs(sPath)
            and posixpath.normpath(sPath) == sPath
            and posixpath.dirname(sPath) == sDirectory)


def _fdictRemovalOfPlan(dictPlanned):
    """Return the confined removal for one planned pair, or {}.

    A planned path is turned into a name inside the tests folder, so a
    path that is not directly inside that folder is refused here: its
    name would otherwise point at some other file.
    """
    sDirectory = dictPlanned.get("sTestsDirectory", "")
    listFiles = dictPlanned.get("listFiles") or []
    if not all(_fbPathIsInsideDirectory(dictFile["sPath"], sDirectory)
               and dictFile.get("sSha256") for dictFile in listFiles):
        return {}
    return confinedRemove.fdictBuildRemoval(
        dictPlanned.get("sRoot", ""), sDirectory,
        [(posixpath.basename(dictFile["sPath"]), dictFile["sSha256"])
         for dictFile in listFiles],
        dictPlanned.get("listProtectedNames") or [])


def _flistRemovalsOfUnjudgedPaths(listUnjudgedPaths, sProjectRepoPath):
    """Return one confined removal per file recorded without a digest.

    The files of a category that became N/A: the generator judged them
    when it planned and recorded no digest, so the delete confines them
    by the walk and the file type and cannot re-read their bytes.
    """
    listRemovals = []
    for sPath in listUnjudgedPaths or []:
        sNormalPath = posixpath.normpath(sPath)
        dictRemoval = confinedRemove.fdictBuildRemoval(
            _fsNormalRoot(sProjectRepoPath), posixpath.dirname(sNormalPath),
            [(posixpath.basename(sNormalPath), None)])
        listRemovals.append(dictRemoval or {"listFiles": [
            {"sName": posixpath.basename(sNormalPath), "sSha256": None}]})
    return listRemovals


def flistBuildRemovals(dictResult, listUnjudgedPaths, sProjectRepoPath):
    """Take the plan off a generation's result; return the removals to run.

    The plan never reaches the workflow document. Each removal is one
    group for ``confinedRemove``: a superseded pair, or one file of a
    category that became N/A. A group that cannot be stated safely
    carries no folder; it is never sent and its files are reported as
    not removed. ``dictResult`` keeps the list of files the plan
    already decided to keep.
    """
    listRemovals, listKept = [], []
    for sKey in _DICT_CATEGORY_OF_KEY:
        dictCategory = dictResult.get(sKey)
        if not isinstance(dictCategory, dict):
            continue
        listKept.extend(dictCategory.pop(S_SUPERSEDED_KEPT_KEY, []))
        for dictPlanned in dictCategory.pop(S_SUPERSEDED_REMOVALS_KEY, []):
            listRemovals.append(_fdictRemovalOfPlan(dictPlanned) or {
                "listFiles": [
                    {"sName": posixpath.basename(dictFile["sPath"])}
                    for dictFile in dictPlanned.get("listFiles") or []]})
    dictResult[S_SUPERSEDED_KEPT_KEY] = listKept
    return listRemovals + _flistRemovalsOfUnjudgedPaths(
        listUnjudgedPaths, sProjectRepoPath)


def _flistSendableRemovals(listRemovals):
    """Return the removals that name a folder, which are the ones sent."""
    return [dictRemoval for dictRemoval in listRemovals
            if dictRemoval.get("sDirectory")]


def fbaEncodeSendableRemovals(listRemovals):
    """Return the confined delete's request, or ``b""`` when nothing is sent."""
    listSent = _flistSendableRemovals(listRemovals)
    return confinedRemove.fbaEncodeRemoveRequest(listSent) if listSent else b""


def fnRecordRemovalReport(dictResult, listRemovals, tExecResult):
    """Add to the kept list every file the confined delete did not remove.

    Built from the program's own report, never from an assumption: a
    file the report does not account for was not removed, and
    ``tExecResult`` is None when nothing was run. A file that was
    removed, was already gone, or is the replacement itself needs no
    notice; in a group, only the file that held the group back is
    named.
    """
    iterReported = iter(confinedRemove.flistParseRemoveReport(
        tExecResult, _flistSendableRemovals(listRemovals)))
    listKept = dictResult.setdefault(S_SUPERSEDED_KEPT_KEY, [])
    for dictRemoval in listRemovals:
        listStatuses = (
            next(iterReported) if dictRemoval.get("sDirectory")
            else [confinedRemove.S_STATUS_NOT_REPORTED]
            * len(dictRemoval["listFiles"]))
        listKept.extend(
            {"sFile": dictFile["sName"], "sReason": _DICT_REASON_OF_STATUS.get(
                sStatus, S_REASON_NOT_REMOVED)}
            for dictFile, sStatus in zip(dictRemoval["listFiles"], listStatuses)
            if sStatus not in _T_QUIET_STATUSES)


def fsDescribeKeptFiles(listKept):
    """Return the sentence naming each superseded file that was kept, or ""."""
    if not listKept:
        return ""
    return (
        "Kept " + "; ".join(
            f"{dictKept['sFile']} ({dictKept['sReason']})"
            for dictKept in listKept)
        + ". An earlier test file the regenerated tests replace stays in "
        "the tests folder; delete it if it is obsolete.")
