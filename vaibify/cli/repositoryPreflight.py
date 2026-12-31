"""Ask each repository's remote whether the configured version exists.

The ``branch:`` key names a branch, a tag or a full commit hash.

A project's wizard-written ``branch: main`` met a remote whose default
branch is ``master``, and the container started without that
repository after an hour of building (a live start, 2026-09-21). The
remote answers the same question in a second through ``git ls-remote``,
which also names its default branch -- so the refusal can say what to
write instead of only what was wrong. A remote that cannot be asked
(no network, authentication the host does not hold) reports NOT
CHECKED: the entrypoint categorises those failures itself, and a
network miss is not evidence about a branch.
"""

import os
import re
import subprocess

from vaibify.reproducibility.gitHardening import (
    LIST_GIT_HARDENING_CONFIG, fcontextOpenHermeticGitInvocation,
)

from .preflightResult import (
    PreflightResult, S_LEVEL_FAIL, S_LEVEL_NOT_CHECKED, S_SCOPE_PROJECT,
)


__all__ = [
    "RemoteUnreachableError",
    "S_FILE_ABSENT",
    "S_FILE_PRESENT",
    "S_FILE_UNKNOWN",
    "S_PREFLIGHT_NAME",
    "fsGithubProjectFileVerdict",
    "fdictProbeRepositoryBranch",
    "flistMissingBranches",
    "flistRepositoryEntriesFromUrls",
    "fpreflightRepositoryBranches",
    "fsDefaultBranchOfRemote",
    "fsInstallMethodForRepository",
    "fsRepositoryNameFromUrl",
]


S_PREFLIGHT_NAME = "repository-branches"
F_REMOTE_TIMEOUT_SECONDS = 20.0


class RemoteUnreachableError(Exception):
    """The remote gave no answer; nothing is known about its branches."""


# Only GitHub serves a single file by URL without a clone, which is
# what lets the wizard tell a Python project from a protocol or Julia
# one before anything is built.
_REGEX_GITHUB_REPOSITORY = re.compile(
    r"^(?:https://github\.com/|git@github\.com:)([^/]+)/([^/]+?)(?:\.git)?/?$",
)
_REGEX_FULL_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_T_PYTHON_PROJECT_FILES = ("pyproject.toml", "setup.py")
F_GITHUB_TIMEOUT_SECONDS = 5.0


def fsRepositoryNameFromUrl(sUrl):
    """Return the directory name a repository URL clones into."""
    sName = (sUrl or "").rstrip("/").rsplit("/", 1)[-1]
    if sName.endswith(".git"):
        sName = sName[:-4]
    return sName


S_FILE_PRESENT = "present"
S_FILE_ABSENT = "absent"
S_FILE_UNKNOWN = "unknown"


def fsGithubProjectFileVerdict(sRawUrl):
    """Return present/absent/unknown for a raw GitHub URL.

    Three answers, not a boolean: only a 404 proves the file is not
    there, and every other failure proves nothing. A predicate would
    have to answer None for that third case, which a caller reading it
    as a boolean would take for "absent" and act on.
    """
    import urllib.error
    import urllib.request
    try:
        with urllib.request.urlopen(
            urllib.request.Request(sRawUrl, method="HEAD"),
            timeout=F_GITHUB_TIMEOUT_SECONDS,
        ):
            return S_FILE_PRESENT
    except urllib.error.HTTPError as errorHttp:
        return S_FILE_ABSENT if errorHttp.code == 404 else S_FILE_UNKNOWN
    except (urllib.error.URLError, OSError):
        return S_FILE_UNKNOWN


def fsInstallMethodForRepository(sUrl, sBranch, fsFileVerdict=None):
    """Return ``reference`` for a GitHub repository with no Python project file.

    ``pip install -e`` on a repository with no ``setup.py`` or
    ``pyproject.toml`` fails at EVERY container start; two such
    repositories were written as ``pip_editable`` and warned on every
    start (2026-09-21). Any host other than GitHub, and any answer
    other than a clear "not there" for both files, keeps
    ``pip_editable``: the container's own start reports the truth
    either way, and guessing ``reference`` for a real package would
    silently stop installing it.
    """
    if fsFileVerdict is None:
        fsFileVerdict = fsGithubProjectFileVerdict
    matchRepository = _REGEX_GITHUB_REPOSITORY.match((sUrl or "").strip())
    if matchRepository is None:
        return "pip_editable"
    sOwner, sRepository = matchRepository.groups()
    for sFile in _T_PYTHON_PROJECT_FILES:
        sVerdict = fsFileVerdict(
            f"https://raw.githubusercontent.com/{sOwner}/{sRepository}/"
            f"{sBranch}/{sFile}"
        )
        if sVerdict != S_FILE_ABSENT:
            return "pip_editable"
    return "reference"


def flistRepositoryEntriesFromUrls(listUrls):
    """Return vaibify.yml repository entries for a list of git URLs.

    THE ONE PLACE either wizard turns a URL into an entry. There were
    two, and the fix for a wizard-written ``branch: main`` meeting a
    ``master`` remote landed in the standalone wizard while the hub's
    create wizard -- the one a researcher actually used -- kept writing
    the blind default (2026-09-21). That is the divergence this
    function exists to end; neither caller may keep a private copy.

    The branch is the remote's own default, with ``main`` only when the
    remote cannot be asked, and the install method is asked of the
    repository rather than assumed.
    """
    listEntries = []
    for sUrl in listUrls or []:
        sBranch = fsDefaultBranchOfRemote(sUrl) or "main"
        listEntries.append({
            "name": fsRepositoryNameFromUrl(sUrl),
            "url": sUrl,
            "branch": sBranch,
            "installMethod": fsInstallMethodForRepository(sUrl, sBranch),
        })
    return listEntries


def _fdictParseLsRemote(sStdout, sBranch):
    """Return the default branch and whether a branch or tag was listed."""
    sDefaultBranch = ""
    bBranchExists = False
    for sLine in sStdout.splitlines():
        if sLine.startswith("ref: refs/heads/") and sLine.endswith("\tHEAD"):
            sDefaultBranch = sLine[len("ref: refs/heads/"):-len("\tHEAD")]
        elif sLine.endswith(
            (f"\trefs/heads/{sBranch}", f"\trefs/tags/{sBranch}"),
        ):
            bBranchExists = True
    return {"bBranchExists": bBranchExists, "sDefaultBranch": sDefaultBranch}


_REGEX_REMOTE_HELPER_URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*::")


def _fnRequireOrdinaryRemoteUrl(sUrl):
    """Refuse a remote git would read as an option or a command.

    A URL that starts with ``-`` is parsed as an option (``--upload-pack``
    runs a program), and ``<transport>::<address>`` hands the address to
    a remote helper (``ext::`` runs a command). Neither is an address, so
    a repository entry that looks like one is not asked.
    """
    if not sUrl or sUrl.startswith("-") or sUrl != sUrl.strip():
        raise RemoteUnreachableError(
            "the repository URL is empty or begins like a command-line "
            "option, so it was not asked",
        )
    if _REGEX_REMOTE_HELPER_URL.match(sUrl):
        raise RemoteUnreachableError(
            "the repository URL names a remote helper rather than an "
            "address, so it was not asked",
        )


def _fprocessRunRemoteGit(sUrl, listArguments, fnRun, tInvocation):
    """Run one hardened git command about ``sUrl``, or raise unreachable."""
    sWorkingDirectory, dictEnvironment = tInvocation
    try:
        return fnRun(
            ["git", *LIST_GIT_HARDENING_CONFIG, *listArguments],
            capture_output=True, text=True,
            timeout=F_REMOTE_TIMEOUT_SECONDS, env=dictEnvironment,
            cwd=sWorkingDirectory,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as errorRun:
        raise RemoteUnreachableError(f"{sUrl}: {errorRun}") from errorRun


def _fnRequireSuccess(sUrl, processGit):
    """Raise unreachable, with git's own words, when the command failed."""
    if processGit.returncode != 0:
        raise RemoteUnreachableError(
            f"{sUrl}: {(processGit.stderr or '').strip()[:200]}",
        )


def _fbRemoteHasCommit(sUrl, sCommit, fnRun, tInvocation):
    """Return whether the remote serves ``sCommit``, or raise.

    ``ls-remote`` lists only the tips of branches and tags, so a commit
    behind one is asked for by hash, without its files. Only "not our
    ref" says the commit is absent; a server that refuses such requests
    has not answered.
    """
    _fnRequireSuccess(sUrl, _fprocessRunRemoteGit(
        sUrl, ["init", "--quiet", "--bare", "."], fnRun, tInvocation))
    processFetch = _fprocessRunRemoteGit(
        sUrl, ["-c", "gc.auto=0", "fetch", "--quiet", "--depth=1",
               "--filter=tree:0", "--no-tags", "--", sUrl, sCommit],
        fnRun, tInvocation)
    if "not our ref" in (processFetch.stderr or ""):
        return False
    _fnRequireSuccess(sUrl, processFetch)
    return True


def fdictProbeRepositoryBranch(sUrl, sBranch, fnRun=subprocess.run):
    """Return ``{bBranchExists, sDefaultBranch}`` from the remote, or raise.

    ``bBranchExists`` answers for whatever ``branch:`` may name: a
    branch, a tag, or a commit written in full.

    ``GIT_TERMINAL_PROMPT=0`` so a private remote fails rather than
    waits for a password nobody is there to type. The question is asked
    from an empty directory with the hardening list and an environment
    that selects no repository: the URL comes from a project file, and
    the directory vaibify was started in may be a repository whose own
    config names an ssh command, a proxy or a rewrite.
    """
    _fnRequireOrdinaryRemoteUrl(sUrl)
    with fcontextOpenHermeticGitInvocation(
        dict(os.environ, GIT_TERMINAL_PROMPT="0"),
    ) as tInvocation:
        processLsRemote = _fprocessRunRemoteGit(
            sUrl, ["ls-remote", "--symref", "--", sUrl, "HEAD",
                   f"refs/heads/{sBranch}", f"refs/tags/{sBranch}"],
            fnRun, tInvocation)
        _fnRequireSuccess(sUrl, processLsRemote)
        dictAnswer = _fdictParseLsRemote(processLsRemote.stdout, sBranch)
        if not dictAnswer["bBranchExists"] and _REGEX_FULL_COMMIT.match(sBranch):
            dictAnswer["bBranchExists"] = _fbRemoteHasCommit(
                sUrl, sBranch, fnRun, tInvocation)
    return dictAnswer


def fsDefaultBranchOfRemote(sUrl, fnProbe=None):
    """Return the remote's default branch, or '' when it cannot be asked."""
    if fnProbe is None:
        fnProbe = fdictProbeRepositoryBranch
    try:
        return fnProbe(sUrl, "HEAD")["sDefaultBranch"]
    except RemoteUnreachableError:
        return ""


def flistMissingBranches(listRepositories, fnProbe):
    """Return ``(name, branch, default)`` for each branch a remote lacks."""
    listMissing = []
    for dictRepository in listRepositories or []:
        sUrl = dictRepository.get("url") or ""
        sBranch = dictRepository.get("branch") or ""
        if not sUrl or not sBranch:
            continue
        dictAnswer = fnProbe(sUrl, sBranch)
        if not dictAnswer["bBranchExists"]:
            listMissing.append((
                dictRepository.get("name") or sUrl, sBranch,
                dictAnswer["sDefaultBranch"],
            ))
    return listMissing


def _fsDescribeMissingBranch(sName, sBranch, sDefaultBranch):
    sSentence = (
        f"'{sName}' names '{sBranch}', which is no branch, tag or full "
        "commit hash its remote has"
    )
    if sDefaultBranch:
        sSentence += f" (the remote's default branch is '{sDefaultBranch}')"
    return sSentence


def fpreflightRepositoryBranches(config, fnProbe=None):
    """Return a fail or not-checked result for the config's branches, else None.

    The probe is looked up at call time, never bound as a default, so a
    test that replaces it on the module reaches every caller and none
    touches a remote.
    """
    if fnProbe is None:
        fnProbe = fdictProbeRepositoryBranch
    listRepositories = getattr(config, "listRepositories", None) or []
    if not listRepositories:
        return None
    try:
        listMissing = flistMissingBranches(listRepositories, fnProbe)
    except RemoteUnreachableError as errorRemote:
        return PreflightResult(
            sName=S_PREFLIGHT_NAME, sLevel=S_LEVEL_NOT_CHECKED,
            sScope=S_SCOPE_PROJECT,
            sMessage=(
                "the repository branches were not checked before the "
                f"build: {errorRemote}"
            ),
        )
    if not listMissing:
        return None
    sMissing = "; ".join(
        _fsDescribeMissingBranch(*tMissing) for tMissing in listMissing
    )
    return PreflightResult(
        sName=S_PREFLIGHT_NAME, sLevel=S_LEVEL_FAIL, sScope=S_SCOPE_PROJECT,
        sMessage=(
            f"{sMissing}. The container would start without it, after the "
            "whole build."
        ),
        sRemediation=(
            "Set branch: under repositories in vaibify.yml to a branch, a "
            "tag, or a commit (all 40 characters) the remote has, then "
            "build again."
        ),
    )
