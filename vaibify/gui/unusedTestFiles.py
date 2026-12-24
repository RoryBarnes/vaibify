"""Test files no command runs, and their removal at the researcher's word.

A step's tests folder can hold a test file none of its test commands
names: an earlier copy left beside its regenerated successor, a tier's
old file after the tier became not applicable, a file written by hand
and never registered. The hub names such files on the tier's row; this
module decides which of them a researcher may delete, and says what
the delete did.

A file may go only when it is PROVEN that no test command names it
(``testCommandCoverage`` answers not-declared). A file whose coverage
cannot be read might be the one a command runs, so it is refused, and
so is anything that is not a test file. The page offers only files the
hub named, and the hub checks again here, against the step as it is
now, because the page's list may be a poll old.

A test file goes with the standards file its name pairs with
(``supersededTests.fsPairedStandardsName``), unless a category of the
step declares that standards file. The pair is one group: the confined
delete removes both or neither. No digest is recorded, because the
researcher asked for the file by name, not for particular bytes; the
walk and the file type still confine it, and a file a command names,
or a declared standards file, is never removed even if it is the same
file under another spelling.
"""

import posixpath

from vaibify.docker import confinedRemove

from . import testCommandCoverage
from .supersededTests import fsPairedStandardsName

__all__ = [
    "S_REFUSAL_NOT_UNUSED",
    "fdictDescribeOutcome",
    "fdictPlanRemoval",
    "fsDescribeRefusal",
]

S_REFUSAL_NOT_UNUSED = "not-an-unused-test-file"

T_TEST_CATEGORIES = ("integrity", "qualitative", "quantitative")

S_REASON_NOT_A_TEST_FILE = "it is not a test file"
S_REASON_NAMED_BY_A_COMMAND = "a test command names it"
S_REASON_COVERAGE_UNKNOWN = (
    "vaibify cannot tell whether a test command runs it")
S_REASON_FOLDER_NOT_PLACED = "its step's tests folder could not be placed"

_DICT_REASON_OF_STATUS = {
    confinedRemove.S_STATUS_SAME_FILE:
        "it is the same file as one the step's tests use",
    confinedRemove.S_STATUS_NOT_A_FILE:
        "it is a symbolic link or not a regular file",
    confinedRemove.S_STATUS_CHANGED: "it changed while it was being removed",
    confinedRemove.S_STATUS_REFUSED:
        "its folder could not be reached without following a link",
    confinedRemove.S_STATUS_UNSUPPORTED:
        "this Python cannot remove files without following links",
    confinedRemove.S_STATUS_KEPT_WITH_ITS_GROUP:
        "the file paired with it could not be removed",
}
S_REASON_NOT_REMOVED = "it could not be removed"

_T_GONE_STATUSES = (confinedRemove.S_STATUS_REMOVED,
                    confinedRemove.S_STATUS_ABSENT)


def _fsCategoryOfTestName(sName):
    """Return the category a ``test_<category>...py`` name declares, or ""."""
    for sCategory in T_TEST_CATEGORIES:
        if sName.startswith("test_" + sCategory) and sName.endswith(".py"):
            return sCategory
    return ""


def _fbIsPlainName(sName):
    return (isinstance(sName, str) and sName not in ("", ".", "..")
            and "/" not in sName and "\\" not in sName and "\x00" not in sName)


def _fsetDeclaredStandardsNames(dictStep):
    """Return the base names of the standards files the step's categories declare."""
    setNames = set()
    for dictCategory in (dictStep.get("dictTests") or {}).values():
        if isinstance(dictCategory, dict) and dictCategory.get("sStandardsPath"):
            setNames.add(posixpath.basename(dictCategory["sStandardsPath"]))
    return setNames


def _fsWhyNotRemovable(sName, sCoverage):
    """Return why a requested name may not be deleted, or "" when it may."""
    if not _fbIsPlainName(sName) or not _fsCategoryOfTestName(sName):
        return S_REASON_NOT_A_TEST_FILE
    if sCoverage == testCommandCoverage.S_COVERAGE_DECLARED:
        return S_REASON_NAMED_BY_A_COMMAND
    if sCoverage != testCommandCoverage.S_COVERAGE_NOT_DECLARED:
        return S_REASON_COVERAGE_UNKNOWN
    return ""


def _fsTestsDirectory(dictStep, sProjectRepoPath):
    """Return the step's tests folder, absolute and normal, or ""."""
    sRoot = posixpath.normpath(sProjectRepoPath or "/")
    sDirectory = dictStep.get("sDirectory") or ""
    if not sDirectory:
        return ""
    return posixpath.normpath(posixpath.join(sRoot, sDirectory, "tests"))


def _flistGroupOfTest(sName, setDeclaredStandards):
    """Return the names removed together: the test file and its unclaimed pair."""
    sPaired = fsPairedStandardsName(sName, _fsCategoryOfTestName(sName))
    if sPaired and sPaired not in setDeclaredStandards:
        return [sName, sPaired]
    return [sName]


def fdictPlanRemoval(dictStep, listTestFileNames, sProjectRepoPath):
    """Return ``{"listRemovals", "listRefused"}`` for the requested names.

    One removal per test file, holding it and its unclaimed standards
    pair. ``listRefused`` names every requested file that may not go,
    with the reason; a caller refuses the whole request when it is not
    empty, because the page offered only files it may delete.
    """
    listNames = list(dict.fromkeys(listTestFileNames or []))
    dictCoverage = testCommandCoverage.fdictCoverageOfTestFiles(
        dictStep, [s for s in listNames if _fbIsPlainName(s)], sProjectRepoPath)
    listRefused = []
    for sName in listNames:
        sReason = _fsWhyNotRemovable(sName, dictCoverage.get(sName))
        if sReason:
            listRefused.append({"sFile": str(sName), "sReason": sReason})
    if listRefused or not listNames:
        return {"listRemovals": [], "listRefused": listRefused}
    return _fdictBuildRemovals(dictStep, listNames, sProjectRepoPath)


def _fdictBuildRemovals(dictStep, listNames, sProjectRepoPath):
    """Return one confined removal per requested test file, or a refusal."""
    sTestsDirectory = _fsTestsDirectory(dictStep, sProjectRepoPath)
    setDeclaredStandards = _fsetDeclaredStandardsNames(dictStep)
    listProtected = sorted(
        testCommandCoverage.fsetTestFilesCommandsName(dictStep)
        | setDeclaredStandards)
    listRemovals = [
        confinedRemove.fdictBuildRemoval(
            posixpath.normpath(sProjectRepoPath or "/"), sTestsDirectory,
            [(sMember, None) for sMember in
             _flistGroupOfTest(sName, setDeclaredStandards)],
            listProtected)
        for sName in listNames]
    if not all(listRemovals):
        return {"listRemovals": [], "listRefused": [
            {"sFile": sName, "sReason": S_REASON_FOLDER_NOT_PLACED}
            for sName in listNames]}
    return {"listRemovals": listRemovals, "listRefused": []}


def fsDescribeRefusal(listRefused):
    """Return the refusal's sentence, naming each file and why it stays."""
    return ("Nothing was deleted. " + "; ".join(
        f"{dictRefused['sFile']} cannot be deleted here: "
        f"{dictRefused['sReason']}" for dictRefused in listRefused) + ".")


def _fsJoinNames(listNames):
    if len(listNames) <= 1:
        return "".join(listNames)
    return ", ".join(listNames[:-1]) + " and " + listNames[-1]


def _fsDescribeRemoved(listRemoved, sStepLabel):
    if not listRemoved:
        return ""
    return (f"Deleted {_fsJoinNames(listRemoved)} from step {sStepLabel}'s "
            "tests folder.")


def _fsDescribeKept(listKept):
    if not listKept:
        return ""
    return "Kept " + "; ".join(
        f"{dictKept['sFile']} ({dictKept['sReason']})"
        for dictKept in listKept) + "."


def fdictDescribeOutcome(listRemovals, tExecResult, sStepLabel):
    """Return ``{"listRemoved", "listKept", "sMessage"}`` from the program's report.

    A file the report does not account for was not removed, and a file
    already gone is counted as gone: the folder no longer holds it.
    """
    listReports = confinedRemove.flistParseRemoveReport(
        tExecResult, listRemovals)
    listRemoved, listKept = [], []
    for dictRemoval, listStatuses in zip(listRemovals, listReports):
        for dictFile, sStatus in zip(dictRemoval["listFiles"], listStatuses):
            if sStatus == confinedRemove.S_STATUS_REMOVED:
                listRemoved.append(dictFile["sName"])
            elif sStatus not in _T_GONE_STATUSES:
                listKept.append({"sFile": dictFile["sName"], "sReason":
                                 _DICT_REASON_OF_STATUS.get(
                                     sStatus, S_REASON_NOT_REMOVED)})
    sMessage = " ".join(s for s in (
        _fsDescribeRemoved(listRemoved, sStepLabel),
        _fsDescribeKept(listKept)) if s)
    return {"listRemoved": listRemoved, "listKept": listKept,
            "sMessage": sMessage or "Nothing needed deleting."}
