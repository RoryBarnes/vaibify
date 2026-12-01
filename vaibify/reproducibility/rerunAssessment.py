"""Select the comparison policy, build the plan, render the assessor, re-derive.

The Level 3 rerun is graded by one rendered file,
``.vaibify/rerunAssessment.py``: the current procedure
(``rerunProcedure``), one FROZEN comparison policy, and the assessment
plan this module builds from the workflow, concatenated verbatim. The
project pins it beside ``reproduce.sh``; the dashboard writes vaibify's
own render into a shadow's scratch directory and runs that, never the
repository's copy. Both lanes therefore run the same text for the same
policy and workflow.

The policy is SELECTED, never inherited. Line 2 of a rendered file is
``# vaibify-comparison-policy: <ID>``, and nothing else records it. A
reproduction grades under the recorded ID with vaibify's own module for
it (:data:`DICT_COMPARISON_POLICIES`); an ID this vaibify does not ship
cannot be graded at all, and the reader is told to upgrade. The ID only
ever selects vaibify's code -- it never names a path or a module to
import, and it is matched against a strict pattern first.

Reproduction and eligibility are separate questions: a reproduction
grades under the recorded policy, while the Level 3 rebuild requirement
accepts only an attestation made under :data:`S_CURRENT_COMPARISON_POLICY`.

The procedure is VERSIONED, not frozen. A published assessor embeds the
procedure of the vaibify that wrote it, and an upgrade that changes how
the procedure reads a processor must not take a published project's
level away when nothing it runs or grades has changed. So every
released procedure is in :data:`DICT_RERUN_PROCEDURES`, accepted or
revoked, and :func:`ftJudgeEmbeddedProcedure` recognizes an accepted
one inside an otherwise current file.
"""

import functools
import hashlib
import json
import posixpath
import re

from vaibify.gui.pipelineUtils import flistComputeAllStepLabels
from vaibify.reproducibility import comparisonPolicyV1, rerunProcedure
from vaibify.reproducibility.manifestPaths import (
    fdictWorkflowTemplateValues,
    flistStepOutputRepoPaths,
    fsToRepoRelative,
)
from vaibify.reproducibility.manifestWriter import (
    fsResolveTestDeclarationPath,
)
from vaibify.reproducibility.rerunPreparation import (
    fdictClassifyRerunPaths,
    flistResolveScratchRepoPaths,
    flistSelectStepsTheRerunExecutes,
    fnRefuseUnsafeClassification,
)


__all__ = [
    "ComparisonPolicyUnknownError",
    "DICT_COMPARISON_POLICIES",
    "I_PLAN_SCHEMA_VERSION",
    "S_COMPARISON_POLICY_V1_SHA256",
    "S_CURRENT_COMPARISON_POLICY",
    "S_RERUN_ASSESSMENT_REPO_PATH",
    "fdictBuildAssessmentPlan",
    "fdictRederiveAssessment",
    "fmoduleSelectComparisonPolicy",
    "fsDescribeUnknownPolicy",
    "fsReadRecordedComparisonPolicy",
    "fsRenderRerunAssessmentScript",
    "ftJudgeEmbeddedProcedure",
    "DICT_RERUN_PROCEDURES",
    "S_FILE_STALE",
    "S_VERSION_ACCEPTED",
    "S_VERSION_CURRENT",
    "S_VERSION_REVOKED",
]


class ComparisonPolicyUnknownError(Exception):
    """A comparison policy ID this version of vaibify does not include."""


DICT_COMPARISON_POLICIES = {
    comparisonPolicyV1.S_COMPARISON_POLICY: comparisonPolicyV1,
}
S_CURRENT_COMPARISON_POLICY = comparisonPolicyV1.S_COMPARISON_POLICY
# The bytes of comparisonPolicyV1.py, pinned by
# tests/testRerunAssessmentStructure.py. Before the first release that
# ships the module, an edit updates this in the same commit; after it,
# a change is a new module and a new policy ID.
S_COMPARISON_POLICY_V1_SHA256 = (
    "b78115dfc36cf4cb47fe2b613b5d95bd018d2744d416dcffe104cba936bfbbc4"
)

# What a project may keep of the files vaibify writes for a reproduction.
# CURRENT is what this vaibify writes. ACCEPTED is an earlier version
# that still runs and grades a reproduction as the current one does
# wherever it runs, so a project that published it keeps its level.
# REVOKED is an earlier version that cannot honestly check a
# reproduction; its reason names the defect. A version in no ledger is
# treated as revoked: nothing is assumed sound because it is unlisted.
S_VERSION_CURRENT = "current"
S_VERSION_ACCEPTED = "accepted"
S_VERSION_REVOKED = "revoked"
# A file whose version is revoked, unknown, or that differs from its
# version's render in anything else. Never a version's status.
S_FILE_STALE = "stale"

# Every procedure (rerunProcedure.py) an assessor may embed, by the
# sha256 of its bytes. Exactly one is current, and
# tests/testReproductionFileVersions.py pins it to the module, so no
# edit lands without a decision here: the version it replaces becomes
# ACCEPTED, with why, or REVOKED, with the defect.
DICT_RERUN_PROCEDURES = {
    "53dbdf62de88abebc5793c5f59c5f8bb92689c4531f0f2f01a0d37b480d5633b": (
        S_VERSION_CURRENT, ""),
    "6064ab63372428ac14d5aa2c936195d8e4adebd64b3294cd0ab27bc984be3855": (
        S_VERSION_ACCEPTED,
        "superseded on 2026-11-05 by reading a Mac host's processor "
        "through sysctl; an assessor in a repository runs only inside "
        "a Linux container, where the reading is unchanged"),
    "242876cee6eb0d891dba55d2d0c7015fe0d3a8af904f3766b29227dd3bcc24d6": (
        S_VERSION_ACCEPTED,
        "superseded on 2026-11-04 by recording an x86-64 instruction "
        "floor as not applicable on an arm64 processor; the settings "
        "a run drops and the verdict it reaches are unchanged"),
}

S_RERUN_ASSESSMENT_REPO_PATH = ".vaibify/rerunAssessment.py"
I_PLAN_SCHEMA_VERSION = 1
S_GENERATED_HEADER = (
    "# Generated by vaibify; do not edit. Regenerate reproduce.sh instead."
)
S_POLICY_HEADER_PREFIX = "# vaibify-comparison-policy: "
_RE_POLICY_HEADER = re.compile(
    r"^# vaibify-comparison-policy: ([a-z0-9-]{1,32})$")

# The runner's test groups, named as invocation sections.
_DICT_GROUP_SECTIONS = {
    "dictIntegrity": "integrity",
    "dictQualitative": "qualitative",
    "dictQuantitative": "quantitative",
    "legacy": "legacy",
}
_T_STANDARD_CATEGORIES = ("integrity", "qualitative", "quantitative")
_T_SECTION_OUTPUT_KEYS = (
    ("data", "saOutputDataFiles"),
    ("plot", "saPlotFiles"),
)


# ----------------------------------------------------------------------
# The policy registry
# ----------------------------------------------------------------------


def fsDescribeUnknownPolicy(sComparisonPolicy):
    """Return the "Could not run" reason for a policy vaibify lacks."""
    return (
        f"this project was assessed under {sComparisonPolicy}, which this "
        "version of vaibify does not include; upgrade vaibify."
    )


def fmoduleSelectComparisonPolicy(sComparisonPolicy):
    """Return vaibify's own module for a policy ID, or raise.

    Raises :class:`ComparisonPolicyUnknownError`, carrying the
    researcher-facing reason, for an ID not in the registry.
    """
    modulePolicy = DICT_COMPARISON_POLICIES.get(sComparisonPolicy)
    if modulePolicy is None:
        raise ComparisonPolicyUnknownError(
            fsDescribeUnknownPolicy(sComparisonPolicy))
    return modulePolicy


def fsReadRecordedComparisonPolicy(sFileText):
    """Return the policy ID line 2 records, None for no header, or raise.

    Only the strict pattern is accepted; a line that begins as the
    header but does not match it raises ``ValueError`` rather than being
    read as "none recorded", because a garbled record is not an absent
    one.
    """
    listLines = (sFileText or "").splitlines()
    if len(listLines) < 2 or not listLines[1].startswith(
            S_POLICY_HEADER_PREFIX.rstrip()):
        return None
    matchHeader = _RE_POLICY_HEADER.match(listLines[1])
    if matchHeader is None:
        raise ValueError(
            "the rendered assessor's policy line is malformed: "
            f"{listLines[1][:80]!r}")
    return matchHeader.group(1)


# ----------------------------------------------------------------------
# The assessment plan (schema 1)
# ----------------------------------------------------------------------


def flistNumberInvocations(sStepLabel, sSection, listCommands):
    """Return one invocation ID per non-empty command, in order.

    Empty commands are skipped exactly as ``reproduce.sh`` skips them;
    they would run as a no-op that always exits zero.
    """
    listNonEmpty = [sCommand for sCommand in listCommands or []
                    if (sCommand or "").strip()]
    return [
        rerunProcedure.fsBuildInvocationId(sStepLabel, sSection, iPosition)
        for iPosition in range(1, len(listNonEmpty) + 1)
    ]


def fdictPlanTestGroups(sStepLabel, dictStep):
    """Return section name to invocation IDs, in the runner's group order."""
    from vaibify.gui.workflowManager import fdictResolveTestCommandGroups
    return {
        _DICT_GROUP_SECTIONS[sGroup]: flistNumberInvocations(
            sStepLabel, _DICT_GROUP_SECTIONS[sGroup], listCommands)
        for sGroup, listCommands in fdictResolveTestCommandGroups(
            dictStep).items()
    }


def flistPlanStepOutputs(dictStep, dictTemplateValues, modulePolicy):
    """Return each declared output with its section and its kind.

    Each section resolves through ``flistStepOutputRepoPaths``
    restricted to its own key, the manifest writer's own derivation.
    """
    listOutputs = []
    for sSection, sKey in _T_SECTION_OUTPUT_KEYS:
        for sPath in flistStepOutputRepoPaths(
                dictStep, dictTemplateValues, (sKey,)):
            listOutputs.append({
                "sPath": sPath, "sSection": sSection,
                "sKind": modulePolicy.fsClassifyOutputKind(sPath),
            })
    return listOutputs


def fsPairStandardsWithTestPath(sTestPath, sCategory):
    """Return the standards file a generated test opens, or "".

    The templates pair them by suffix through ``__file__``:
    ``test_quantitative_<step>.py`` reads
    ``quantitative_standards_<step>.json`` beside it, and the legacy
    unsuffixed names pair the same way. A test file not named for its
    category is a custom test, with no standards to expect.
    """
    sBase = posixpath.basename(sTestPath)
    sStem = f"test_{sCategory}"
    if not sBase.startswith(sStem) or not sBase.endswith(".py"):
        return ""
    sSuffix = sBase[len(sStem):-len(".py")]
    if sSuffix and not sSuffix.startswith("_"):
        return ""
    return posixpath.join(
        posixpath.dirname(sTestPath), f"{sCategory}_standards{sSuffix}.json")


def flistPlanStandardSets(dictStep):
    """Return ``{sCategory, sStandardsPath, sTestPath}`` per generated category."""
    dictTests = dictStep.get("dictTests") or {}
    if not isinstance(dictTests, dict):
        return []
    sDirectory = dictStep.get("sDirectory", "") or ""
    listSets = []
    for sCategory in _T_STANDARD_CATEGORIES:
        dictCategory = dictTests.get("dict" + sCategory.capitalize()) or {}
        sFilePath = (dictCategory.get("sFilePath") or ""
                     if isinstance(dictCategory, dict) else "")
        if not sFilePath or "{" in sFilePath:
            continue
        sTestPath = fsResolveTestDeclarationPath(sFilePath, sDirectory)
        sStandardsPath = fsPairStandardsWithTestPath(sTestPath, sCategory)
        if sStandardsPath:
            listSets.append({"sCategory": sCategory,
                             "sStandardsPath": sStandardsPath,
                             "sTestPath": sTestPath})
    return listSets


def fdictPlanOneStep(dictStep, sStepLabel, dictTemplateValues, modulePolicy):
    """Return one executed step's entry in the plan."""
    return {
        "sStepLabel": sStepLabel,
        "sStepDirectory": fsToRepoRelative(dictStep.get("sDirectory") or ""),
        "listDataInvocations": flistNumberInvocations(
            sStepLabel, "data", dictStep.get("saDataCommands")),
        "listPlotInvocations": flistNumberInvocations(
            sStepLabel, "plot", dictStep.get("saPlotCommands")),
        "dictTestGroups": fdictPlanTestGroups(sStepLabel, dictStep),
        "listOutputs": flistPlanStepOutputs(
            dictStep, dictTemplateValues, modulePolicy),
        "listStandardSets": flistPlanStandardSets(dictStep),
    }


def fdictBuildClearingJob(dictWorkflow):
    """Return the clearing job, raising the shadow's own refusals first.

    An ambiguous or unsafe classification raises
    ``RerunPreparationRefusedError``, so a script is never rendered with
    a job the shadow would refuse. Scratch directories are resolved with
    the variables ``reproduce.sh`` gives its commands, then made
    repository-relative.
    """
    from vaibify.reproducibility.reproduceScriptGenerator import (
        S_REPRODUCTION_REPO_ROOT,
    )
    dictClassification = fdictClassifyRerunPaths(dictWorkflow)
    fnRefuseUnsafeClassification(dictClassification)
    return {
        "listProduced": sorted(dictClassification["setProduced"]),
        "listProtected": sorted(dictClassification["setProtected"]),
        "listScratch": flistResolveScratchRepoPaths(
            dictWorkflow, S_REPRODUCTION_REPO_ROOT),
    }


def fdictBuildAssessmentPlan(
    dictWorkflow, sComparisonPolicy=S_CURRENT_COMPARISON_POLICY,
):
    """Return the assessment plan (schema 1) for a workflow and a policy.

    Steps appear in execution order, exactly the set the rerun executes,
    each with the identity of every command it will run.
    """
    from vaibify.reproducibility.rerunVerification import (
        flistCarriedOutputRepoPaths,
    )
    modulePolicy = fmoduleSelectComparisonPolicy(sComparisonPolicy)
    dictClearingJob = fdictBuildClearingJob(dictWorkflow)
    listAllSteps = dictWorkflow.get("listSteps", []) or []
    listLabels = flistComputeAllStepLabels(listAllSteps)
    setExecuted = {id(dictStep) for dictStep in
                   flistSelectStepsTheRerunExecutes(dictWorkflow)}
    dictTemplateValues = fdictWorkflowTemplateValues(dictWorkflow)
    return {
        "iPlanSchemaVersion": I_PLAN_SCHEMA_VERSION,
        "sComparisonPolicy": sComparisonPolicy,
        "dictClearingJob": dictClearingJob,
        "listCarriedPaths": flistCarriedOutputRepoPaths(dictWorkflow),
        "listSteps": [
            fdictPlanOneStep(dictStep, listLabels[iIndex],
                             dictTemplateValues, modulePolicy)
            for iIndex, dictStep in enumerate(listAllSteps)
            if id(dictStep) in setExecuted
        ],
    }


# ----------------------------------------------------------------------
# The rendered file
# ----------------------------------------------------------------------


def fsReadModuleSource(moduleSource):
    """Return a module's source text, read from its own file.

    Cached by path: the render runs on every poll's currency check, and
    a module's source does not change under a running process.
    """
    return _fsReadSourceFile(moduleSource.__file__)


def fsBuildProcedureProgram():
    """Return the procedure's own source with an entry point, for ``python3 -c``.

    The SAME code ``reproduce.sh`` runs from the rendered assessor:
    ``rerunProcedure`` verbatim. Every lane that runs a sub-command in
    a container without the assessor file -- the shadow's clearing, and
    every run's capability reading and library probe -- ships this
    text, because a private copy is how two lanes come to differ.
    """
    from vaibify.reproducibility import rerunProcedure
    return (fsReadModuleSource(rerunProcedure)
            + "\nsys.exit(fiRunMain(sys.argv[1:], {}))\n")


@functools.lru_cache(maxsize=16)
def _fsReadSourceFile(sPath):
    """Return one source file's text."""
    with open(sPath, encoding="utf-8") as fileSource:
        return fileSource.read()


def fsRenderRerunAssessmentScript(dictWorkflow, sComparisonPolicy):
    """Return the rendered assessor for a workflow under one policy.

    Deterministic: the same workflow and policy always render the same
    bytes. The plan's JSON is embedded through ``repr``, which keeps
    every workflow-controlled string a literal.
    """
    modulePolicy = fmoduleSelectComparisonPolicy(sComparisonPolicy)
    dictPlan = fdictBuildAssessmentPlan(dictWorkflow, sComparisonPolicy)
    sPlanJson = json.dumps(dictPlan, sort_keys=True, indent=1)
    return "\n".join([
        S_GENERATED_HEADER,
        S_POLICY_HEADER_PREFIX + sComparisonPolicy,
        fsReadModuleSource(rerunProcedure),
        fsReadModuleSource(modulePolicy),
        f"DICT_ASSESSMENT_PLAN = json.loads({sPlanJson!r})",
        "",
        'if __name__ == "__main__":',
        "    sys.exit(fiRunMain(sys.argv[1:], DICT_ASSESSMENT_PLAN))",
    ]) + "\n"


def ftJudgeEmbeddedProcedure(sOnDisk, sCurrent):
    """Return ``(sStatus, sReason)`` for an assessor that is not today's.

    ACCEPTED only when ``sOnDisk`` is ``sCurrent`` with exactly one
    difference: the procedure section holds an earlier procedure the
    ledger accepts. The section is found by cutting today's procedure
    out of today's render; every byte around it -- header, policy, the
    plan -- must still agree, so an accepted procedure excuses nothing
    else. Anything else is ``S_FILE_STALE``.
    """
    sPrefix, sFound, sSuffix = sCurrent.partition(
        fsReadModuleSource(rerunProcedure))
    iEmbeddedEnd = len(sOnDisk) - len(sSuffix)
    if (not sFound or iEmbeddedEnd < len(sPrefix)
            or not sOnDisk.startswith(sPrefix)
            or not sOnDisk.endswith(sSuffix)):
        return (S_FILE_STALE, "")
    sEmbedded = sOnDisk[len(sPrefix):iEmbeddedEnd]
    sDigest = hashlib.sha256(sEmbedded.encode("utf-8")).hexdigest()
    sStatus, sReason = DICT_RERUN_PROCEDURES.get(
        sDigest, (S_VERSION_REVOKED, ""))
    if sStatus != S_VERSION_ACCEPTED:
        return (S_FILE_STALE, "")
    return (S_VERSION_ACCEPTED, sReason)


# ----------------------------------------------------------------------
# Host-side re-derivation
# ----------------------------------------------------------------------


def fdictRederiveAssessment(dictReport, dictPlan):
    """Recompute every derived field with vaibify's own policy module.

    Returns ``{bConsistent, listDisagreements}``. A report this vaibify
    cannot re-derive -- an unknown policy, a missing field -- is not
    consistent; the caller reports it as "Could not run: inconsistent
    assessment".
    """
    try:
        modulePolicy = fmoduleSelectComparisonPolicy(
            dictReport.get("sComparisonPolicy"))
        dictRederived = modulePolicy.fdictRederiveReport(dictReport, dictPlan)
    except (ComparisonPolicyUnknownError, KeyError, TypeError, ValueError,
            AttributeError) as error:
        return {"bConsistent": False, "listDisagreements": [
            f"the report could not be re-derived ({type(error).__name__}: "
            f"{error})"]}
    listDisagreements = sorted(
        sKey for sKey in set(dictReport) | set(dictRederived)
        if dictReport.get(sKey) != dictRederived.get(sKey))
    return {"bConsistent": not listDisagreements,
            "listDisagreements": listDisagreements}
