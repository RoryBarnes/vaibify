"""Every workflow runs before a merge or after it, never both.

Until 2026-07-28 six workflows triggered on `pull_request` *and* on
`push: [main]`, so the whole suite ran twice for every change: once to
decide whether it could merge, and again on the merge commit, where the
answer could no longer change anything. Roughly half of CI's cost was
being spent re-asking a question that had already gated the merge.

The split is: the test suites gate the merge; documentation, badges and
distributions are built from `main` once the merge has happened. Branch
protection is what makes the pre-merge half sufficient -- it is why
dropping `push: [main]` from the test workflows does not leave `main`
unverified.

Prose could not hold this. The duplication is one line of YAML to
reintroduce and is invisible in review, so the rule lives here.
"""

import ast
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

import pytest
import yaml

_PATH_REPO = Path(__file__).resolve().parent.parent
_PATH_WORKFLOWS = _PATH_REPO / ".github" / "workflows"

# Runs before a merge: these decide whether a change may land.
T_PRE_MERGE_WORKFLOWS = (
    "tests-linux.yml",
    "tests-macos.yml",
    "browser-chromium.yml",
    "browser-firefox.yml",
    "browser-webkit.yml",
    "falsification.yml",
    "security.yml",
    "agentDocsPathCheck.yml",
    "styleContract.yml",
    # The remote transport, over a real sshd. A pre-merge gate because
    # it is the ONLY thing that proves the client's argv and the
    # helper's record meet: everything else about the feature passes
    # with the two halves never having spoken. Its no-skip-green guard
    # is what makes that claim worth anything.
    "remoteSsh.yml",
)

# Runs after a merge: these publish or package what `main` now is.
T_POST_MERGE_WORKFLOWS = (
    "docs.yml",
    "badges.yml",
)

# Runs when a version is cut, matching vspace / bigplanet /
# multi-planet. Not a merge gate and not a per-merge publisher: the
# distribution is built for the release that will carry it.
T_RELEASE_ONLY_WORKFLOWS = (
    "pip-install.yml",
)


def _fdictTriggers(sWorkflowName):
    """Return a workflow's ``on:`` mapping.

    ``on`` is a YAML 1.1 boolean, so ``safe_load`` yields the key
    ``True``; both spellings are accepted so this does not depend on
    the loader's dialect.
    """
    dictWorkflow = yaml.safe_load(
        (_PATH_WORKFLOWS / sWorkflowName).read_text()
    )
    dictOn = dictWorkflow.get("on", dictWorkflow.get(True))
    return dictOn if isinstance(dictOn, dict) else {}


def _fbPushesToMain(dictOn):
    """Return True when a workflow triggers on a push to main."""
    dictPush = dictOn.get("push")
    if not isinstance(dictPush, dict):
        return "push" in dictOn
    return "main" in (dictPush.get("branches") or [])


@pytest.mark.parametrize("sWorkflow", T_PRE_MERGE_WORKFLOWS)
def testPreMergeWorkflowsDoNotAlsoRunOnMain(sWorkflow):
    """A merge gate must not re-run itself on the merge commit."""
    dictOn = _fdictTriggers(sWorkflow)
    assert "pull_request" in dictOn, (
        f"{sWorkflow} is a merge gate but does not trigger on "
        f"pull_request; nothing would block a bad merge."
    )
    assert not _fbPushesToMain(dictOn), (
        f"{sWorkflow} runs on both pull_request and push to main. The "
        f"second run cannot change whether the merge happened, so it "
        f"is duplicated cost, not coverage."
    )


@pytest.mark.parametrize("sWorkflow", T_POST_MERGE_WORKFLOWS)
def testPostMergeWorkflowsDoNotRunOnPullRequests(sWorkflow):
    """Publishing and packaging happen from main, not from a PR."""
    dictOn = _fdictTriggers(sWorkflow)
    assert _fbPushesToMain(dictOn) or "release" in dictOn, (
        f"{sWorkflow} publishes from main but triggers on neither a "
        f"push to main nor a release."
    )
    assert "pull_request" not in dictOn, (
        f"{sWorkflow} runs on pull requests as well as after a merge. "
        f"Building the same artifact twice per change is the "
        f"duplication this split removed."
    )


@pytest.mark.parametrize("sWorkflow", T_RELEASE_ONLY_WORKFLOWS)
def testReleaseOnlyWorkflowsRunOnNeitherSideOfAMerge(sWorkflow):
    """A release build must not become a per-merge or per-PR job.

    Requiring one of these as a merge check is the specific failure to
    avoid: it cannot report on a pull request, so the PR waits on a
    status that will never arrive. That happened the day this split
    landed — two `pip-install` job names were left in the branch
    ruleset and blocked an otherwise fully green PR.
    """
    dictOn = _fdictTriggers(sWorkflow)
    assert "release" in dictOn, (
        f"{sWorkflow} is the release build but does not trigger on a "
        f"release."
    )
    assert "pull_request" not in dictOn, (
        f"{sWorkflow} triggers on pull_request; a release build is not "
        f"a merge gate."
    )
    assert not _fbPushesToMain(dictOn), (
        f"{sWorkflow} triggers on a push to main; distributions are "
        f"built when a version is cut, not on every merge."
    )


@pytest.mark.parametrize("sWorkflow", T_PRE_MERGE_WORKFLOWS)
def testReadmeDoesNotUseGitHubStatusBadgesForMergeGates(sWorkflow):
    """A merge-gate badge must describe main, not the newest branch run.

    GitHub's workflow badge shows the latest run on ANY branch, which
    for a pull-request-gated lane means a contributor's failing PR
    reddens the README while main is fine. Verified behaviour, not
    theory: on a workflow with only pull-request runs, `?branch=main`
    renders "no status" while the unqualified badge renders the PR run.

    These lanes therefore read from the endpoint json badges.yml
    computes from the merge commit's pull request.
    """
    sReadme = (_PATH_WORKFLOWS.parent.parent / "README.md").read_text()
    sBuiltInBadge = f"actions/workflows/{sWorkflow}/badge.svg"
    assert sBuiltInBadge not in sReadme, (
        f"README uses GitHub's built-in status badge for {sWorkflow}, "
        f"which reports the newest run on any branch. Merge-gate lanes "
        f"must use the badges/status*.json endpoints instead."
    )


def testEveryWorkflowIsClassifiedOrDeliberatelyScheduled():
    """No workflow may quietly sit outside the split.

    Anything not classified must be schedule- or dispatch-driven (the
    container lanes and the mutation gate), never event-driven on main.
    An earlier version flagged only workflows carrying *both* triggers,
    which let an unclassified lane with a lone ``push: [main]`` or a
    lone ``pull_request`` sail through — the exact regression the test
    claims to prevent. One exception is deliberate: a *path-filtered*
    ``pull_request`` trigger (``freshImageBuild.yml``) is a conditional
    lane that runs only when its named files change; an unfiltered one
    is an unregistered merge gate whose result nothing requires.
    """
    setClassified = (
        set(T_PRE_MERGE_WORKFLOWS)
        | set(T_POST_MERGE_WORKFLOWS)
        | set(T_RELEASE_ONLY_WORKFLOWS)
    )
    listUnclassified = sorted(
        pathFile.name for pathFile in _PATH_WORKFLOWS.glob("*.yml")
        if pathFile.name not in setClassified
    )
    listOffenders = []
    for sWorkflow in listUnclassified:
        dictOn = _fdictTriggers(sWorkflow)
        if _fbPushesToMain(dictOn):
            listOffenders.append(f"{sWorkflow} (push to main)")
            continue
        dictPullRequest = dictOn.get("pull_request")
        bPathFiltered = (
            isinstance(dictPullRequest, dict)
            and bool(dictPullRequest.get("paths"))
        )
        if "pull_request" in dictOn and not bPathFiltered:
            listOffenders.append(f"{sWorkflow} (unfiltered pull_request)")
    assert listOffenders == [], (
        f"these workflows are event-driven but sit outside the "
        f"pre/post-merge split; classify them in the lists above or "
        f"make them schedule/dispatch-driven: {listOffenders}"
    )


# The badges branch is machine-generated and its whole contract is that
# it holds nothing but badge json. The first run of the merge-status
# step broke that: the step wrote its API response into the checkout and
# the publish step added `./*.json`, so a 70 kB dump of workflow-run
# metadata was committed as if it were a badge.
T_PUBLISHED_BADGES = (
    "tests.json",
    "falsification.json",
    "invariants.json",
    "browser.json",
    "statusTestsLinux.json",
    "statusTestsMacos.json",
    "statusFalsification.json",
    "statusBrowser.json",
    "statusSecurity.json",
    "statusAgentDocs.json",
    "statusStyle.json",
    "statusSsh.json",
    "style.json",
    "ssh.json",
    "security.json",
)


def _fsBadgesPublishStep():
    """Return the shell body of badges.yml's publish step."""
    dictWorkflow = yaml.safe_load(
        (_PATH_WORKFLOWS / "badges.yml").read_text()
    )
    for dictStep in dictWorkflow["jobs"]["publish-badges"]["steps"]:
        if "orphan badges branch" in (dictStep.get("name") or ""):
            return dictStep.get("run", "")
    raise AssertionError("badges.yml has no publish step")


def testBadgesArePublishedByNameNotByGlob():
    """Only named badge files may reach the badges branch.

    A glob cannot distinguish a badge from whatever else a previous step
    happened to leave in the working directory, and the failure is
    invisible in review — `git add ./*.json` looks like housekeeping.
    """
    sStep = _fsBadgesPublishStep()
    for sGlob in ("./*.json", "*.json ."):
        assert sGlob not in sStep, (
            f"badges.yml publishes with the glob {sGlob!r}; publish by "
            f"name so only badges can ever land on the branch."
        )
    for sBadge in T_PUBLISHED_BADGES:
        assert sBadge in sStep, (
            f"{sBadge} is written by badges.yml but never published."
        )


def _fsWorkflowDisplayName(sWorkflowName):
    """Return the ``name:`` GitHub reports a workflow's runs under."""
    dictWorkflow = yaml.safe_load(
        (_PATH_WORKFLOWS / sWorkflowName).read_text()
    )
    sName = dictWorkflow.get("name")
    assert sName, f"{sWorkflowName} declares no top-level name:"
    return sName


@pytest.mark.parametrize("sWorkflow", T_PRE_MERGE_WORKFLOWS)
def testEveryMergeGateReachesTheReadmeAsAStatusBadge(sWorkflow):
    """A gate nobody can see on the README is a gate nobody reads.

    The companion test above forbids GitHub's built-in badge for these
    lanes, and a lane with NO badge at all satisfies that trivially --
    which is how `style-contract` and `remote-ssh` came to gate every
    merge while appearing on the README nowhere, and in badges.yml's
    lane map nowhere. Absence looked exactly like compliance.

    The three places are pinned to each other rather than re-typed:
    the workflow's own `name:` must key badges.yml's merge-gate map,
    and the file that map names must be both published to the badges
    branch and rendered by the README. Nothing here hand-copies a
    badge filename, so a new gate cannot be half-registered.
    """
    sDisplayName = _fsWorkflowDisplayName(sWorkflow)
    sBadges = (_PATH_WORKFLOWS / "badges.yml").read_text()
    matchLane = re.search(
        rf'"{re.escape(sDisplayName)}":\s*"(status\w+\.json)"', sBadges,
    )
    assert matchLane, (
        f"{sWorkflow} gates every merge but is absent from badges.yml's "
        f"DICT_MERGE_GATE_LANES, so no status badge is ever computed "
        f"for it. Add a \"{sDisplayName}\" entry."
    )
    sBadgeFile = matchLane.group(1)
    assert sBadgeFile in _fsBadgesPublishStep(), (
        f"badges.yml computes {sBadgeFile} for {sWorkflow} but never "
        f"publishes it; the README would render a permanent 404."
    )
    sReadme = (_PATH_REPO / "README.md").read_text()
    assert sBadgeFile in sReadme, (
        f"{sBadgeFile} is published for {sWorkflow} but the README "
        f"does not display it, so the lane's result is invisible to "
        f"anyone reading the repository front page."
    )


# The README states each unit lane's support matrix as a static
# shields.io label beside its status badge, because the endpoint json
# carries only pass/fail. The label is therefore hand-typed, and a
# hand-typed fact about the matrix drifts the day the matrix moves --
# the same class that let a "scope: regression subset" label outlive
# the lane it described. These are the workflow -> label pairs, pinned
# to the matrix rather than to each other's spelling.
DICT_MATRIX_LABEL_WORKFLOWS = {
    "tests-linux.yml": "Ubuntu",
    "tests-macos.yml": "macOS",
}


def _ftMatrixExtremes(sWorkflowName):
    """Return (oldest os, newest os, oldest python, newest python).

    Versions are compared as tuples of integers, so `macos-9` would
    sort below `macos-15` where a string compare puts it above, and
    Python 3.9 stays below 3.14 for the same reason.
    """
    dictWorkflow = yaml.safe_load(
        (_PATH_WORKFLOWS / sWorkflowName).read_text()
    )
    for dictJob in dictWorkflow.get("jobs", {}).values():
        dictMatrix = (dictJob.get("strategy") or {}).get("matrix") or {}
        if "os" in dictMatrix and "python-version" in dictMatrix:
            break
    else:
        raise AssertionError(f"{sWorkflowName} has no os/python matrix")

    def _ftVersion(sValue):
        sTail = str(sValue).split("-")[-1]
        return tuple(int(sPart) for sPart in sTail.split(".") if sPart.isdigit())

    listOs = sorted(dictMatrix["os"], key=_ftVersion)
    listPython = sorted(dictMatrix["python-version"], key=_ftVersion)
    return listOs[0], listOs[-1], listPython[0], listPython[-1]


@pytest.mark.parametrize(
    "sWorkflow, sPlatform", sorted(DICT_MATRIX_LABEL_WORKFLOWS.items()),
)
def testTheReadmeMatrixLabelMatchesTheRealMatrix(sWorkflow, sPlatform):
    """The advertised support matrix must be the one CI runs.

    A badge saying "Python 3.9-3.14" beside a green check is read as a
    tested claim, and it is the sort of claim a colleague acts on by
    installing on 3.9. Nothing regenerates it, so dropping the oldest
    Python from the matrix leaves the README promising a version CI
    stopped exercising -- green, and wrong.
    """
    sOldestOs, sNewestOs, sOldestPython, sNewestPython = (
        _ftMatrixExtremes(sWorkflow)
    )
    sReadme = (_PATH_REPO / "README.md").read_text()
    listLabels = [
        sLine for sLine in sReadme.splitlines()
        if "img.shields.io/badge/" in sLine and sPlatform in sLine
    ]
    assert len(listLabels) == 1, (
        f"expected exactly one static {sPlatform} matrix label in the "
        f"README, found {len(listLabels)}: {listLabels}"
    )
    sLabel = listLabels[0]
    # The OS is matched on its MAJOR version only: the label reads
    # "Ubuntu 22-24" for `ubuntu-22.04`, and abbreviating a point
    # release is legitimate. Python is matched in full, because 3.9 and
    # 3.14 are the whole claim.
    def _fsOsMajor(sImage):
        return sImage.split("-")[-1].split(".")[0]

    for sVersion in (
        _fsOsMajor(sOldestOs), _fsOsMajor(sNewestOs),
        sOldestPython, sNewestPython,
    ):
        assert sVersion in sLabel, (
            f"{sWorkflow} runs {sVersion} but the README's {sPlatform} "
            f"label does not mention it, so the front page advertises a "
            f"support matrix CI does not run: {sLabel.strip()}"
        )


# shields.io's pass/fail palette. A COUNT badge painted from it makes a
# claim about health that a count cannot support: `falsification tests`
# shipped in brightgreen and sat beside `falsification: passing`, so the
# row read as two verdicts where only one was.
T_VERDICT_COLOURS = (
    "brightgreen", "green", "yellowgreen", "yellow", "orange", "red",
    "success", "critical", "important", "teal",
)


def _flistCountBadgeColours():
    """Return (badge file, colour) for every count badge badges.yml writes."""
    sBadges = (_PATH_WORKFLOWS / "badges.yml").read_text()
    listCalls = re.findall(
        r'fnWriteEndpoint\(\s*"([^"]+\.json)"\s*,\s*"[^"]*"\s*,'
        r'\s*\w+\s*,\s*([A-Za-z_"][\w"]*)\s*\)',
        sBadges,
    )
    assert listCalls, "no fnWriteEndpoint calls found in badges.yml"
    return listCalls


def testCountBadgesAreNotPaintedLikeVerdicts():
    """A count badge must not borrow the pass/fail palette.

    The README puts counts and merge-status badges in the same block. A
    green count is then indistinguishable at a glance from a green
    status, and the reader credits the repository with a verdict nobody
    computed -- `falsification tests: 1,173` in brightgreen next to
    `falsification: passing` is the same colour making two different
    claims, only one of which is true.

    The rule is enforced on the literal colour AND on the shared
    constant, so it cannot be reintroduced by editing either one.
    """
    for sBadgeFile, sColour in _flistCountBadgeColours():
        sLiteral = sColour.strip('"')
        assert sLiteral not in T_VERDICT_COLOURS, (
            f"{sBadgeFile} is a count badge painted {sLiteral!r}, which "
            f"is a pass/fail colour. Counts share "
            f"S_COUNT_BADGE_COLOUR; verdicts belong to the status "
            f"badges."
        )
    sBadges = (_PATH_WORKFLOWS / "badges.yml").read_text()
    matchConstant = re.search(
        r'S_COUNT_BADGE_COLOUR\s*=\s*"([^"]+)"', sBadges,
    )
    assert matchConstant, (
        "badges.yml no longer defines S_COUNT_BADGE_COLOUR; the count "
        "badges have been given individual colours again."
    )
    assert matchConstant.group(1) not in T_VERDICT_COLOURS, (
        f"S_COUNT_BADGE_COLOUR is {matchConstant.group(1)!r}, a "
        f"pass/fail colour, so EVERY count badge now reads as a verdict."
    )


def testEveryCountBadgeSharesTheOneColour():
    """One colour for counts, so none of them can drift into a palette.

    Enforcing only "not green" would let the badges diverge into seven
    hues again, and the next editor picking a hue has no rule to consult
    -- which is how brightgreen and teal were chosen in the first place.
    """
    setColours = {sColour for _, sColour in _flistCountBadgeColours()}
    assert setColours == {"S_COUNT_BADGE_COLOUR"}, (
        f"count badges use more than the shared constant: "
        f"{sorted(setColours)}. Add the colour to S_COUNT_BADGE_COLOUR "
        f"rather than passing a literal."
    )


def testReadmeHtmlCommentsContainNoBlankLine():
    """A blank line in a README comment silently deletes the badges below it.

    The badge block lives inside ``<p align="center">``. A blank line
    ends that HTML block, and every ``<img>`` after it stops rendering --
    while the markdown still looks correct in an editor, the badge json
    is still published and correct on the badges branch, and no check
    anywhere reports a thing. It shipped exactly once: all seven count
    badges vanished from the front page and were noticed by a human
    reading the page, which is the only detector there was.

    A WHITESPACE-ONLY line counts as blank. That matters: the first
    attempted fix substituted spaces for the empty line, changed nothing,
    and made the blank line look innocent when it was the cause.
    """
    listLines = (_PATH_REPO / "README.md").read_text().splitlines()
    bInComment = False
    listOffenders = []
    for iIndex, sLine in enumerate(listLines, start=1):
        if not bInComment and "<!--" in sLine:
            bInComment = "-->" not in sLine[sLine.index("<!--"):]
            continue
        if bInComment:
            if not sLine.strip():
                listOffenders.append(iIndex)
            if "-->" in sLine:
                bInComment = False
    assert listOffenders == [], (
        f"README.md has a blank (or whitespace-only) line inside an HTML "
        f"comment at line(s) {listOffenders}. That ends the enclosing "
        f"<p align=\"center\"> block and every badge below it stops "
        f"rendering. Use a line containing '.' as a paragraph separator."
    )


def testTheMergeStatusDumpIsWrittenOutsideTheCheckout():
    """The resolved API response must not sit in the worktree.

    Keeping it in RUNNER_TEMP means no future glob, however careless,
    can publish it.
    """
    dictWorkflow = yaml.safe_load(
        (_PATH_WORKFLOWS / "badges.yml").read_text()
    )
    listSteps = dictWorkflow["jobs"]["publish-badges"]["steps"]
    listWriters = [
        dictStep.get("run", "") for dictStep in listSteps
        if "gateRuns.json" in (dictStep.get("run") or "")
        and "git rm" not in (dictStep.get("run") or "")
    ]
    assert listWriters, "no step references the merge-status dump"
    for sRun in listWriters:
        assert "RUNNER_TEMP" in sRun, (
            "gateRuns.json is read or written without RUNNER_TEMP, so "
            "it lands in the checkout where a glob can publish it."
        )


# A job's name IS its status-check name, which is the string a human
# searches for when adding a required check and the string a ruleset
# matches on. Two lanes shipped names that broke both uses: `browser`'s
# job was called "frontend (chromium)", invisible to anyone searching
# "browser", and `falsification` reused the tests matrix template, so
# `ubuntu-24.04:python-3.14` was emitted by two workflows and could not
# be required independently. Both stayed out of the required set while
# appearing to gate every pull request.
_DICT_MANUAL_ONLY_JOBS = {
    ("falsification.yml", "falsification-prepush"): (
        "github.event_name == 'workflow_dispatch' && "
        "(inputs.prepush_request != '' || inputs.prepush_patch != '')"
    ),
}

_T_MATRIX_TOKENS = (
    ("${{ matrix.os }}", "os"),
    ("${{ matrix.python-version }}", "python-version"),
    # The shard dimension. This list and the tool's are edited
    # independently ON PURPOSE -- the agreement test below is only
    # worth something if the two are derived separately -- so a new
    # matrix key has to be added in both places. Missing here, the
    # falsification lane's name kept a literal ``${{ matrix.shard }}``,
    # which no job reports and which, required, blocks every merge.
    ("${{ matrix.shard }}", "shard"),
)


def _flistExpandJobNames(sWorkflowName):
    """Return the concrete check names a workflow's jobs produce."""
    dictWorkflow = yaml.safe_load(
        (_PATH_WORKFLOWS / sWorkflowName).read_text()
    )
    listNames = []
    for dictJob in dictWorkflow.get("jobs", {}).values():
        sName = dictJob.get("name")
        if not sName:
            continue
        dictMatrix = (dictJob.get("strategy") or {}).get("matrix") or {}
        listExpanded = [sName]
        for sToken, sKey in _T_MATRIX_TOKENS:
            listValues = dictMatrix.get(sKey)
            if not isinstance(listValues, list):
                continue
            listExpanded = [
                sCandidate.replace(sToken, str(sValue))
                for sCandidate in listExpanded
                for sValue in listValues
            ]
        listNames.extend(
            _flistWithoutExcludedCells(listExpanded, sName, dictMatrix)
        )
    return listNames


def _flistWithoutExcludedCells(listNames, sNameTemplate, dictMatrix):
    """Drop the names of the cells a matrix ``exclude`` removes.

    Written apart from the tool's cell expansion on purpose, like the
    token list above: the agreement test is only worth something if the
    two are derived separately.
    """
    for dictExclude in dictMatrix.get("exclude") or []:
        sExcludedName = sNameTemplate
        for sToken, sKey in _T_MATRIX_TOKENS:
            if sKey in dictExclude:
                sExcludedName = sExcludedName.replace(
                    sToken, str(dictExclude[sKey]),
                )
        listNames = [sName for sName in listNames if sName != sExcludedName]
    return listNames


def testNoTwoMergeGateLanesProduceTheSameCheckName():
    """A required check must name exactly one lane.

    When two workflows emit the same check name, requiring it is
    satisfied by whichever one reports, so the other is not actually
    gating anything — and the ruleset gives no hint that this is so.
    """
    dictOwners = {}
    for sWorkflow in T_PRE_MERGE_WORKFLOWS:
        for sCheck in _flistExpandJobNames(sWorkflow):
            dictOwners.setdefault(sCheck, []).append(sWorkflow)
    dictCollisions = {
        sCheck: listOwners
        for sCheck, listOwners in dictOwners.items()
        if len(listOwners) > 1
    }
    assert dictCollisions == {}, (
        f"these check names are produced by more than one merge-gate "
        f"workflow, so requiring them cannot gate both: {dictCollisions}"
    )


def _fmoduleLoadRequiredCheckTool():
    """Import tools/syncRequiredChecks.py by path."""
    import importlib.util

    pathTool = _PATH_REPO / "tools" / "syncRequiredChecks.py"
    specTool = importlib.util.spec_from_file_location(
        "syncRequiredChecks", pathTool,
    )
    moduleTool = importlib.util.module_from_spec(specTool)
    specTool.loader.exec_module(moduleTool)
    return moduleTool


def testTheRequiredCheckToolCreatesTheRuleWhenItIsAbsent(monkeypatch):
    """A ruleset with no required-checks rule must be given one.

    The tool used to raise SystemExit here and tell the reader to add
    the rule in the GitHub UI. That is how `main` came to sit with NO
    required status checks on 2026-09-02 while `docs/testing.md` argued
    that branch protection is what makes the pre-merge-only split safe:
    the tool declined, nobody added it by hand, and a ruleset with zero
    required checks is indistinguishable on a pull request page from a
    healthy one -- every lane runs, every lane reports, and none of them
    gates.

    The rule must also be born non-empty: GitHub answers 422
    ("Expected at least 1 elements, got 0") for an empty list, so
    creating it and filling it cannot be two calls.
    """
    moduleTool = _fmoduleLoadRequiredCheckTool()

    dictRulesetWithoutTheRule = {
        "id": 1, "node_id": "x", "created_at": "", "updated_at": "",
        "_links": {}, "current_user_can_bypass": "never",
        "source": "o/r", "source_type": "Repository",
        "name": "main", "target": "branch", "enforcement": "active",
        "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"],
                                    "exclude": []}},
        "bypass_actors": [],
        "rules": [{"type": "deletion"}, {"type": "non_fast_forward"}],
    }

    class _ResultStub:
        stdout = json.dumps(dictRulesetWithoutTheRule)

    monkeypatch.setattr(
        moduleTool.subprocess, "run",
        lambda *args, **kwargs: _ResultStub(),
    )

    dictPayload = moduleTool.fdictBuildRulesetPayload(
        ["unit:ubuntu-24.04:python-3.14", "browser"],
    )

    listRules = [
        dictRule for dictRule in dictPayload["rules"]
        if dictRule["type"] == "required_status_checks"
    ]
    assert len(listRules) == 1, (
        "the tool did not create a required_status_checks rule for a "
        "ruleset that had none, so running it leaves main unprotected."
    )
    dictParameters = listRules[0]["parameters"]
    assert dictParameters["strict_required_status_checks_policy"] is True, (
        "the created rule omits the up-to-date requirement, which is "
        "what stops two stale-green pull requests merging a break."
    )
    assert [
        dictCheck["context"]
        for dictCheck in dictParameters["required_status_checks"]
    ] == ["unit:ubuntu-24.04:python-3.14", "browser"], (
        "the created rule must carry the derived contexts; GitHub "
        "rejects an empty required_status_checks list with a 422."
    )
    # The pre-existing rules survive, and the read-only fields the API
    # rejects on a PUT are stripped.
    listTypes = [dictRule["type"] for dictRule in dictPayload["rules"]]
    assert "deletion" in listTypes and "non_fast_forward" in listTypes, (
        "creating the rule dropped rules the ruleset already had."
    )
    for sField in moduleTool.T_READ_ONLY_FIELDS:
        assert sField not in dictPayload, (
            f"{sField} is read-only and must not be sent back on a PUT."
        )


def testTheRequiredCheckToolAgreesWithThisSuite():
    """``tools/syncRequiredChecks.py`` must gate the same lanes as this file.

    The tool writes the ruleset; this suite decides which lanes are
    merge gates. Two independent lists of the same thing is how a lane
    ends up enforced in one place and forgotten in the other, so they
    are compared rather than trusted to stay in step.
    """
    import importlib.util

    pathTool = _PATH_REPO / "tools" / "syncRequiredChecks.py"
    specTool = importlib.util.spec_from_file_location(
        "syncRequiredChecks", pathTool,
    )
    moduleTool = importlib.util.module_from_spec(specTool)
    specTool.loader.exec_module(moduleTool)

    assert set(moduleTool.T_GATE_WORKFLOWS) == set(T_PRE_MERGE_WORKFLOWS), (
        "syncRequiredChecks.py and this suite disagree about which "
        "workflows gate a merge."
    )
    setFromSuite = set()
    for sWorkflow in T_PRE_MERGE_WORKFLOWS:
        setFromSuite.update(_flistExpandJobNames(sWorkflow))
    assert moduleTool.DICT_MANUAL_ONLY_JOBS == _DICT_MANUAL_ONLY_JOBS
    for (sWorkflow, sJob), sCondition in _DICT_MANUAL_ONLY_JOBS.items():
        dictWorkflow = yaml.safe_load((_PATH_WORKFLOWS / sWorkflow).read_text())
        assert sJob in dictWorkflow["jobs"], "the manual-only catalog is stale"
        dictManual = dictWorkflow["jobs"][sJob]
        assert dictManual.get("if") == sCondition, "the manual-only condition drifted"
        setFromSuite.remove(dictManual["name"])
    assert set(moduleTool.flistRequiredContexts()) == setFromSuite, (
        "the tool and this suite expand the gate workflows to different "
        "check names; the ruleset would be written from the wrong set."
    )


def testPrepushMarkerSnapshotIncludesAsyncAndCollectionDecorators():
    dictWorkflow = yaml.safe_load((_PATH_WORKFLOWS / "falsification.yml").read_text())
    dictStep = next(dictStep for dictStep in dictWorkflow["jobs"]["falsification-prepush"]["steps"]
        if dictStep.get("id") == "validation")
    sSource = dictStep["run"].split("python - <<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
    nodeFunction = next(node for node in ast.parse(sSource).body
        if isinstance(node, ast.FunctionDef) and node.name == "flistReadMarkers")
    dictNamespace = {"ast": ast}
    exec(compile(ast.Module(body=[nodeFunction], type_ignores=[]), "<prepush-marker-snapshot>", "exec"), dictNamespace)
    flistReadMarkers = dictNamespace["flistReadMarkers"]
    sOriginal = ("pytestmark = pytest.mark.browser\n"
        "@pytest.mark.browser\nclass TestGroup:\n"
        "    @pytest.mark.falsification\n    def test_sync(self):\n        assert 1\n"
        "    @pytest.mark.falsification\n    async def test_async(self):\n        assert 2\n")
    listOriginal = flistReadMarkers(sOriginal)
    assert len(listOriginal) == 4 and isinstance(listOriginal[0], str)
    assert [tMarker[0] for tMarker in listOriginal[1:]] == ["TestGroup", "test_sync", "test_async"]
    listChanges = [
        ("assert 1", "assert 3", True),
        ("assert 2", "assert 4", True),
        ("    @pytest.mark.falsification\n    async", "    async", False),
        ("    @pytest.mark.falsification\n    async", "    @pytest.mark.browser\n    async", False),
        ("    @pytest.mark.falsification\n    def", "    def", False),
        ("@pytest.mark.browser\nclass", "@pytest.mark.docker\nclass", False),
        ("pytestmark = pytest.mark.browser", "pytestmark = pytest.mark.docker", False),
        ("pytestmark = pytest.mark.browser", "pytestmark: object = pytest.mark.browser", False),
    ]
    for sOld, sNew, bEqual in listChanges:
        assert sOriginal.count(sOld) == 1
        assert (flistReadMarkers(sOriginal.replace(sOld, sNew)) == listOriginal) is bEqual
    assert flistReadMarkers("pytestmark: object = pytest.mark.browser\n") != flistReadMarkers(
        "pytestmark: object = pytest.mark.docker\n")


@pytest.mark.parametrize("sScenario", ["clean", "pending-test", "unstaged-production",
    "staged-production", "staged-test", "advanced-head", "assume-unchanged", "skip-worktree"])
def testPrepushSourceClosureUsesFixedHeadAndCleanIndex(monkeypatch, sScenario):
    dictWorkflow = yaml.safe_load((_PATH_WORKFLOWS / "falsification.yml").read_text())
    dictStep = next(dictStep for dictStep in dictWorkflow["jobs"]["falsification-prepush"]["steps"]
        if dictStep.get("id") == "validation")
    sSource = dictStep["run"].split("python - <<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
    nodeSource = ast.parse(sSource)
    nodeGit = next(node for node in nodeSource.body if isinstance(node, ast.Assign)
        and any(isinstance(nodeTarget, ast.Name) and nodeTarget.id == "GIT" for nodeTarget in node.targets))
    listFunctions = [node for node in nodeSource.body if isinstance(node, ast.FunctionDef)
        and node.name in {"fnRequire", "fbaReadGit", "fnRequireSourceState"}]
    assert len(listFunctions) == 3 and all(type(sPart) is str for sPart in ast.literal_eval(nodeGit.value))
    dictNamespace = {"subprocess": subprocess}
    exec(compile(ast.Module(body=[nodeGit, *listFunctions], type_ignores=[]),
        "<prepush-source-closure>", "exec"), dictNamespace)
    listGit = dictNamespace["GIT"]
    fnRequireSourceState = dictNamespace["fnRequireSourceState"]
    with tempfile.TemporaryDirectory() as sDirectory:
        pathDirectory = Path(sDirectory)
        pathRepository, pathHome = pathDirectory / "repository", pathDirectory / "home"
        pathRepository.mkdir()
        pathHome.mkdir()
        pathPrevious = Path.cwd()
        try:
            monkeypatch.chdir(pathRepository)
            for sKey in list(os.environ):
                if sKey.startswith("GIT_"):
                    monkeypatch.delenv(sKey)
            for sKey, sValue in {"HOME": str(pathHome), "XDG_CONFIG_HOME": str(pathHome),
                "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
                "GIT_TERMINAL_PROMPT": "0", "GIT_AUTHOR_NAME": "Source closure test",
                "GIT_COMMITTER_NAME": "Source closure test", "GIT_AUTHOR_EMAIL": "source-closure@example.invalid",
                "GIT_COMMITTER_EMAIL": "source-closure@example.invalid"}.items():
                monkeypatch.setenv(sKey, sValue)

            def fnRunGit(listArguments):
                subprocess.run(listGit + listArguments, check=True, timeout=60,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)

            fnRunGit(["init", "-q", "--template=" + str(pathHome)])
            (pathRepository / "tests").mkdir()
            pathTest, pathProduction = pathRepository / "tests/testExample.py", pathRepository / "production.py"
            pathTest.write_text("assert 1\n")
            pathProduction.write_text("setting = 1\n")
            fnRunGit(["add", "--", "tests/testExample.py", "production.py"])
            fnRunGit(["commit", "-q", "-m", "Initial source"])
            sHead = subprocess.check_output(listGit + ["rev-parse", "HEAD"], timeout=60).decode().strip()
            baExpectedDiff = b""
            if sScenario not in {"clean", "advanced-head"}:
                pathTest.write_text("assert 2\n")
                baExpectedDiff = subprocess.check_output(listGit + ["diff", "--no-ext-diff", "--no-textconv",
                    "--binary", sHead, "--", "tests/testExample.py"], timeout=60)
                assert baExpectedDiff
            if sScenario in {"unstaged-production", "staged-production"}:
                pathProduction.write_text("setting = 2\n")
                if sScenario == "staged-production":
                    fnRunGit(["add", "--", "production.py"])
                    pathProduction.write_text("setting = 1\n")
            elif sScenario == "staged-test":
                fnRunGit(["add", "--", "tests/testExample.py"])
            elif sScenario in {"assume-unchanged", "skip-worktree"}:
                fnRunGit(["update-index", "--assume-unchanged" if sScenario == "assume-unchanged" else "--skip-worktree",
                    "--", "production.py"])
                pathProduction.write_text("setting = 2\n")
                assert not subprocess.check_output(listGit + ["diff", "--no-ext-diff", "--no-textconv",
                    sHead, "--", "production.py"], timeout=60)
            elif sScenario == "advanced-head":
                fnRunGit(["commit", "-q", "--allow-empty", "-m", "Advance without a source delta"])
                assert subprocess.check_output(listGit + ["rev-parse", "HEAD"], timeout=60).decode().strip() != sHead
                assert not subprocess.check_output(listGit + ["status", "--porcelain"], timeout=60)
            if sScenario in {"clean", "pending-test"}:
                fnRequireSourceState(sHead, baExpectedDiff)
            else:
                with pytest.raises(ValueError):
                    fnRequireSourceState(sHead, baExpectedDiff)
        finally:
            monkeypatch.chdir(pathPrevious)


def testOnlyTheCatalogedManualJobIsExcludedFromRequiredChecks(monkeypatch):
    moduleTool = _fmoduleLoadRequiredCheckTool()
    sCondition = _DICT_MANUAL_ONLY_JOBS[("falsification.yml", "falsification-prepush")]
    dictWorkflow = {"jobs": {
        "ordinary": {"name": "ordinary-check", "if": "false"},
        "falsification-prepush": {"name": "manual-check", "if": sCondition},
    }}
    with tempfile.TemporaryDirectory() as sDirectory:
        pathDirectory = Path(sDirectory)
        (pathDirectory / "falsification.yml").write_text(yaml.safe_dump(dictWorkflow))
        monkeypatch.setattr(moduleTool, "_PATH_WORKFLOWS", pathDirectory)
        assert moduleTool.flistExpandJobNames("falsification.yml") == ["ordinary-check"]


@pytest.mark.parametrize("sCondition", [None, "true", "github.event_name == 'pull_request'",
    "github.event_name == 'workflow_dispatch' && (inputs.prepush_request != '' || inputs.prepush_patch != '') "])
def testManualOnlyRequiredCheckExclusionRefusesAChangedCondition(monkeypatch, sCondition):
    moduleTool = _fmoduleLoadRequiredCheckTool()
    dictManual = {"name": "manual-check"}
    if sCondition is not None:
        dictManual["if"] = sCondition
    with tempfile.TemporaryDirectory() as sDirectory:
        pathDirectory = Path(sDirectory)
        (pathDirectory / "falsification.yml").write_text(yaml.safe_dump({
            "jobs": {"falsification-prepush": dictManual}}))
        monkeypatch.setattr(moduleTool, "_PATH_WORKFLOWS", pathDirectory)
        with pytest.raises(SystemExit, match="exact dispatch-only condition"):
            moduleTool.flistExpandJobNames("falsification.yml")


def testManualOnlyRequiredCheckCatalogRefusesAMissingJob(monkeypatch):
    moduleTool = _fmoduleLoadRequiredCheckTool()
    with tempfile.TemporaryDirectory() as sDirectory:
        pathDirectory = Path(sDirectory)
        (pathDirectory / "falsification.yml").write_text(yaml.safe_dump({
            "jobs": {"ordinary": {"name": "ordinary-check"}}}))
        monkeypatch.setattr(moduleTool, "_PATH_WORKFLOWS", pathDirectory)
        with pytest.raises(SystemExit, match="missing cataloged manual-only job"):
            moduleTool.flistExpandJobNames("falsification.yml")


def testManualOnlyRequiredCheckCatalogRefusesAnUnknownWorkflow(monkeypatch):
    moduleTool = _fmoduleLoadRequiredCheckTool()
    monkeypatch.setattr(moduleTool, "DICT_MANUAL_ONLY_JOBS", {
        ("retired.yml", "falsification-prepush"): "github.event_name == 'workflow_dispatch'"})
    with pytest.raises(SystemExit, match="unknown gate workflow"):
        moduleTool.flistRequiredContexts()


def testNoDerivedCheckNameCarriesAnUnexpandedMatrixToken():
    """A required check name must be one a job can actually report.

    The sync tool builds required-check names by substituting matrix
    values into each job's ``name:``. A dimension it does not know about
    survives as a literal ``${{ matrix.something }}``, and that name is
    reported by nothing -- so requiring it blocks every merge on a check
    that cannot arrive. The tool's docstring describes this failure for
    matrix include/exclude, where it REFUSES; an unknown dimension
    reaches the same place by failing open into a name instead.

    It was not hypothetical: the falsification lane's shard dimension
    was missing, so the tool offered two such names. Nothing had applied
    them yet, which is the only reason it had not been noticed.
    """
    import importlib.util

    pathTool = _PATH_REPO / "tools" / "syncRequiredChecks.py"
    specTool = importlib.util.spec_from_file_location(
        "syncRequiredChecks", pathTool,
    )
    moduleTool = importlib.util.module_from_spec(specTool)
    specTool.loader.exec_module(moduleTool)

    listOffenders = [
        sContext for sContext in moduleTool.flistRequiredContexts()
        if "${{" in sContext or "matrix." in sContext
    ]
    assert listOffenders == [], (
        "these derived check names still carry a matrix expression, so "
        "no job will ever report them and requiring one would block "
        f"every merge: {listOffenders}. Add the dimension to "
        "T_MATRIX_TOKENS in tools/syncRequiredChecks.py."
    )


@pytest.mark.falsification
def testTheRequiredCheckToolExpandsAMatrixExcludeToTheCellsThatRun():
    """An ``exclude`` removes exactly the cells it names from the names.

    The tool used to refuse any matrix carrying ``exclude``. A lane that
    drops cells therefore could not be synced at all, and anyone who
    worked around the refusal by listing every cell by hand would have
    left the ruleset requiring names the lane no longer reports.

    Kills: applying no ``exclude`` entry, so every cell of the plain
    product is offered as a required check name.
    """
    moduleTool = _fmoduleLoadRequiredCheckTool()

    listCells = moduleTool.flistExpandMatrixCells(
        "workflow.yml", "tests",
        {
            "os": ["a", "b"],
            "python-version": ["3.9", "3.10"],
            "exclude": [{"os": "a", "python-version": "3.10"}],
        },
    )

    assert listCells == [
        {"os": "a", "python-version": "3.9"},
        {"os": "b", "python-version": "3.9"},
        {"os": "b", "python-version": "3.10"},
    ], f"the excluded cell was not the only one removed: {listCells}"


@pytest.mark.falsification
def testTheRequiredCheckToolRefusesAnExcludeThatMatchesNoCell():
    """A misspelled ``exclude`` must stop the tool, not pass silently.

    GitHub ignores an exclude entry that matches nothing, so the cell
    the author meant to drop keeps running. A tool that believed the
    exclude had worked would derive a required set that is one name
    short of what the lane reports, and that name would never gate.

    Kills: accepting an exclude entry that removes nothing.
    """
    moduleTool = _fmoduleLoadRequiredCheckTool()

    with pytest.raises(SystemExit) as excinfoRefusal:
        moduleTool.flistExpandMatrixCells(
            "workflow.yml", "tests",
            {
                "os": ["a"],
                "python-version": ["3.9"],
                "exclude": [{"os": "a", "python-version": "3.99"}],
            },
        )

    assert "matches no cell" in str(excinfoRefusal.value)


@pytest.mark.falsification
def testThePullRequestMacosLaneRunsOnlyTheTwoEdgePythons():
    """Both macOS versions run only the Pythons that bracket the range.

    Four macOS unit checks per pull request: macOS 15 and 26, each with
    3.9 and 3.14. Every Python still runs on every pull request on
    Linux, and the eight macOS cells left out run nightly. The tool and
    this suite expand the matrix separately, so both are asserted.

    Kills: restoring a middle Python to either macOS in the
    pull-request lane, which returns the macOS queue to eight or more
    unit jobs (the last of which waited 114 minutes to start,
    2026-10-13).
    """
    moduleTool = _fmoduleLoadRequiredCheckTool()
    setExpected = {
        f"unit:{sOperatingSystem}:python-{sVersion}"
        for sOperatingSystem in ("macos-15", "macos-26")
        for sVersion in ("3.9", "3.14")
    }

    assert set(moduleTool.flistExpandJobNames("tests-macos.yml")) == setExpected
    assert set(_flistExpandJobNames("tests-macos.yml")) == setExpected


@pytest.mark.falsification
def testTheNightlyMacosMatrixCoversWhatThePullRequestLeavesOut():
    """Cells dropped from the pull-request lane must run somewhere.

    The pull-request lane runs fewer macOS cells to spare the runner
    queue. That is only an honest saving if the dropped cells still run
    on a schedule: otherwise "macOS 15, Python 3.12" is quietly
    untested, and nothing says so. The nightly lane must run the whole
    product of the operating systems and Pythons the pull-request lane
    names, and none of its names may look like a required ``unit:``
    check, or someone will add one to the ruleset and block every merge
    on a lane that never reports on a pull request.

    Kills: narrowing the nightly lane's operating systems or Pythons,
    which leaves cells the pull-request lane dropped untested.
    """
    dictPullRequestMatrix = yaml.safe_load(
        (_PATH_WORKFLOWS / "tests-macos.yml").read_text()
    )["jobs"]["tests"]["strategy"]["matrix"]
    setWholeProduct = {
        f"nightly:{sOperatingSystem}:python-{sVersion}"
        for sOperatingSystem in dictPullRequestMatrix["os"]
        for sVersion in dictPullRequestMatrix["python-version"]
    }

    listNightlyNames = _flistExpandJobNames("tests-macos-nightly.yml")

    assert set(listNightlyNames) == setWholeProduct, (
        "the nightly macOS lane does not run the full product of the "
        "operating systems and Pythons the pull-request lane names."
    )
    assert not any(sName.startswith("unit:") for sName in listNightlyNames)
    assert "tests-macos-nightly.yml" not in T_PRE_MERGE_WORKFLOWS


def _fdictLoadCallerPatchDecoder():
    dictWorkflow = yaml.safe_load((_PATH_WORKFLOWS / "falsification.yml").read_text())
    dictStep = next(dictStep for dictStep in dictWorkflow["jobs"]["falsification-prepush"]["steps"]
        if dictStep.get("id") == "validation")
    sSource = dictStep["run"].split("python - <<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
    listNodes = [node for node in ast.parse(sSource).body if (
        isinstance(node, ast.FunctionDef) and node.name in {"fnRequire", "fbaDecodeCallerPatch"}) or (
        isinstance(node, ast.Assign) and any(isinstance(nodeTarget, ast.Name)
            and nodeTarget.id in {"I_CALLER_PATCH_LIMIT", "I_CALLER_COMPRESSED_LIMIT"} for nodeTarget in node.targets))]
    assert len(listNodes) == 4
    dictNamespace = {"base64": base64, "zlib": zlib, "hashlib": hashlib, "re": re}
    exec(compile(ast.Module(body=listNodes, type_ignores=[]), "<caller-patch-decoder>", "exec"), dictNamespace)
    return dictNamespace


@pytest.mark.parametrize("sScenario", ["valid", "bad-base64", "noncanonical-base64", "bad-zlib",
    "truncated", "trailing", "concatenated", "expansion-bound", "decoded-size", "decoded-hash",
    "compressed-size", "compressed-hash", "bool-size", "unknown-key", "compressed-bound"])
def testCallerPatchDecoderRejectsUnboundedOrUnboundStreams(sScenario):
    dictNamespace = _fdictLoadCallerPatchDecoder()
    ffbaDecode = dictNamespace["fbaDecodeCallerPatch"]
    baPatch = b"diff --git a/tests/testExample.py b/tests/testExample.py\n"
    baCompressed = zlib.compress(baPatch)
    dictPin = {"iBytes": len(baPatch), "sSha256": hashlib.sha256(baPatch).hexdigest(),
        "iCompressedBytes": len(baCompressed), "sCompressedSha256": hashlib.sha256(baCompressed).hexdigest()}
    sEncoded = base64.b64encode(baCompressed).decode("ascii")
    if sScenario == "bad-base64":
        sEncoded = "!"
    elif sScenario == "noncanonical-base64":
        sEncoded += "\n"
    elif sScenario in {"bad-zlib", "truncated", "trailing", "concatenated", "expansion-bound"}:
        baCompressed = {"bad-zlib": b"not-zlib", "truncated": baCompressed[:-1],
            "trailing": baCompressed + b"x", "concatenated": baCompressed + zlib.compress(b""),
            "expansion-bound": zlib.compress(b"x" * (dictNamespace["I_CALLER_PATCH_LIMIT"] + 1))}[sScenario]
        sEncoded = base64.b64encode(baCompressed).decode("ascii")
        dictPin["iCompressedBytes"] = len(baCompressed)
        dictPin["sCompressedSha256"] = hashlib.sha256(baCompressed).hexdigest()
    elif sScenario == "decoded-size":
        dictPin["iBytes"] += 1
    elif sScenario == "decoded-hash":
        dictPin["sSha256"] = "0" * 64
    elif sScenario == "compressed-size":
        dictPin["iCompressedBytes"] += 1
    elif sScenario == "compressed-hash":
        dictPin["sCompressedSha256"] = "0" * 64
    elif sScenario == "bool-size":
        dictPin["iBytes"] = True
    elif sScenario == "unknown-key":
        dictPin["sUrl"] = "unavailable"
    elif sScenario == "compressed-bound":
        dictPin["iCompressedBytes"] = dictNamespace["I_CALLER_COMPRESSED_LIMIT"] + 1
    if sScenario == "valid":
        assert ffbaDecode(sEncoded, dictPin) == baPatch
    else:
        with pytest.raises((ValueError, zlib.error)):
            ffbaDecode(sEncoded, dictPin)


def testCallerModeKeepsTheSingleManualJobAndFixedValidationBoundary():
    dictWorkflow = yaml.safe_load((_PATH_WORKFLOWS / "falsification.yml").read_text())
    dictJob = dictWorkflow["jobs"]["falsification-prepush"]
    assert dictJob["if"] == _DICT_MANUAL_ONLY_JOBS[("falsification.yml", "falsification-prepush")]
    assert dictJob["runs-on"] == "ubuntu-24.04" and dictJob["timeout-minutes"] == 90
    assert dictJob["permissions"] == {"contents": "read"}
    dictCheckout = next(dictStep for dictStep in dictJob["steps"] if dictStep.get("uses", "").startswith("actions/checkout@"))
    assert dictCheckout["with"]["persist-credentials"] is False
    dictStep = next(dictStep for dictStep in dictJob["steps"] if dictStep.get("id") == "validation")
    sSource = dictStep["run"].split("python - <<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
    nodeSource = ast.parse(sSource)
    dictConstants = {node.targets[0].id: ast.literal_eval(node.value) for node in nodeSource.body
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id in {"T_CALLER_FILES", "T_CALLER_NODES", "T_GENERATED_LEDGERS"}}
    assert len(dictConstants["T_CALLER_FILES"]) == len(set(dictConstants["T_CALLER_FILES"])) == 12
    assert len(dictConstants["T_CALLER_NODES"]) == 5
    assert dictConstants["T_GENERATED_LEDGERS"] == ("styleInventory.json", "hostCapabilityInventory.json", "mutationInventory.json")
    assert "single-existing-falsification-test-v1" in sSource and "reviewed-caller-source-v1" in sSource
    assert "ACTIONS_JOB_LOG_REQUIRED_SEPARATE_CUSTODY" in sSource and "UNASSESSED" in sSource
    nodeDecoder = next(node for node in nodeSource.body if isinstance(node, ast.FunctionDef)
        and node.name == "fbaDecodeCallerPatch")
    assert not any(isinstance(node, ast.Attribute) and node.attr == "flush" for node in ast.walk(nodeDecoder))



def testPrepushGitPatchChildrenKeepPublicSourceAndPrivateEvidence():
    """Run real Git and tar staging with public source and private evidence."""
    dictWorkflow = yaml.safe_load((_PATH_WORKFLOWS / "falsification.yml").read_text())
    dictStep = next(dictStep for dictStep in dictWorkflow["jobs"]["falsification-prepush"]["steps"]
        if dictStep.get("id") == "validation")
    sSource = dictStep["run"].split("python - <<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
    listNodes = [node for node in ast.parse(sSource).body if (
        isinstance(node, ast.FunctionDef) and node.name in {
            "fnRequire", "fnWriteJson", "fiRunCommand", "fdictReadSource"}) or (
        isinstance(node, ast.Assign) and any(isinstance(nodeTarget, ast.Name)
            and nodeTarget.id == "GIT" for nodeTarget in node.targets))]
    assert len(listNodes) == 5
    sExtracted = ast.unparse(ast.Module(body=listNodes, type_ignores=[]))
    sChild = r"""
import datetime, hashlib, json, os, pathlib, stat, subprocess, sys

class BoundedCommandRunner:
    @staticmethod
    def run(listArgv, **dictKeywords):
        assert listArgv[:3] == ['/usr/bin/timeout', '--signal=TERM', '--kill-after=30s']
        assert listArgv[3].endswith('s')
        iSeconds = int(listArgv[3][:-1])
        assert 0 < iSeconds <= 60 and dictKeywords['check'] is False
        return subprocess.run(listArgv[4:], timeout=iSeconds, **dictKeywords)

pathWorkspace = pathlib.Path(sys.argv[1]).resolve()
pathRepository = pathWorkspace / 'repository'
pathRepository.mkdir(mode=0o700)
os.chdir(pathRepository)
pathEvidence = pathRepository / 'evidence'
pathEvidence.mkdir(mode=0o700)
dictNamespace = dict(globals(), subprocess=BoundedCommandRunner,
    PATH_EVIDENCE=pathEvidence, LIST_OPERATIONS=[])
""" + "\nexec(" + repr(sExtracted) + ", dictNamespace)\n" + r"""
listGit = dictNamespace['GIT']
pathTemplate = pathRepository / 'empty-template'
pathTemplate.mkdir(mode=0o700)
subprocess.run(listGit + ['init', '-q', '--template=' + str(pathTemplate)],
    check=True, timeout=60)
(pathRepository / 'tests').mkdir(mode=0o700)
pathSource = pathRepository / 'tests/testExample.py'
pathSource.write_bytes(b'assert 1\n')
pathSource.chmod(0o644)
pathPatch = pathEvidence / 'test.patch'
pathPatch.write_bytes(b'diff --git a/tests/testExample.py b/tests/testExample.py\n'
    b'--- a/tests/testExample.py\n+++ b/tests/testExample.py\n'
    b'@@ -1 +1 @@\n-assert 1\n+assert 2\n')
for sApply, sRemove in [('apply-patch', 'remove-test-patch'),
        ('apply-caller-patch', 'remove-caller-patch')]:
    assert dictNamespace['fiRunCommand'](sApply,
        listGit + ['apply', '--whitespace=error', '--', str(pathPatch)], 60) == 0
    dictNamespace['fdictReadSource']('tests/testExample.py')
    assert pathSource.read_bytes() == b'assert 2\n'
    assert stat.S_IMODE(pathSource.stat().st_mode) == 0o644
    assert dictNamespace['fiRunCommand'](sRemove,
        listGit + ['apply', '--reverse', '--whitespace=error', '--', str(pathPatch)], 60) == 0
    dictNamespace['fdictReadSource']('tests/testExample.py')
    assert pathSource.read_bytes() == b'assert 1\n'
    assert stat.S_IMODE(pathSource.stat().st_mode) == 0o644
pathUntouched = pathRepository / 'tests/testUnchanged.py'
pathUntouched.write_bytes(b'assert 3\n')
pathUntouched.chmod(0o644)
subprocess.run(listGit + ['add', '--', 'tests/testExample.py', 'tests/testUnchanged.py'],
    check=True, timeout=60)
subprocess.run(listGit + ['-c', 'user.name=Source regression',
    '-c', 'user.email=source-regression@example.invalid', 'commit', '-qm', 'Baseline source'],
    check=True, timeout=60)
pathArchive = pathEvidence / 'ledger-source.tar'
assert dictNamespace['fiRunCommand']('archive-ledger-baseline',
    listGit + ['archive', '--format=tar', '--output=' + str(pathArchive), 'HEAD'], 60) == 0
pathPrivateSource = pathRepository.parent / 'private-tar-source'
pathPrivateSource.mkdir(mode=0o700)
assert dictNamespace['fiRunCommand']('probe-private-tar',
    ['tar', '--no-same-owner', '-xf', str(pathArchive), '-C', str(pathPrivateSource)], 60) == 0
assert stat.S_IMODE((pathPrivateSource / 'tests/testUnchanged.py').stat().st_mode) == 0o600
try:
    dictNamespace['fdictReadSource']('tests/testUnchanged.py', pathRoot=pathPrivateSource)
except ValueError as errorSource:
    assert str(errorSource) == 'Existing regular test required'
else:
    raise AssertionError('Private tar source was accepted as public source')
pathLedgerSource = pathRepository.parent / 'ledger-source'
pathLedgerSource.mkdir(mode=0o700)
assert dictNamespace['fiRunCommand']('extract-ledger-baseline',
    ['tar', '--no-same-owner', '-xf', str(pathArchive), '-C', str(pathLedgerSource)], 60) == 0
for sName in ['tests/testExample.py', 'tests/testUnchanged.py']:
    dictNamespace['fdictReadSource'](sName, pathRoot=pathLedgerSource)
assert dictNamespace['fiRunCommand']('check-ledger-copy-patch',
    listGit + ['-C', str(pathLedgerSource), 'apply', '--check', '--whitespace=error', '--', str(pathPatch)], 60) == 0
assert dictNamespace['fiRunCommand']('apply-ledger-copy-patch',
    listGit + ['-C', str(pathLedgerSource), 'apply', '--whitespace=error', '--', str(pathPatch)], 60) == 0
for sName in ['tests/testExample.py', 'tests/testUnchanged.py']:
    dictNamespace['fdictReadSource'](sName, pathRoot=pathLedgerSource)
assert (pathLedgerSource / 'tests/testExample.py').read_bytes() == b'assert 2\n'
assert (pathLedgerSource / 'tests/testUnchanged.py').read_bytes() == b'assert 3\n'
assert pathSource.read_bytes() == b'assert 1\n'
assert stat.S_IMODE(pathLedgerSource.stat().st_mode) == 0o700
assert stat.S_IMODE(pathPrivateSource.stat().st_mode) == 0o700
assert stat.S_IMODE(pathArchive.stat().st_mode) == 0o600
assert dictNamespace['fiRunCommand']('probe-private-mask',
    [sys.executable, '-I', '-S', '-B', '-c',
        "import pathlib; pathlib.Path('private-child.bin').write_bytes(b'private')"], 60) == 0
assert stat.S_IMODE((pathRepository / 'private-child.bin').stat().st_mode) == 0o600
assert stat.S_IMODE(pathPatch.stat().st_mode) == 0o600
assert stat.S_IMODE((pathEvidence / 'operations.json').stat().st_mode) == 0o600
assert stat.S_IMODE(pathEvidence.stat().st_mode) == 0o700
assert os.umask(0o077) == 0o077
assert [dictOperation['sStage'] for dictOperation in dictNamespace['LIST_OPERATIONS']] == [
    'apply-patch', 'remove-test-patch', 'apply-caller-patch', 'remove-caller-patch',
    'archive-ledger-baseline', 'probe-private-tar', 'extract-ledger-baseline',
    'check-ledger-copy-patch', 'apply-ledger-copy-patch', 'probe-private-mask']
print(json.dumps({'iStages': 10, 'iParentMask': 0o077}))
"""
    dictEnvironment = {sKey: sValue for sKey, sValue in os.environ.items() if not sKey.startswith("GIT_")}
    dictEnvironment.update({"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull, "GIT_TERMINAL_PROMPT": "0"})
    with tempfile.TemporaryDirectory() as sDirectory:
        processChild = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", sChild, sDirectory],
            cwd=Path(sDirectory).resolve(), env=dictEnvironment, umask=0o077, timeout=180,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
    assert processChild.returncode == 0, processChild.stdout + processChild.stderr
    assert json.loads(processChild.stdout) == {"iStages": 10, "iParentMask": 0o077}


def _fdictLoadHandoverPrepushHelpers():
    dictWorkflow = yaml.safe_load((_PATH_WORKFLOWS / "falsification.yml").read_text())
    dictStep = next(dictStep for dictStep in dictWorkflow["jobs"]["falsification-prepush"]["steps"]
        if dictStep.get("id") == "validation")
    sSource = dictStep["run"].split("python - <<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
    listNodes = [node for node in ast.parse(sSource).body if (
        isinstance(node, ast.FunctionDef) and node.name in {
            "fnRequire", "fbaDecodeHandoverPatch", "fnRequireHandoverRegistry"}) or (
        isinstance(node, ast.Assign) and any(isinstance(nodeTarget, ast.Name)
            and nodeTarget.id in {"I_HANDOVER_PATCH_LIMIT", "S_HANDOVER_NODE"} for nodeTarget in node.targets))]
    assert len(listNodes) == 5
    dictNamespace = {"ast": ast, "base64": base64, "zlib": zlib, "hashlib": hashlib, "re": re}
    exec(compile(ast.Module(body=listNodes, type_ignores=[]), "<handover-prepush-helpers>", "exec"), dictNamespace)
    return dictNamespace


@pytest.mark.parametrize("sScenario", ["larger-than-caller", "truncated", "trailing", "concatenated",
    "expansion-bound", "decoded-size", "decoded-hash", "compressed-size", "compressed-hash",
    "bool-size", "unknown-key", "noncanonical-base64", "invalid-utf8"])
def testHandoverPatchDecoderKeepsItsOwnClosedExpansionBoundary(sScenario):
    dictNamespace = _fdictLoadHandoverPrepushHelpers()
    baPatch = b"x" * 100000
    if sScenario == "expansion-bound":
        baPatch = b"x" * (dictNamespace["I_HANDOVER_PATCH_LIMIT"] + 1)
    elif sScenario == "invalid-utf8":
        baPatch = b"\xff"
    baCompressed = zlib.compress(baPatch)
    if sScenario == "truncated":
        baCompressed = baCompressed[:-1]
    elif sScenario == "trailing":
        baCompressed += b"x"
    elif sScenario == "concatenated":
        baCompressed += zlib.compress(b"")
    dictPin = {"iBytes": min(len(baPatch), dictNamespace["I_HANDOVER_PATCH_LIMIT"]),
        "sSha256": hashlib.sha256(baPatch).hexdigest(), "iCompressedBytes": len(baCompressed),
        "sCompressedSha256": hashlib.sha256(baCompressed).hexdigest()}
    sEncoded = base64.b64encode(baCompressed).decode("ascii")
    if sScenario in {"decoded-size", "compressed-size"}:
        dictPin["iBytes" if sScenario == "decoded-size" else "iCompressedBytes"] -= 1
    elif sScenario in {"decoded-hash", "compressed-hash"}:
        dictPin["sSha256" if sScenario == "decoded-hash" else "sCompressedSha256"] = "0" * 64
    elif sScenario == "bool-size":
        dictPin["iBytes"] = True
    elif sScenario == "unknown-key":
        dictPin["sUrl"] = "unavailable"
    elif sScenario == "noncanonical-base64":
        sEncoded += "\n"
    if sScenario == "larger-than-caller":
        assert dictNamespace["fbaDecodeHandoverPatch"](sEncoded, dictPin) == baPatch
        with pytest.raises(ValueError):
            _fdictLoadCallerPatchDecoder()["fbaDecodeCallerPatch"](sEncoded, dictPin)
    else:
        with pytest.raises((ValueError, zlib.error)):
            dictNamespace["fbaDecodeHandoverPatch"](sEncoded, dictPin)


def testHandoverRegistryAllowsOnlyTheExactCredentialAnchor():
    dictNamespace = _fdictLoadHandoverPrepushHelpers()
    sNode = dictNamespace["S_HANDOVER_NODE"]
    sOld = '        if containerLock.fdictReadLockHolder(dictJob.get("sResourceName", "")):\n'
    sOriginal = "guard = 'held'\nFalsification(nodeid=" + repr(sNode) + ", source=" + repr(
        "vaibify/gui/agentCouncilCredentialTestRecovery.py") + ", old=" + repr(sOld) + ", new='        if False:\\n')\n"
    sProposed = sOriginal.replace(repr(sOld), repr("        if bHeld:\n"))
    dictNamespace["fnRequireHandoverRegistry"](sOriginal.encode(), sProposed.encode())
    for sInvalid in (
        sProposed.replace("guard = 'held'", "guard = 'removed'"),
        sProposed + sProposed,
        sProposed.replace("if False", "if True"),
        sProposed.replace("if bHeld", "if True"),
        sProposed.replace("agentCouncilCredentialTestRecovery.py", "different.py"),
    ):
        with pytest.raises(ValueError):
            dictNamespace["fnRequireHandoverRegistry"](sOriginal.encode(), sInvalid.encode())


def testHandoverGeneratorCopyHasItsOwnCompleteFixedInputRoots():
    dictWorkflow = yaml.safe_load((_PATH_WORKFLOWS / "falsification.yml").read_text())
    dictJob = dictWorkflow["jobs"]["falsification-prepush"]
    dictStep = next(dictStep for dictStep in dictJob["steps"] if dictStep.get("id") == "validation")
    sSource = dictStep["run"].split("python - <<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
    nodeSource = ast.parse(sSource)
    nodeGenerator = next(node for node in nodeSource.body if isinstance(node, ast.FunctionDef)
        and node.name == "fnGenerateHandoverLedgers")
    nodeArchive = next(node for node in ast.walk(nodeGenerator) if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name) and node.func.id == "fiRunPhase"
        and isinstance(node.args[0], ast.Constant) and node.args[0].value == "archive-ledger-baseline")
    assert isinstance(nodeArchive.args[1], ast.BinOp)
    assert [ast.literal_eval(node) for node in nodeArchive.args[1].right.elts[-4:]] == ["--", "vaibify", "tools", "tests"]
    sGenerator = ast.get_source_segment(sSource, nodeGenerator)
    assert "fdictReadInventorySource(pathSource)" in sGenerator
    assert "Generator changed non-ledger source" in sGenerator
    assert "generator-only snapshot, not full repository/runtime proof" in sGenerator
    assert "134217728" in sGenerator and "1048576" in sGenerator
    nodeInventory = next(node for node in nodeSource.body if isinstance(node, ast.FunctionDef)
        and node.name == "fdictReadInventorySource")
    setBounds = {node.value for node in ast.walk(nodeInventory)
        if isinstance(node, ast.Constant) and type(node.value) is int}
    assert {5000, 16777216, 134217728} <= setBounds
    dictConstants = {node.targets[0].id: ast.literal_eval(node.value) for node in nodeSource.body
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id in {"T_HANDOVER_FILES", "T_HANDOVER_NEW_FILES"}}
    assert len(dictConstants["T_HANDOVER_FILES"]) == len(set(dictConstants["T_HANDOVER_FILES"])) == 36
    assert dictConstants["T_HANDOVER_NEW_FILES"] == ("tests/testCanonicalMetadataCoordination.py",
        "tests/testNativeHostHandover.py", "vaibify/gui/nativeHostHandover.py")
    assert all(sName.startswith(("vaibify/", "tests/")) for sName in dictConstants["T_HANDOVER_FILES"])


def testHandoverModeStagesAndRestoresTheExactNewFilesWithRealGit():
    dictWorkflow = yaml.safe_load((_PATH_WORKFLOWS / "falsification.yml").read_text())
    dictJob = dictWorkflow["jobs"]["falsification-prepush"]
    assert dictJob["permissions"] == {"contents": "read"} and dictJob["runs-on"] == "ubuntu-24.04"
    assert dictJob["if"] == _DICT_MANUAL_ONLY_JOBS[("falsification.yml", "falsification-prepush")]
    dictStep = next(dictStep for dictStep in dictJob["steps"] if dictStep.get("id") == "validation")
    sSource = dictStep["run"].split("python - <<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
    sChild = r'''
import ast, base64, datetime, hashlib, json, os, pathlib, re, stat, subprocess, sys, zlib
pathRoot = pathlib.Path(sys.argv[1])
pathEvidence = pathRoot.parent / 'evidence'
pathEvidence.mkdir(mode=0o700)
os.chdir(pathRoot)
os.umask(0o077)
nodeSource = ast.parse(sys.argv[2])
setFunctions = {'fnRequire','fnWriteJson','fiRunCommand','fbaReadGit','fdictReadSource',
    'fnRequireCallerPin','fbaDecodeHandoverPatch','ftReadHandoverRequest','fnRequireHandoverSource'}
setConstants = {'GIT','I_HANDOVER_PATCH_LIMIT','T_HANDOVER_FILES','T_HANDOVER_NEW_FILES'}
listNodes = [node for node in nodeSource.body if (
    isinstance(node, ast.FunctionDef) and node.name in setFunctions) or (
    isinstance(node, ast.Assign) and any(isinstance(nodeTarget, ast.Name) and nodeTarget.id in setConstants for nodeTarget in node.targets))]
assert len(listNodes) == len(setFunctions) + len(setConstants)
class BoundedCommandRunner:
    check_output = staticmethod(subprocess.check_output)
    @staticmethod
    def run(listArgv, **dictKeywords):
        assert listArgv[:3] == ['/usr/bin/timeout','--signal=TERM','--kill-after=30s']
        assert listArgv[3].endswith('s')
        return subprocess.run(listArgv[4:], timeout=int(listArgv[3][:-1]), **dictKeywords)
dictNamespace = dict(globals(), subprocess=BoundedCommandRunner, PATH_EVIDENCE=pathEvidence, LIST_OPERATIONS=[])
exec(compile(ast.Module(body=listNodes,type_ignores=[]),'<actual-handover-staging-helpers>','exec'),dictNamespace)
listGit = dictNamespace['GIT']
subprocess.run(listGit + ['init','-q'],check=True)
subprocess.run(listGit + ['config','user.name','Fixture'],check=True)
subprocess.run(listGit + ['config','user.email','fixture@example.invalid'],check=True)
dictOriginal = {}
dictProposed = {}
for iIndex, sName in enumerate(dictNamespace['T_HANDOVER_FILES']):
    pathFile = pathRoot / sName
    pathFile.parent.mkdir(parents=True, exist_ok=True)
    dictProposed[sName] = ('# proposed-' + str(iIndex) + '\n').encode()
    if sName not in dictNamespace['T_HANDOVER_NEW_FILES']:
        dictOriginal[sName] = ('# original-' + str(iIndex) + '\n').encode()
        pathFile.write_bytes(dictOriginal[sName]);pathFile.chmod(0o644)
subprocess.run(listGit + ['add','--all'],check=True)
subprocess.run(listGit + ['commit','-qm','Fixture'],check=True)
sHead = subprocess.check_output(listGit + ['rev-parse','HEAD']).decode().strip()
os.environ['GITHUB_SHA'] = sHead
for sName, baValue in dictProposed.items():
    (pathRoot/sName).write_bytes(baValue)
listDiff = listGit + ['diff','--no-ext-diff','--no-textconv']
baTracked = subprocess.check_output(listDiff + ['--binary','HEAD','--'])
dictChunks = {}
for baChunk in baTracked.split(b'diff --git ')[1:]:
    sName = baChunk.splitlines()[0].split(b' b/',1)[1].decode()
    dictChunks[sName] = b'diff --git ' + baChunk
for sName in dictNamespace['T_HANDOVER_NEW_FILES']:
    processDiff = subprocess.run(listDiff + ['--no-index','--','/dev/null',sName],capture_output=True,check=False)
    assert processDiff.returncode == 1
    dictChunks[sName] = processDiff.stdout
baPatch = b''.join(dictChunks[sName] for sName in dictNamespace['T_HANDOVER_FILES'])
for sName, baValue in dictOriginal.items():
    (pathRoot/sName).write_bytes(baValue)
for sName in dictNamespace['T_HANDOVER_NEW_FILES']:
    (pathRoot/sName).unlink()
def fdictMakePin(baValue):
    return {'iBytes':len(baValue),'sSha256':hashlib.sha256(baValue).hexdigest(),
        'sGitObject':hashlib.sha1(b'blob '+str(len(baValue)).encode()+b'\0'+baValue).hexdigest()}
listFiles = [{'sPath':sName,'dictOriginal':fdictMakePin(dictOriginal[sName]) if sName in dictOriginal else None,
    'dictProposed':fdictMakePin(dictProposed[sName])} for sName in dictNamespace['T_HANDOVER_FILES']]
baCompressed = zlib.compress(baPatch)
dictPatch = {'iBytes':len(baPatch),'sSha256':hashlib.sha256(baPatch).hexdigest(),
    'iCompressedBytes':len(baCompressed),'sCompressedSha256':hashlib.sha256(baCompressed).hexdigest()}
dictInputs = {'prepush_patch':base64.b64encode(baCompressed).decode()}
dictRequest = {'sSchema':'reviewed-native-handover-source-v1','sHead':sHead,'dictPatch':dictPatch,'listFiles':listFiles}
assert dictNamespace['ftReadHandoverRequest'](dictInputs,dictRequest) == (sHead,listFiles,baPatch)
for sFault in ('unknown-key','reordered','new-original','wrong-head'):
    dictInvalid = json.loads(json.dumps(dictRequest))
    if sFault == 'unknown-key':dictInvalid['sUrl']='unavailable'
    elif sFault == 'reordered':dictInvalid['listFiles'].reverse()
    elif sFault == 'wrong-head':dictInvalid['sHead']='0'*40
    else:
        next(dictFile for dictFile in dictInvalid['listFiles'] if dictFile['sPath'] in dictNamespace['T_HANDOVER_NEW_FILES'])['dictOriginal']=fdictMakePin(b'x')
    try:dictNamespace['ftReadHandoverRequest'](dictInputs,dictInvalid)
    except ValueError:pass
    else:raise AssertionError(sFault)
dictNamespace['fnRequireHandoverSource'](sHead,listFiles,False,b'')
pathPatch = pathEvidence/'test.patch';pathPatch.write_bytes(baPatch)
dictNamespace['fiRunCommand']('apply-handover-patch',listGit+['apply','--whitespace=error','--',str(pathPatch)],60)
baDelta = subprocess.check_output(listDiff + ['--binary',sHead,'--'])
dictNamespace['fnRequireHandoverSource'](sHead,listFiles,True,baDelta)
assert all(stat.S_IMODE((pathRoot/sName).stat().st_mode)==0o644 for sName in dictNamespace['T_HANDOVER_NEW_FILES'])
pathExtra = pathRoot/'unexpected.py';pathExtra.write_bytes(b'# extra\n')
try:dictNamespace['fnRequireHandoverSource'](sHead,listFiles,True,baDelta)
except ValueError:pass
else:raise AssertionError('Extra untracked source accepted')
pathExtra.unlink()
sOld = next(iter(dictOriginal))
subprocess.run(listGit+['update-index','--skip-worktree','--',sOld],check=True)
try:dictNamespace['fnRequireHandoverSource'](sHead,listFiles,True,baDelta)
except ValueError:pass
else:raise AssertionError('Skip-worktree source accepted')
subprocess.run(listGit+['update-index','--no-skip-worktree','--',sOld],check=True)
dictNamespace['fiRunCommand']('remove-handover-patch',listGit+['apply','--reverse','--whitespace=error','--',str(pathPatch)],60)
dictNamespace['fnRequireHandoverSource'](sHead,listFiles,False,b'')
assert all(not os.path.lexists(pathRoot/sName) for sName in dictNamespace['T_HANDOVER_NEW_FILES'])
assert all(stat.S_IMODE(pathFile.stat().st_mode)==0o600 for pathFile in pathEvidence.iterdir())
assert os.umask(0o077)==0o077
'''
    with tempfile.TemporaryDirectory() as sTemporary:
        pathRoot = Path(sTemporary) / "source"
        pathRoot.mkdir()
        dictEnvironment = {sName: sValue for sName, sValue in os.environ.items() if not sName.startswith("GIT_")}
        dictEnvironment.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"})
        processChild = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", sChild, str(pathRoot), sSource],
            env=dictEnvironment, capture_output=True, text=True, timeout=90, check=False)
        assert processChild.returncode == 0, processChild.stdout + processChild.stderr
