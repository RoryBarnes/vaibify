"""Test status tracking, result recording, and test file management."""

__all__ = ["fbRefreshAggregateTestStates"]

import posixpath

from . import workflowManager
from .pipelineUtils import fsShellQuote


def _fsAbsoluteStepDir(sStepDirectory, sProjectRepoPath):
    """Return container-absolute step dir for path ops in this module."""
    if not sStepDirectory or posixpath.isabs(sStepDirectory):
        return sStepDirectory
    if not sProjectRepoPath:
        return sStepDirectory
    return posixpath.join(sProjectRepoPath, sStepDirectory)


_LIST_TEST_CATEGORIES = workflowManager.T_STRUCTURED_TEST_GROUPS


def _fsBuildPytestCommand(sDirectory, sFilePath):
    """Build a pytest command string for a test file."""
    return (
        f"cd {fsShellQuote(sDirectory)}"
        f" && python -m pytest"
        f" {fsShellQuote(sFilePath)} -v"
    )


def _fnRegisterTestCommand(dictStep, bPassed, sFilePath, sProjectRepoPath=""):
    """Add the pytest run command to the step if the test passed.

    The path is shell-quoted because this command string is persisted
    into ``saTestCommands`` and re-executed on every later test run: an
    unquoted path carrying shell metacharacters would become a stored,
    repeatedly-executed injection.

    A file a declared test category already runs is not registered
    again: the category spells it ``tests/<file>`` from the step
    directory and this command spells it by its full path, so the
    exact-string de-duplication downstream could not see they were one
    test, and every later run executed it twice.
    """
    if not bPassed or _fbACategoryRunsTheFile(
            dictStep, sFilePath, sProjectRepoPath):
        return
    dictStep.setdefault("saTestCommands", [])
    sRunCmd = f"python -m pytest {fsShellQuote(sFilePath)} -v"
    if sRunCmd not in dictStep["saTestCommands"]:
        dictStep["saTestCommands"].append(sRunCmd)


def _fbACategoryRunsTheFile(dictStep, sFilePath, sProjectRepoPath):
    """Return True when a declared test category's file is ``sFilePath``."""
    sTarget = posixpath.normpath(sFilePath)
    for dictCategory in (dictStep.get("dictTests") or {}).values():
        if not isinstance(dictCategory, dict):
            continue
        sCategoryFile = dictCategory.get("sFilePath") or ""
        if not sCategoryFile:
            continue
        if not sCategoryFile.startswith("/"):
            sCategoryFile = posixpath.join(sProjectRepoPath, sCategoryFile)
        if posixpath.normpath(sCategoryFile) == sTarget:
            return True
    return False


def _flistResolveTestCommands(dictStep):
    """Return test commands from structured tests or legacy list."""
    return workflowManager.flistResolveTestCommands(dictStep)


def _fdictBuildTestResponse(bAllPassed, dictCategoryResults):
    """Build the HTTP response dict for a test run."""
    iMaxExitCode = max(
        (d["iExitCode"] for d in dictCategoryResults.values()),
        default=0,
    )
    return {
        "bPassed": bAllPassed,
        "iExitCode": iMaxExitCode,
        "sOutput": "",
        "dictCategoryResults": dictCategoryResults,
    }


def _fnRecordTestResult(dictStep, bPassed, dictWorkflow,
                        iStepIndex):
    """Update verification state after test execution.

    The truth-claim value resolves through the canonical
    ``truthDerivation`` so a fresh in-process run participates in
    the same derivation pattern future L2/L3 truths use.
    """
    from . import truthDerivation
    dictVerification = dictStep.setdefault(
        "dictVerification", {})
    iExitCode = 0 if bPassed else 1
    dictVerification["sUnitTest"] = (
        truthDerivation.fsResolveUnitTestFromExitCode(iExitCode))
    dictVerification.pop("listModifiedFiles", None)
    dictVerification.pop("bUpstreamModified", None)
    if bPassed:
        _fnClearDownstreamUpstreamFlags(
            dictWorkflow, iStepIndex)


def _fnClearDownstreamUpstreamFlags(dictWorkflow, iStepIndex):
    """Clear bUpstreamModified on downstream steps."""
    dictDownstream = workflowManager.fdictBuildDownstreamMap(
        dictWorkflow)
    listSteps = dictWorkflow.get("listSteps", [])
    for iDown in dictDownstream.get(iStepIndex, set()):
        if 0 <= iDown < len(listSteps):
            dictVerify = listSteps[iDown].get(
                "dictVerification", {})
            dictVerify.pop("bUpstreamModified", None)


def _fnRemoveTestFiles(
    connectionDocker, sContainerId, dictStep, iStepIndex,
    sProjectRepoPath="",
):
    """Remove generated test file from the container. Deprecated."""
    from .testGenerator import fsTestFilePath

    sAbsStepDir = _fsAbsoluteStepDir(
        dictStep.get("sDirectory", ""), sProjectRepoPath,
    )
    sPath = fsTestFilePath(sAbsStepDir, iStepIndex)
    connectionDocker.ftResultExecuteCommand(
        sContainerId, f"rm -f {fsShellQuote(sPath)}"
    )


def _fnRemoveTestDirectory(
    connectionDocker, sContainerId, dictStep,
    sProjectRepoPath="",
):
    """Remove the entire tests subdirectory from the container."""
    from .workflowManager import fsTestsDirectory

    sAbsStepDir = _fsAbsoluteStepDir(
        dictStep.get("sDirectory", ""), sProjectRepoPath,
    )
    sTestsDir = fsTestsDirectory(sAbsStepDir)
    connectionDocker.ftResultExecuteCommand(
        sContainerId, f"rm -rf {fsShellQuote(sTestsDir)}"
    )


def _fbCategoryDemandsAResult(dictStep, sCategory, sVerifKey):
    """Return True when the step's unit tests count this category.

    A category with no commands, or one already ``"unnecessary"``,
    demands no result: the fold leaves it out and the poll ignores the
    marker for it, so nothing recorded about it can change the step.
    """
    dictCat = dictStep.get("dictTests", {}).get(sCategory, {})
    if not dictCat.get("saCommands", []):
        return False
    return dictStep.get("dictVerification", {}).get(
        sVerifKey, "untested") != "unnecessary"


def _flistEligibleCategoryStates(dictStep):
    """Return per-category axis values that participate in the aggregate.

    Empty-command and already-``"unnecessary"`` categories are
    excluded so the fold reflects only categories demanding a result.
    """
    dictVerification = dictStep.get("dictVerification", {})
    return [
        dictVerification.get(sVerifKey, "untested")
        for sCategory, sVerifKey in _LIST_TEST_CATEGORIES
        if _fbCategoryDemandsAResult(dictStep, sCategory, sVerifKey)]


def _fnUpdateAggregateTestState(dictStep):
    """Recompute ``sUnitTest`` from per-category axes via the canonical fold."""
    from . import truthDerivation
    dictVerification = dictStep.setdefault("dictVerification", {})
    listStates = _flistEligibleCategoryStates(dictStep)
    dictVerification["sUnitTest"] = (
        truthDerivation.fsAggregateUnitTestFromAxes(listStates))


def fbRefreshAggregateTestStates(dictWorkflow):
    """Recompute every step's ``sUnitTest`` aggregate; return True on change.

    Self-heal hook for persisted state whose aggregate predates the
    canonical fold (e.g. green per-category axes stuck under an
    ``"untested"`` aggregate). Poll-side marker application should
    call this after applying category results so ``state.json``
    corrects itself without requiring a fresh test run.
    """
    bChanged = False
    for dictStep in dictWorkflow.get("listSteps", []) or []:
        if not isinstance(dictStep, dict):
            continue
        if not _flistEligibleCategoryStates(dictStep):
            continue
        sBefore = dictStep.get("dictVerification", {}).get("sUnitTest")
        _fnUpdateAggregateTestState(dictStep)
        if dictStep["dictVerification"].get("sUnitTest") != sBefore:
            bChanged = True
    return bChanged
