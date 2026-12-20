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
was kept and why. Force overwrite widens none of this.

The check is made twice. The plan records the bytes it judged; the
removal re-reads each file immediately before deleting and keeps any
pair whose bytes have moved since. Every path is confined to the
directory the replacement was just written into.
"""

import hashlib
import logging
import posixpath

from . import standardsFiles
from . import templateManager


__all__ = [
    "S_SUPERSEDED_KEPT_KEY",
    "S_SUPERSEDED_REMOVALS_KEY",
    "flistSettleSupersededRemovals",
    "fnNoteFilesStillPresent",
    "fnPlanSupersededRemovals",
    "fsBuildRemoveCommand",
    "fsDescribeKeptFiles",
]

logger = logging.getLogger("vaibify")

S_SUPERSEDED_REMOVALS_KEY = "listSupersededToRemove"
S_SUPERSEDED_KEPT_KEY = "listSupersededKept"

S_REASON_EDITED = "it is not vaibify's unedited output"
S_REASON_STANDARDS_EDITED = "its standards file was edited"
S_REASON_UNREADABLE = "it could not be read"
S_REASON_PAIRING_UNCLEAR = "its standards file could not be identified"
S_REASON_CHANGED_MEANWHILE = "it changed while the tests were regenerated"
S_REASON_NOT_REMOVED = "it could not be removed"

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


def _fsPairedStandardsName(sTestName, sCategory):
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
    sPairedName = _fsPairedStandardsName(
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
    """Return ``(baContent, sProblem)``; both empty when the file is absent."""
    from vaibify.config.mutationAdmission import fnReRaiseControlPlaneRefusal
    try:
        return (connectionDocker.fbaFetchFile(sContainerId, sPath), "")
    except FileNotFoundError:
        return (b"", "")
    except Exception as error:  # noqa: BLE001 -- an unread file is kept
        fnReRaiseControlPlaneRefusal(error)
        logger.warning("superseded test file not read: %s", error)
        return (b"", S_REASON_UNREADABLE)


def _fsDecodeOrEmpty(baContent):
    """Return the bytes as text, or "" when they are not UTF-8."""
    try:
        return baContent.decode("utf-8")
    except UnicodeDecodeError:
        return ""


def _fsWhyTestIsNotOurs(baContent, sCategory):
    """Return why a test file is not vaibify's unedited output, or ""."""
    if templateManager.fbStampedFileIsUnmodified(
            _fsDecodeOrEmpty(baContent),
            _fdictCurrentTemplateHashes()[sCategory]):
        return ""
    return S_REASON_EDITED


def _fdictJudgePair(connectionDocker, sContainerId, dictPair, sCategory):
    """Return what to do with one superseded pair.

    ``{}`` when its test file is absent; a removal carrying the digest
    of each file judged unedited; or ``{"sKeptBecause": reason}``.
    """
    baTest, sProblem = _ftReadFile(
        connectionDocker, sContainerId, dictPair["sTestPath"])
    if not baTest and not sProblem:
        return {}
    sProblem = sProblem or _fsWhyTestIsNotOurs(baTest, sCategory)
    if not sProblem and not dictPair["sStandardsPath"]:
        sProblem = S_REASON_PAIRING_UNCLEAR
    if sProblem:
        return {"sKeptBecause": sProblem}
    baStandards, sProblem = _ftReadFile(
        connectionDocker, sContainerId, dictPair["sStandardsPath"])
    if not sProblem and baStandards and not (
            standardsFiles.fbStandardsTextIsUnmodified(
                _fsDecodeOrEmpty(baStandards))):
        sProblem = S_REASON_STANDARDS_EDITED
    if sProblem:
        return {"sKeptBecause": sProblem}
    return {"listFiles": _flistDigestedFiles(dictPair, baTest, baStandards)}


def _flistDigestedFiles(dictPair, baTest, baStandards):
    """Return ``[{sPath, sSha256}]`` for the files of a pair that exist."""
    listFiles = [{"sPath": dictPair["sTestPath"],
                  "sSha256": hashlib.sha256(baTest).hexdigest()}]
    if baStandards:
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


def _fnPlanOneCategory(connectionDocker, sContainerId, dictCategory,
                       dictDeclared, sCategory, sProjectRepoPath):
    """Record on a written category the pairs to remove and the ones kept."""
    listRemovals, listKept = [], []
    for dictPair in _flistSupersededPairs(
            dictDeclared, sCategory,
            posixpath.normpath(dictCategory["sFilePath"]), sProjectRepoPath):
        dictVerdict = _fdictJudgePair(
            connectionDocker, sContainerId, dictPair, sCategory)
        if dictVerdict.get("listFiles"):
            listRemovals.append({
                "sTestsDirectory": dictPair["sTestsDirectory"],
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


def _fsWhyRemovalNoLongerHolds(connectionDocker, sContainerId, dictRemoval):
    """Return why a planned removal must be kept after all, or ""."""
    for dictFile in dictRemoval["listFiles"]:
        if not _fbPathIsInsideDirectory(
                dictFile["sPath"], dictRemoval["sTestsDirectory"]):
            return S_REASON_NOT_REMOVED
        baContent, sProblem = _ftReadFile(
            connectionDocker, sContainerId, dictFile["sPath"])
        if sProblem:
            return sProblem
        if hashlib.sha256(baContent).hexdigest() != dictFile["sSha256"]:
            return S_REASON_CHANGED_MEANWHILE
    return ""


def flistSettleSupersededRemovals(connectionDocker, sContainerId, dictResult):
    """Re-check every planned removal NOW; return the removals still due.

    Takes the plan off each category, so it never reaches the workflow
    document. A pair whose bytes moved since the plan judged them joins
    the kept list, which ``dictResult`` then carries at its top level
    for the response to describe. Each returned removal is
    ``{sTestsDirectory, listFiles}``.
    """
    listDue, listKept = [], []
    for sKey in _DICT_CATEGORY_OF_KEY:
        dictCategory = dictResult.get(sKey)
        if not isinstance(dictCategory, dict):
            continue
        listKept.extend(dictCategory.pop(S_SUPERSEDED_KEPT_KEY, []))
        for dictRemoval in dictCategory.pop(S_SUPERSEDED_REMOVALS_KEY, []):
            sProblem = _fsWhyRemovalNoLongerHolds(
                connectionDocker, sContainerId, dictRemoval)
            if sProblem:
                listKept.append({"sFile": posixpath.basename(
                    dictRemoval["listFiles"][0]["sPath"]),
                    "sReason": sProblem})
            else:
                listDue.append(dictRemoval)
    dictResult[S_SUPERSEDED_KEPT_KEY] = listKept
    return listDue


def fnNoteFilesStillPresent(
    connectionDocker, sContainerId, dictResult, listRemovals,
):
    """Add to the kept list every due file the delete left in place.

    The delete refuses a symbolic link and reports nothing, so what was
    removed is read back rather than assumed.
    """
    listPaths = [dictFile["sPath"] for dictRemoval in listRemovals
                 for dictFile in dictRemoval["listFiles"]]
    if not listPaths:
        return
    listExists = connectionDocker.flistContainerPathsExist(
        sContainerId, listPaths)
    dictResult.setdefault(S_SUPERSEDED_KEPT_KEY, []).extend(
        {"sFile": posixpath.basename(sPath), "sReason": S_REASON_NOT_REMOVED}
        for sPath, bExists in zip(listPaths, listExists) if bExists)


def fsBuildRemoveCommand(listPlainPaths, listRemovals, fsQuote):
    """Return the shell command deleting every retired file, or "".

    ``listPlainPaths`` are removed as they always were. Each superseded
    file is guarded in the shell that deletes it: neither the tests
    folder nor the file may be a symbolic link, so a link planted after
    the check cannot carry the delete somewhere else.
    """
    listParts = []
    if listPlainPaths:
        listParts.append("rm -f -- " + " ".join(
            fsQuote(sPath) for sPath in listPlainPaths))
    for dictRemoval in listRemovals:
        sDirectory = fsQuote(dictRemoval["sTestsDirectory"])
        for dictFile in dictRemoval["listFiles"]:
            sPath = fsQuote(dictFile["sPath"])
            listParts.append(
                f"{{ [ ! -L {sDirectory} ] && [ ! -L {sPath} ] && "
                f"rm -f -- {sPath}; }}")
    return " ; ".join(listParts)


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
