"""Check repository-owned agent documentation and its path references."""

import re
import subprocess
import sys
from pathlib import Path


__all__ = [
    "fnMain",
    "flistFindAgentsFiles",
    "flistExtractPaths",
    "flistExtractBareFilenames",
]


REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_ROOT = REPO_ROOT / ".claude" / "skills"

REGEX_MD_LINK = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
REGEX_SLASHED_PATH = re.compile(
    r"`([A-Za-z0-9_./-]+/[A-Za-z0-9_./-]+\.(?:py|md|js|rst|json|yml|yaml|ts|txt|ini|cfg|toml))`"
)
REGEX_BARE_FILENAME = re.compile(
    r"`([A-Za-z0-9_-]+\.(?:py|md|js|rst|json|yml|yaml|ts|txt|ini|cfg|toml))`"
)
SET_SCHEME_PREFIXES = ("http://", "https://", "mailto:", "#")
# Backticked filenames that AGENTS.md / SKILL.md docs name but that do
# not (and should not) resolve to a concrete file in the source tree.
# Two categories live here:
#   * Generic/illustrative filenames used as templates ("Routes.py").
#   * Per-machine runtime artifacts written into the container/repo at
#     runtime ("state.json", "pipeline_state.json") that are gitignored
#     and therefore absent from the source tree.
SET_GENERIC_FILENAME_EXAMPLES = {
    "Routes.py",
    "metricsRoutes.py",
    "userRoutes.py",
    "state.json",
    "pipeline_state.json",
    # Written into the RESEARCHER's repository at runtime (the
    # environment snapshot and the sync-status sidecar), so they exist
    # in no vaibify checkout. An untracked scratch copy can make one
    # resolve locally and not in CI, which is how the gap ships.
    "environment.json",
    "syncStatus.json",
    # THE RESEARCHER'S OWN project configuration -- the file agent docs
    # name most often, and one that exists in no vaibify checkout,
    # because `.gitignore` lists it precisely so a maintainer's own
    # vaibify.yml for this repository is never committed. It cost 32
    # red checks on one pull request (2026-09-21). It is listed here
    # for its NAME rather than its absence: `fbPathIsGitIgnored` now
    # refuses any gitignored resolution, so the class is closed either
    # way, and this entry keeps the report quiet about a filename the
    # docs will go on naming forever.
    "vaibify.yml",
}


# Nested checkouts are not repository content. `.git` was always
# excluded; agent worktrees under `.claude/worktrees/` must be too, and
# not merely to quieten the report. They are a false NEGATIVE source:
# `fbBareFilenameResolves` searches the whole tree, so a reference to a
# file deleted on this branch still resolves against a worktree that
# predates the deletion, and the check passes while CI -- which has no
# worktrees -- fails. Discovered when withdrawing the host-side
# director module left two live worktrees holding the old docs.
#
# The parts are matched RELATIVE to the repository root, never against
# the absolute path. The first version of this exclusion matched
# absolute parts, so running inside a worktree -- where the root itself
# lives under `worktrees/` -- excluded EVERY file, found zero documents
# and exited 0. A scan that reports clean because it looked at nothing
# is the failure this whole tool exists to prevent, which is why
# `fnCheckAgentDocs` now refuses an empty document set outright.
SET_EXCLUDED_TREE_PARTS = (".git", "worktrees")


def fbPathIsInsideExcludedTree(pathCandidate):
    """Exclude nested checkouts and the repository-root vendor tree."""
    try:
        pathRelative = pathCandidate.resolve().relative_to(REPO_ROOT.resolve())
    except ValueError:
        return True
    return pathRelative.parts[:1] == ("vendor",) or any(
        sPart in SET_EXCLUDED_TREE_PARTS for sPart in pathRelative.parts
    )


def flistFindAgentsFiles(pathRoot):
    """Return every AGENTS.md and SKILL.md under the repo."""
    listResults = sorted(pathRoot.rglob("AGENTS.md"))
    if SKILL_ROOT.exists():
        listResults.extend(sorted(SKILL_ROOT.rglob("SKILL.md")))
    return [p for p in listResults if not fbPathIsInsideExcludedTree(p)]


def flistExtractPaths(sContent):
    """Return a list of relative paths referenced in a doc."""
    listRaw = REGEX_MD_LINK.findall(sContent)
    listRaw.extend(REGEX_SLASHED_PATH.findall(sContent))
    return [
        s.split("#", 1)[0]
        for s in listRaw
        if not s.startswith(SET_SCHEME_PREFIXES) and "://" not in s
    ]


def flistExtractBareFilenames(sContent):
    """Return backticked bare filenames (no slash) that look like file refs."""
    listRaw = REGEX_BARE_FILENAME.findall(sContent)
    return [s for s in listRaw if s not in SET_GENERIC_FILENAME_EXAMPLES]


def fbPathIsGitIgnored(pathCandidate):
    """Return True when git would ignore this path.

    THE CLASS BEHIND THE INSTANCE. A reference that resolves only
    against a gitignored file resolves on the machine that has one and
    nowhere else -- which is the exact opposite of what this tool is
    for. The prose above already warned about "an untracked scratch
    copy"; warning is not enforcement, and the next maintainer to write
    ``vaibify.yml`` in a skill would have met the same 32 red checks.

    An unreadable git (no repository, no git on PATH) answers False:
    this tool must never fail a run over its own convenience check, and
    CI is the environment where the answer matters and git is present.
    """
    try:
        processResult = subprocess.run(
            ["git", "check-ignore", "-q", str(pathCandidate)],
            cwd=str(REPO_ROOT), capture_output=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return processResult.returncode == 0


def _fbExistsAndIsTracked(pathCandidate):
    """Return True when the path exists AND git would not ignore it."""
    if not pathCandidate.exists():
        return False
    return not fbPathIsGitIgnored(pathCandidate)


def fbReferenceResolves(pathDoc, sReference):
    """Return True when sReference resolves relative to the doc or repo root."""
    if sReference.startswith("/"):
        return _fbExistsAndIsTracked(REPO_ROOT / sReference.lstrip("/"))
    if _fbExistsAndIsTracked((pathDoc.parent / sReference).resolve()):
        return True
    return _fbExistsAndIsTracked(REPO_ROOT / sReference)


def fbBareFilenameResolves(pathDoc, sFilename):
    """Return True when sFilename exists anywhere searchable under the repo."""
    if _fbExistsAndIsTracked(pathDoc.parent / sFilename):
        return True
    if _fbExistsAndIsTracked(REPO_ROOT / sFilename):
        return True
    for pathMatch in REPO_ROOT.rglob(sFilename):
        if fbPathIsInsideExcludedTree(pathMatch):
            continue
        if fbPathIsGitIgnored(pathMatch):
            continue
        return True
    return False


def flistBrokenReferences(pathDoc):
    """Return the list of broken path references found in pathDoc."""
    sContent = pathDoc.read_text(encoding="utf-8")
    listBroken = []
    for sRef in flistExtractPaths(sContent):
        if not fbReferenceResolves(pathDoc, sRef):
            listBroken.append(sRef)
    for sRef in flistExtractBareFilenames(sContent):
        if not fbBareFilenameResolves(pathDoc, sRef):
            listBroken.append(sRef)
    return listBroken


def fnReportAndExit(listFailures):
    """Print any failures and exit with status 1 if non-empty."""
    if not listFailures:
        print("All AGENTS.md and SKILL.md path references resolve.")
        return 0
    print("Broken path references:")
    for pathDoc, sRef in listFailures:
        sRelative = pathDoc.relative_to(REPO_ROOT)
        print(f"  {sRelative}: {sRef}")
    return 1


def fnMain():
    """Entry point invoked by CI."""
    listDocs = flistFindAgentsFiles(REPO_ROOT)
    if not listDocs:
        # Zero documents is never a pass. This repository always
        # carries a root AGENTS.md, so an empty set means the discovery
        # broke -- a bad exclusion, a wrong root -- and reporting
        # success for having examined nothing is exactly the class of
        # failure this tool checks for in the docs it reads.
        print(
            "Found no AGENTS.md or SKILL.md to check under "
            f"{REPO_ROOT}. Discovery is broken; this is a failure, not "
            "a clean run."
        )
        return 1
    listFailures = []
    for pathDoc in listDocs:
        for sRef in flistBrokenReferences(pathDoc):
            listFailures.append((pathDoc, sRef))
    return fnReportAndExit(listFailures)


if __name__ == "__main__":
    sys.exit(fnMain())
