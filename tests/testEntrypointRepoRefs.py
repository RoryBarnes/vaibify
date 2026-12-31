"""Tests for the entrypoint's repository ref handling.

A repo in container.conf may declare a branch, a tag, or — for the
reproducible-binary story — a raw commit hash. ``git clone --branch``
accepts the first two but never a hash, so the entrypoint routes
hash-like refs through clone-then-checkout.
"""

import os
import subprocess

import pytest

_S_ENTRYPOINT = os.path.abspath(
    os.path.join(
        os.path.dirname(__file__), "..", "vaibify",
        "containerImage", "entrypoint.sh",
    )
)


def _fiRunRefPredicate(sRef):
    """Source the real entrypoint and run fbRefLooksLikeCommit."""
    sScript = (
        "set +e\n"
        "WORKSPACE=/tmp\nexport WORKSPACE\n"
        "source " + _S_ENTRYPOINT + "\n"
        "fbRefLooksLikeCommit " + sRef + "\n"
        "echo exit=$?\n"
    )
    resultProc = subprocess.run(
        ["bash", "-c", sScript], capture_output=True, text=True,
    )
    for sLine in resultProc.stdout.splitlines():
        if sLine.startswith("exit="):
            return int(sLine.split("=", 1)[1])
    raise AssertionError(
        "predicate did not report: " + resultProc.stderr[-500:],
    )


def test_commit_hashes_are_recognized():
    """Full and abbreviated hex hashes route to clone-then-checkout."""
    assert _fiRunRefPredicate(
        "dd55da7e1ff063f0ea7048f91c9d2d97d6ba9a5d",
    ) == 0
    assert _fiRunRefPredicate("dd55da7") == 0


def test_branches_and_tags_are_not_hashes():
    """Names git clone --branch handles keep the historical path."""
    assert _fiRunRefPredicate("main") == 1
    assert _fiRunRefPredicate("v2.5.36") == 1
    assert _fiRunRefPredicate("v3.0") == 1
    assert _fiRunRefPredicate("feature-branch") == 1


# ----------------------------------------------------------------------
# The sync itself, run by real git against a real remote
# ----------------------------------------------------------------------


def _fsRunGit(sRepository, *listArguments):
    """Run git in a repository and return its output, or fail the test."""
    return subprocess.run(
        ["git", "-C", str(sRepository), "-c", "user.name=t",
         "-c", "user.email=t@example.org", *listArguments],
        capture_output=True, text=True, check=True,
    ).stdout.strip()


def _fsCommitVersion(sRepository, sVersion):
    """Commit a file holding ``sVersion`` and return the commit hash."""
    with open(os.path.join(str(sRepository), "version.txt"), "w") as fileHandle:
        fileHandle.write(sVersion)
    _fsRunGit(sRepository, "add", "version.txt")
    _fsRunGit(sRepository, "commit", "-q", "-m", sVersion)
    return _fsRunGit(sRepository, "rev-parse", "HEAD")


@pytest.fixture(autouse=True)
def fixtureIsolateGitConfiguration(monkeypatch):
    """Keep the developer's own git configuration out of these repositories."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)


@pytest.fixture
def dictRemote(tmp_path):
    """A remote with an annotated tag, a later commit, and a later tip."""
    sRemote = str(tmp_path / "remote")
    subprocess.run(["git", "init", "-q", sRemote], check=True)
    _fsRunGit(sRemote, "checkout", "-q", "-b", "main")
    sTagged = _fsCommitVersion(sRemote, "one")
    _fsRunGit(sRemote, "tag", "-a", "v1.0", "-m", "v1.0")
    sMiddle = _fsCommitVersion(sRemote, "two")
    sTip = _fsCommitVersion(sRemote, "three")
    os.makedirs(str(tmp_path / "workspace"))
    return {
        "sUrl": sRemote, "sTagged": sTagged, "sMiddle": sMiddle, "sTip": sTip,
        "sWorkspace": str(tmp_path / "workspace"),
        "sClone": str(tmp_path / "workspace" / "tool"),
    }


def _fsSyncOnce(dictRemote, sRef):
    """Run one start's sync under the entrypoint's own shell options.

    Returns the warnings that start recorded, one per line.
    """
    resultProc = subprocess.run(
        ["bash", "-c",
         'source "$1"; set -euo pipefail; '
         'fnCloneOrPull tool "$2" "$3"; '
         'printf "WARNING:%s\\n" "${saStartupWarnings[@]:-}"',
         "bash", _S_ENTRYPOINT, dictRemote["sUrl"], sRef],
        capture_output=True, text=True,
        env=dict(os.environ, WORKSPACE=dictRemote["sWorkspace"]),
    )
    assert resultProc.returncode == 0, resultProc.stderr
    return "\n".join(
        sLine[len("WARNING:"):] for sLine in resultProc.stdout.splitlines()
        if sLine.startswith("WARNING:")
    ).strip()


def _fsHead(dictRemote):
    return _fsRunGit(dictRemote["sClone"], "rev-parse", "HEAD")


@pytest.mark.parametrize("sRefKey, sExpectedKey", [
    ("main", "sTip"), ("v1.0", "sTagged"), ("sMiddle", "sMiddle"),
])
def test_a_first_start_clones_a_branch_a_tag_or_a_commit(
    dictRemote, sRefKey, sExpectedKey,
):
    sRef = dictRemote.get(sRefKey, sRefKey)
    assert _fsSyncOnce(dictRemote, sRef) == ""
    assert _fsHead(dictRemote) == dictRemote[sExpectedKey]


@pytest.mark.falsification
@pytest.mark.parametrize("sRefKey, sExpectedKey", [
    ("v1.0", "sTagged"), ("sMiddle", "sMiddle"),
])
def test_a_pin_reaches_a_clone_the_workspace_already_holds(
    dictRemote, sRefKey, sExpectedKey,
):
    """The workspace volume outlives the image, so a project that adds a
    pin meets clones made when it still followed a branch.

    Kills: updating an existing clone only when its branch is the ref.
    """
    _fsSyncOnce(dictRemote, "main")
    assert _fsHead(dictRemote) == dictRemote["sTip"]
    sRef = dictRemote.get(sRefKey, sRefKey)
    assert _fsSyncOnce(dictRemote, sRef) == ""
    assert _fsHead(dictRemote) == dictRemote[sExpectedKey]
    _fsCommitVersion(dictRemote["sUrl"], "four")
    assert _fsSyncOnce(dictRemote, sRef) == ""
    assert _fsHead(dictRemote) == dictRemote[sExpectedKey]


def test_a_branch_still_follows_its_remote(dictRemote):
    _fsSyncOnce(dictRemote, "main")
    sNewest = _fsCommitVersion(dictRemote["sUrl"], "four")
    assert _fsSyncOnce(dictRemote, "main") == ""
    assert _fsHead(dictRemote) == sNewest


@pytest.mark.falsification
def test_a_pin_never_discards_uncommitted_changes(dictRemote):
    """The edit is to a file the pin does not change, which git itself
    would carry along silently.

    Kills: moving a clone without looking at its working tree.
    """
    with open(os.path.join(dictRemote["sUrl"], "steady.txt"), "w") as fileHandle:
        fileHandle.write("steady")
    _fsRunGit(dictRemote["sUrl"], "add", "steady.txt")
    sPin = _fsCommitVersion(dictRemote["sUrl"], "four")
    _fsCommitVersion(dictRemote["sUrl"], "five")
    _fsSyncOnce(dictRemote, "main")
    sBefore = _fsHead(dictRemote)
    sEdited = os.path.join(dictRemote["sClone"], "steady.txt")
    with open(sEdited, "w") as fileHandle:
        fileHandle.write("edited")
    sWarning = _fsSyncOnce(dictRemote, sPin)
    assert sWarning.startswith("tool: repository-ref: ")
    assert "uncommitted changes" in sWarning
    assert _fsHead(dictRemote) == sBefore
    with open(sEdited) as fileHandle:
        assert fileHandle.read() == "edited"


@pytest.mark.falsification
def test_a_pin_never_strands_a_commit_no_branch_holds(dictRemote):
    """Work committed on a detached HEAD is reachable only from HEAD.

    Kills: moving off a commit that nothing else would still reach.
    """
    _fsSyncOnce(dictRemote, "v1.0")
    sOwnWork = _fsCommitVersion(dictRemote["sClone"], "own work")
    sWarning = _fsSyncOnce(dictRemote, dictRemote["sMiddle"])
    assert "on no branch or tag" in sWarning
    assert _fsHead(dictRemote) == sOwnWork


@pytest.mark.falsification
def test_a_commit_the_remote_lacks_leaves_no_clone_to_install(dictRemote):
    """The hash holds "403", which must not read as a login failure.

    Kills: leaving the default branch in place of the commit asked for,
    where the install step would install it.
    """
    sWarning = _fsSyncOnce(dictRemote, "403" + "0" * 37)
    assert sWarning.startswith("tool: clone-branch: ")
    assert not os.path.exists(dictRemote["sClone"])


@pytest.mark.parametrize("sRef", ["v9.9", "0" * 40])
def test_a_ref_nobody_has_is_reported_for_an_existing_clone(dictRemote, sRef):
    _fsSyncOnce(dictRemote, "main")
    sWarning = _fsSyncOnce(dictRemote, sRef)
    assert sWarning.startswith("tool: repository-ref: ")
    assert sRef in sWarning
    assert _fsHead(dictRemote) == dictRemote["sTip"]


def test_a_commit_a_rewritten_branch_dropped_is_still_cloned(dictRemote):
    """A pin must outlast a force-push of the branch it was taken from."""
    _fsRunGit(dictRemote["sUrl"], "reset", "-q", "--hard", "v1.0")
    assert _fsSyncOnce(dictRemote, dictRemote["sMiddle"]) == ""
    assert _fsHead(dictRemote) == dictRemote["sMiddle"]


def test_leaving_a_pin_for_a_branch_is_reported_not_guessed(dictRemote):
    _fsSyncOnce(dictRemote, "v1.0")
    sWarning = _fsSyncOnce(dictRemote, "main")
    assert "git checkout main" in sWarning
    assert _fsHead(dictRemote) == dictRemote["sTagged"]
