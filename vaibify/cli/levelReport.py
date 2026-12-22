"""Report a project's PROOF level and what blocks the next one.

The dashboard has always been able to answer "what level is this
project at, and what is stopping it?" — the poll computes it on every
tick — but nothing on the host could, so a script had to open a browser
to find out. This module answers the same question from the same gates
(``vaibify.reproducibility.levelGates``), so the CLI and the dashboard
can never disagree about a level.

One honest difference: the dashboard polls file modification times and
therefore also evaluates the ``script-stale`` L1 criterion. Reading the
container once, as the CLI does, has no mtime history, so that criterion
is not evaluated here — exactly as the boolean gate ``fbAtLeastLevel1``
itself behaves when called without a script-status map. The payload says
so in ``listUnevaluatedCriteria`` rather than letting a caller read the
silence as a pass.

The undeclared-dependency scan is the other thing a hub knows that the
container does not hold: a hub keeps each step's scan in its memory,
which no host command can read, and a step with no scan makes no claim.
A report built on an unscanned workflow therefore said nothing about
undeclared dependencies, and did not say that it said nothing. The scan
is a reading of the scripts as they are, so this command makes one
(``fnScanDependenciesNow``) and reports each step's state. Being made
now, it can differ from a hub whose own scan is older. A workflow that
reaches the report unscanned lists the criterion as unevaluated.
"""

import click


LIST_UNEVALUATED_CRITERIA = ["script-stale"]
S_UNSCANNED_CRITERION = "dependency-unreconciled"
S_DEPENDENCY_NOT_SCANNED = "not-scanned"

_DICT_LEVEL_NAMES = {
    0: "Sandbox",
    1: "Self-Consistent",
    2: "Published",
    3: "Reproducible",
}


def ftLoadContainerLevelInputs(connectionDocker, sContainerName):
    """Return ``(dictWorkflow, filesRepo)`` for the container's project.

    Raises ``LookupError`` when the container holds no vaibify project,
    or holds one that is not inside a git project repo — a workflow
    outside a repo has no level, and saying so beats reporting zero.
    """
    from vaibify.gui.workflowManager import (
        fdictLoadWorkflowFromContainer, flistFindWorkflowsInContainer,
    )
    from vaibify.reproducibility.repoFiles import ContainerRepoFiles
    listWorkflows = flistFindWorkflowsInContainer(
        connectionDocker, sContainerName,
    )
    if not listWorkflows:
        raise LookupError("No vaibify project found in the container.")
    dictFound = listWorkflows[0]
    dictWorkflow = fdictLoadWorkflowFromContainer(
        connectionDocker, sContainerName, dictFound["sPath"],
    )
    dictWorkflow["sProjectRepoPath"] = dictFound["sProjectRepoPath"]
    fnScanDependenciesNow(connectionDocker, sContainerName, dictWorkflow)
    return dictWorkflow, ContainerRepoFiles(
        connectionDocker, sContainerName, dictFound["sProjectRepoPath"],
    )


def fnScanDependenciesNow(connectionDocker, sContainerName, dictWorkflow):
    """Annotate each step with a dependency scan made by THIS command.

    The scan and the annotation are the hub's own
    (``stepDependencyScan``), so the gate reads this scan exactly as it
    reads a hub's. A scan that dies marks every step FAILED, which the
    gate reports as not current, in the failure's own words, never as
    clean. A control-plane refusal is not a failed read: it passes on,
    and the report is unavailable for the reason the refusal gives.
    """
    import asyncio
    from vaibify.config.mutationAdmission import fnReRaiseControlPlaneRefusal
    from vaibify.gui import stepDependencyScan
    try:
        dictScanByStepId = asyncio.run(
            stepDependencyScan.fdictScanWorkflowDependencies(
                {"docker": connectionDocker}, sContainerName, dictWorkflow))
    except Exception as error:  # noqa: BLE001 -- reported, never swallowed
        fnReRaiseControlPlaneRefusal(error)
        dictScanByStepId = stepDependencyScan.fdictFailEveryStep(
            dictWorkflow, error)
    stepDependencyScan.fnApplyScanToWorkflow(dictWorkflow, dictScanByStepId)


def _flistBuildStepReports(
    dictWorkflow, dictStepStates, dictDependencyStates=None,
):
    """Return one per-step row: its three level cells and its scan state.

    ``dictDependencyScan`` is the gate's own verdict on the step's scan
    (``reconciled``, ``unreconciled`` or ``not-current``, with its
    findings and reason), or ``not-scanned`` for a step no scan covered,
    about which nothing is claimed.
    """
    from vaibify.gui.pipelineUtils import fsLabelFromStepIndex
    listReports = []
    for iStepIndex, dictStep in enumerate(
        dictWorkflow.get("listSteps", []) or []
    ):
        dictCells = dictStepStates.get(iStepIndex, {})
        listReports.append({
            "iStepIndex": iStepIndex,
            "sLabel": dictStep.get("sLabel")
            or fsLabelFromStepIndex(dictWorkflow, iStepIndex),
            "sName": dictStep.get("sName", ""),
            "dictLevelStates": dictCells,
            "dictDependencyScan": (dictDependencyStates or {}).get(
                iStepIndex, {"sState": S_DEPENDENCY_NOT_SCANNED}),
        })
    return listReports


def _flistUnevaluatedCriteria(dictDependencyStates):
    """Return the Level 1 criteria this report could not evaluate.

    Script staleness always. The undeclared-dependency criterion too
    when no step was scanned: the gate makes no claim about an
    unscanned step, and silence must not read as a pass.
    """
    listCriteria = list(LIST_UNEVALUATED_CRITERIA)
    if not dictDependencyStates:
        listCriteria.append(S_UNSCANNED_CRITERION)
    return listCriteria


def fdictBuildLevelReport(dictWorkflow, filesRepo, bHostProject=False):
    """Return the PROOF level, the three blocker lists, and per-step cells."""
    from vaibify.reproducibility.levelGates import (
        _fdictDependencyStatesByStep,
        fdictComputeStepLevelStates, fiProofLevel, flistLevel1Blockers,
        flistLevel2Blockers, flistLevel3Blockers,
    )
    dictDependencyStates = _fdictDependencyStatesByStep(
        dictWorkflow, filesRepo)
    listLevel1Blockers = flistLevel1Blockers(dictWorkflow, {}, filesRepo)
    listLevel2Blockers = flistLevel2Blockers(dictWorkflow, filesRepo)
    listLevel3Blockers = flistLevel3Blockers(
        dictWorkflow, filesRepo, bHostProject,
    )
    iLevel = fiProofLevel(
        dictWorkflow, filesRepo, bHostProject=bHostProject,
    )
    return {
        "sWorkflowName": dictWorkflow.get("sWorkflowName", ""),
        "sProjectRepoPath": dictWorkflow.get("sProjectRepoPath", ""),
        "iProofLevel": iLevel,
        "sProofLevelName": _DICT_LEVEL_NAMES.get(iLevel, "unknown"),
        "listLevel1Blockers": listLevel1Blockers,
        "listLevel2Blockers": listLevel2Blockers,
        "listLevel3Blockers": listLevel3Blockers,
        "listSteps": _flistBuildStepReports(
            dictWorkflow,
            fdictComputeStepLevelStates(
                dictWorkflow, listLevel1Blockers,
                listLevel2Blockers, listLevel3Blockers,
            ),
            dictDependencyStates,
        ),
        "listUnevaluatedCriteria": _flistUnevaluatedCriteria(
            dictDependencyStates),
    }


def _fsSummarizeBlocker(dictBlocker):
    """Return one human line for a blocker entry."""
    sScope = dictBlocker.get("sStepLabel") or dictBlocker.get("sScope", "")
    sHint = dictBlocker.get("sRemediationHint", "")
    return "    %-6s %-24s %s" % (
        sScope, dictBlocker.get("sCriterion", ""), sHint,
    )


def fnPrintLevelReport(dictReport):
    """Print the level, then every blocker grouped by level."""
    click.echo(
        "PROOF level: %d (%s) - %s"
        % (
            dictReport["iProofLevel"], dictReport["sProofLevelName"],
            dictReport["sWorkflowName"] or "(unnamed project)",
        )
    )
    for iLevel in (1, 2, 3):
        listBlockers = dictReport["listLevel%dBlockers" % iLevel]
        click.echo(
            "  Level %d blockers: %d" % (iLevel, len(listBlockers))
        )
        for dictBlocker in listBlockers:
            click.echo(_fsSummarizeBlocker(dictBlocker))
    _fnPrintDependencyScans(dictReport.get("listSteps", []))
    click.echo(
        "  Not evaluated by this command: %s"
        % ", ".join(dictReport["listUnevaluatedCriteria"])
    )


def _fsDescribeFinding(dictFinding):
    """Return one undeclared read as ``script:line reads path (step id)``."""
    return "%s:%s reads %s (step %s)" % (
        dictFinding.get("sScriptPath", ""),
        dictFinding.get("iLineNumber", "?"),
        dictFinding.get("sScannedPath", ""),
        dictFinding.get("sUpstreamStepId", ""))


def _fsDescribeScanState(dictScan):
    """Return why a step's scan is not simply reconciled."""
    listFindings = dictScan.get("listFindings") or []
    if listFindings:
        return "; ".join(
            _fsDescribeFinding(dictFinding) for dictFinding in listFindings)
    return dictScan.get("sReason", "")


def _fnPrintDependencyScans(listStepReports):
    """Print the undeclared-dependency scan: a tally, then each exception."""
    listScans = [
        (dictStep.get("sLabel", ""), dictStep["dictDependencyScan"])
        for dictStep in listStepReports
        if isinstance(dictStep.get("dictDependencyScan"), dict)]
    if not listScans:
        return
    dictTally = {}
    for _, dictScan in listScans:
        dictTally[dictScan.get("sState")] = dictTally.get(
            dictScan.get("sState"), 0) + 1
    click.echo("  Undeclared-dependency scan, made now: " + ", ".join(
        "%d %s" % (dictTally[sState], sState) for sState in sorted(dictTally)))
    for sLabel, dictScan in listScans:
        if dictScan.get("sState") not in ("reconciled",
                                          S_DEPENDENCY_NOT_SCANNED):
            click.echo("    %-6s %-14s %s" % (
                sLabel, dictScan.get("sState", ""),
                _fsDescribeScanState(dictScan)))
