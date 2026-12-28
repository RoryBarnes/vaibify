"""Set main's required status checks to what the merge gate reports.

Required checks are matched by *name*, so renaming a job silently
invalidates the ruleset entry that referenced it: the old name stops
being reported, the requirement is never satisfied, and every pull
request waits forever on a check that no longer exists. That is not
hypothetical -- it happened twice in one day, once when ``pip-install``
moved off pull requests and once when the unit jobs were renamed.

Rather than re-picking names by hand in the GitHub UI, derive them from
the workflows themselves. Run this after any change to a gate
workflow's job names, and before merging that change.

If the ruleset carries no required-status-checks rule at all, this
creates one. It used to refuse, which sounds conservative and is not:
the ruleset then stays unprotected, and a ruleset with no required
checks looks exactly like a healthy one on a pull request page.

Deliberately excluded:

* ``results:<os>:python-<version>`` -- published by the test-results
  action, which reports the same run the matching ``unit:`` job already
  gates. Requiring both doubles the wait and adds no signal.
* every workflow outside the merge gate. ``pip-install`` and ``docs``
  do not run on pull requests at all, so requiring them would block
  every merge on a check that cannot report.

Usage::

    python tools/syncRequiredChecks.py            # print, change nothing
    python tools/syncRequiredChecks.py --apply    # write the ruleset
"""

import argparse
import json
import pathlib
import subprocess
import sys

import yaml

S_REPO = "RoryBarnes/vaibify"
S_RULESET_ID = "19934515"

_PATH_WORKFLOWS = (
    pathlib.Path(__file__).resolve().parent.parent / ".github" / "workflows"
)

# The lanes that gate a merge. Kept in step with T_PRE_MERGE_WORKFLOWS in
# tests/testWorkflowMergeGateSplit.py, which fails if one of these ever
# starts running after a merge instead of before it.
T_GATE_WORKFLOWS = (
    "tests-linux.yml",
    "tests-macos.yml",
    "browser-chromium.yml",
    "browser-firefox.yml",
    "browser-webkit.yml",
    "falsification.yml",
    "security.yml",
    "agentDocsPathCheck.yml",
    "styleContract.yml",
    "remoteSsh.yml",
)

DICT_MANUAL_ONLY_JOBS = {
    ("falsification.yml", "falsification-prepush"): (
        "github.event_name == 'workflow_dispatch' && "
        "(inputs.prepush_request != '' || inputs.prepush_patch != '')"
    ),
}

T_MATRIX_TOKENS = (
    ("${{ matrix.os }}", "os"),
    ("${{ matrix.python-version }}", "python-version"),
    # The shard dimension. Absent from this tuple, the falsification
    # lane's name kept its literal ``${{ matrix.shard }}`` and the tool
    # offered two check names that NO job will ever report -- which,
    # applied, blocks every merge on a check that cannot arrive. That is
    # the failure this module's docstring describes for matrix
    # include/exclude, reached by a different route: an unexpanded
    # dimension fails open into a name, where include/exclude fails
    # closed into a refusal. Any new matrix key needs an entry here.
    ("${{ matrix.shard }}", "shard"),
)

# Fields the GET returns that the PUT will not accept.
T_READ_ONLY_FIELDS = (
    "id", "node_id", "created_at", "updated_at", "_links",
    "current_user_can_bypass", "source", "source_type",
)


def fbMatrixCellIsExcluded(dictCell, listExcludeEntries):
    """Return True when any ``exclude`` entry matches every key it names."""
    return any(
        all(dictCell.get(sKey) == str(sValue)
            for sKey, sValue in dictExclude.items())
        for dictExclude in listExcludeEntries
    )


def flistExpandMatrixCells(sWorkflowName, sJobKey, dictMatrix):
    """Return the cells a job's matrix runs: the product minus ``exclude``.

    An ``exclude`` entry that matches no cell is refused. GitHub ignores
    it, so a misspelled value would leave the cell this tool believes is
    gone still running, and the derived names would no longer be the
    names the lane reports.
    """
    listCells = [{}]
    for sToken, sKey in T_MATRIX_TOKENS:
        listValues = dictMatrix.get(sKey)
        if not isinstance(listValues, list):
            continue
        listCells = [
            {**dictCell, sKey: str(sValue)}
            for dictCell in listCells for sValue in listValues
        ]
    for dictExclude in dictMatrix.get("exclude") or []:
        if not any(fbMatrixCellIsExcluded(dictCell, [dictExclude])
                   for dictCell in listCells):
            raise SystemExit(
                f"{sWorkflowName}: job {sJobKey!r} has an exclude entry "
                f"{dictExclude!r} that matches no cell of its matrix; "
                f"correct it, as GitHub would silently ignore it."
            )
    return [
        dictCell for dictCell in listCells
        if not fbMatrixCellIsExcluded(
            dictCell, dictMatrix.get("exclude") or [],
        )
    ]


def flistExpandJobNames(sWorkflowName):
    """Return PR-required check names, excluding exact cataloged manual jobs.

    Refuses rather than guesses on the two shapes it cannot expand. A
    job without a ``name:`` would be reported to GitHub under its job
    key, so skipping it silently drops that lane from the required set
    — the lane runs, fails, and blocks nothing. A matrix carrying
    ``include`` adds cells the plain product does not contain, so the
    derived names would miss cells that report. ``exclude`` is expanded
    by ``flistExpandMatrixCells``.
    """
    dictWorkflow = yaml.safe_load(
        (_PATH_WORKFLOWS / sWorkflowName).read_text(encoding="utf-8")
    )
    dictJobs = dictWorkflow.get("jobs", {})
    for sCatalogWorkflow, sCatalogJob in DICT_MANUAL_ONLY_JOBS:
        if sCatalogWorkflow == sWorkflowName and sCatalogJob not in dictJobs:
            raise SystemExit(f"{sWorkflowName}: missing cataloged manual-only job {sCatalogJob!r}")
    listNames = []
    for sJobKey, dictJob in dictJobs.items():
        if (sWorkflowName, sJobKey) in DICT_MANUAL_ONLY_JOBS:
            sExpected = DICT_MANUAL_ONLY_JOBS[(sWorkflowName, sJobKey)]
            if not isinstance(sExpected, str) or not sExpected or dictJob.get("if") != sExpected:
                raise SystemExit(f"{sWorkflowName}: manual-only job {sJobKey!r} requires its exact dispatch-only condition")
            continue
        sName = dictJob.get("name")
        if not sName:
            raise SystemExit(
                f"{sWorkflowName}: job {sJobKey!r} has no `name:`; give "
                f"it one so its check name is explicit, then re-run."
            )
        dictMatrix = (dictJob.get("strategy") or {}).get("matrix") or {}
        if "include" in dictMatrix:
            raise SystemExit(
                f"{sWorkflowName}: job {sJobKey!r} uses matrix include, "
                f"which this tool cannot expand; extend "
                f"flistExpandMatrixCells before re-running."
            )
        for dictCell in flistExpandMatrixCells(
            sWorkflowName, sJobKey, dictMatrix,
        ):
            sCheckName = sName
            for sToken, sKey in T_MATRIX_TOKENS:
                if sKey in dictCell:
                    sCheckName = sCheckName.replace(sToken, dictCell[sKey])
            listNames.append(sCheckName)
    return listNames


def flistRequiredContexts():
    """Return every check name the merge gate reports, sorted."""
    for sWorkflow, sJob in DICT_MANUAL_ONLY_JOBS:
        if sWorkflow not in T_GATE_WORKFLOWS:
            raise SystemExit(f"Manual-only catalog has unknown gate workflow {sWorkflow!r}")
    setContexts = set()
    for sWorkflow in T_GATE_WORKFLOWS:
        setContexts.update(flistExpandJobNames(sWorkflow))
    return sorted(setContexts)


def fdictBuildRulesetPayload(listContexts):
    """Return the ruleset object with its required checks replaced."""
    sCurrent = subprocess.run(
        ["gh", "api", f"repos/{S_REPO}/rulesets/{S_RULESET_ID}"],
        capture_output=True, text=True, check=True,
    ).stdout
    dictPayload = {
        sKey: objValue
        for sKey, objValue in json.loads(sCurrent).items()
        if sKey not in T_READ_ONLY_FIELDS
    }
    bFound = False
    for dictRule in dictPayload.get("rules", []):
        if dictRule.get("type") != "required_status_checks":
            continue
        dictRule["parameters"]["required_status_checks"] = [
            {"context": sContext} for sContext in listContexts
        ]
        # The split removed every push-to-main test trigger, so branch
        # protection is the ONLY thing standing between a stale-green
        # pull request and an untested merge commit. Without the strict
        # up-to-date requirement, two individually-green pull requests
        # that conflict semantically can both merge and break main with
        # zero CI runs anywhere to notice. Re-assert it on every apply
        # so a UI change cannot silently reopen that window.
        dictRule["parameters"]["strict_required_status_checks_policy"] = True
        bFound = True
    if not bFound:
        # Create it rather than refusing. The refusal that used to live
        # here is why main sat with NO required checks at all on
        # 2026-09-02: the tool declined, the rule was never added by
        # hand, and every doc that argues the pre-merge split is safe
        # ("branch protection is what makes the pre-merge half
        # sufficient") was quietly false for as long as that lasted. A
        # tool whose failure mode is "the protection you asked for does
        # not exist, and nothing says so" is worse than no tool.
        #
        # Seeding it EMPTY is not an option -- GitHub answers 422,
        # "Expected at least 1 elements, got 0" -- so the rule is born
        # carrying the contexts derived from the workflows, in one PUT.
        dictPayload.setdefault("rules", []).append({
            "type": "required_status_checks",
            "parameters": {
                "strict_required_status_checks_policy": True,
                "do_not_enforce_on_create": False,
                "required_status_checks": [
                    {"context": sContext} for sContext in listContexts
                ],
            },
        })
    return dictPayload


def fnApplyRuleset(dictPayload):
    """PUT the ruleset back."""
    subprocess.run(
        ["gh", "api", "-X", "PUT",
         f"repos/{S_REPO}/rulesets/{S_RULESET_ID}", "--input", "-"],
        input=json.dumps(dictPayload), text=True, check=True,
        stdout=subprocess.DEVNULL,
    )


def main():
    """Print the derived required-check set, and optionally apply it."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply", action="store_true",
        help="write the ruleset instead of only printing it",
    )
    dictArgs = parser.parse_args()

    listContexts = flistRequiredContexts()
    print(f"{len(listContexts)} checks the merge gate reports:")
    for sContext in listContexts:
        print("   ", sContext)
    if not dictArgs.apply:
        print("\nnothing written; re-run with --apply to update the ruleset")
        return 0
    fnApplyRuleset(fdictBuildRulesetPayload(listContexts))
    print("\nruleset updated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
