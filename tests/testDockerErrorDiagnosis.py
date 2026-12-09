"""Tests for fdictDiagnoseDockerError pattern matching.

Each common Docker init failure should map to a specific hint and
copy-pasteable command. Unrecognized errors must still produce a
non-empty hint and the verbatim error must travel along separately
(verified in tests/testDockerStatusEndpoint.py).
"""

from unittest.mock import patch

import pytest

from vaibify.docker.dockerContext import (
    S_RUNTIME_COLIMA, S_RUNTIME_DOCKER_DESKTOP, S_RUNTIME_LINUX_ROOTFUL,
    S_RUNTIME_LINUX_ROOTLESS, S_RUNTIME_UNKNOWN,
)
from vaibify.docker.dockerErrorDiagnosis import (
    fdictDiagnoseContainerOperationError, fdictDiagnoseDockerError,
    fdictExplainBuildFailure, flistDecisiveBuildLines, fsExplainBuildFailure,
    fsExplainContainerOperationFailure,
)


def _fdictRuntime(sRuntime, sColimaProfile=""):
    """Return a classifier answer naming one runtime.

    The runtime is what the three runtime-dependent branches are
    decided from, so a test that does not name one is not testing the
    thing that decides. Passing it also keeps these tests honest on
    every machine: without it they would silently assert against
    whatever runtime the developer happens to be running.
    """
    return {
        "sRuntime": sRuntime, "sContextName": "", "sEndpoint": "",
        "sColimaProfile": sColimaProfile, "bDaemonAnswered": True,
    }


def test_colima_stale_disk_lock_recognized():
    """The Colima 'in use by instance' error suggests force-restart."""
    sError = (
        "failed to run attach disk \"colima\", in use by instance "
        "\"colima\""
    )
    dictDiagnosis = fdictDiagnoseDockerError(
        sError, dictRuntime=_fdictRuntime(S_RUNTIME_COLIMA, "default"),
    )
    assert "colima stop --force" in dictDiagnosis["sCommand"]
    assert "colima start" in dictDiagnosis["sCommand"]
    assert dictDiagnosis["sHint"]


def test_daemon_unreachable_recognized():
    """A 'Cannot connect to the Docker daemon' error suggests start."""
    sError = (
        "Cannot connect to the Docker daemon at "
        "unix:///Users/rory/.colima/default/docker.sock. "
        "Is the docker daemon running?"
    )
    dictDiagnosis = fdictDiagnoseDockerError(
        sError, dictRuntime=_fdictRuntime(S_RUNTIME_COLIMA, "default"),
    )
    assert "colima start" in dictDiagnosis["sCommand"]
    assert "colima" in dictDiagnosis["sHint"].lower()


def test_daemon_unreachable_with_colima_context_names_colima():
    """When sContext='colima', the hint mentions Colima explicitly."""
    sError = "Cannot connect to the Docker daemon at unix:///foo/docker.sock."
    dictDiagnosis = fdictDiagnoseDockerError(
        sError, sContext="colima",
        dictRuntime=_fdictRuntime(S_RUNTIME_COLIMA, "default"),
    )
    assert dictDiagnosis["sCommand"] == "colima start"
    assert "colima" in dictDiagnosis["sHint"].lower()


def test_docker_binary_missing_recognized():
    """A FileNotFoundError on 'docker' suggests installing it."""
    sError = "FileNotFoundError: [Errno 2] No such file or directory: 'docker'"
    dictDiagnosis = fdictDiagnoseDockerError(sError)
    assert "install" in dictDiagnosis["sHint"].lower()
    assert dictDiagnosis["sCommand"]


def test_socket_permission_denied_recognized():
    """A permission-denied error on the socket suggests restart."""
    sError = (
        "Permission denied while trying to connect to the Docker "
        "daemon socket at unix:///var/run/docker.sock"
    )
    dictDiagnosis = fdictDiagnoseDockerError(sError)
    assert "permission" in dictDiagnosis["sHint"].lower()
    assert dictDiagnosis["sCommand"]


def test_unknown_error_still_yields_actionable_hint():
    """An unrecognized error must still produce a non-empty hint."""
    sError = "kernel panic: keyboard not found"
    dictDiagnosis = fdictDiagnoseDockerError(sError)
    assert dictDiagnosis["sHint"]
    assert dictDiagnosis["sCommand"]


def test_empty_error_does_not_crash():
    """Empty input must not raise and must still produce a hint."""
    dictDiagnosis = fdictDiagnoseDockerError("")
    assert dictDiagnosis["sHint"]
    assert "sCommand" in dictDiagnosis


def test_none_input_does_not_crash():
    """``None`` is treated as no diagnostic text, not a crash."""
    dictDiagnosis = fdictDiagnoseDockerError(None)
    assert dictDiagnosis["sHint"]
    assert "sCommand" in dictDiagnosis


# -----------------------------------------------------------------------
# Linux platform branches
# -----------------------------------------------------------------------


def test_linux_daemon_unreachable_recommends_systemctl():
    """On Linux without Colima, recommend `sudo systemctl start docker`."""
    sError = (
        "Cannot connect to the Docker daemon at "
        "unix:///var/run/docker.sock. Is the docker daemon running?"
    )
    dictDiagnosis = fdictDiagnoseDockerError(
        sError, sContext="default", sPlatform="linux",
        dictRuntime=_fdictRuntime(S_RUNTIME_LINUX_ROOTFUL),
    )
    assert dictDiagnosis["sCommand"] == "sudo systemctl start docker"
    assert "system Docker daemon" in dictDiagnosis["sHint"]


def test_linux_permission_denied_recommends_usermod():
    """Linux permission-denied points the user at the docker group."""
    sError = (
        "permission denied while trying to connect to the Docker "
        "daemon socket"
    )
    dictDiagnosis = fdictDiagnoseDockerError(
        sError, sContext="default", sPlatform="linux",
        dictRuntime=_fdictRuntime(S_RUNTIME_LINUX_ROOTFUL),
    )
    assert "usermod" in dictDiagnosis["sCommand"]
    assert "docker" in dictDiagnosis["sHint"].lower()


def test_linux_binary_missing_recommends_apt():
    """Linux binary-missing recommends a distro package install."""
    sError = "FileNotFoundError: [Errno 2] No such file or directory: 'docker'"
    dictDiagnosis = fdictDiagnoseDockerError(
        sError, sContext="", sPlatform="linux",
    )
    assert "apt-get" in dictDiagnosis["sCommand"]


def test_linux_with_colima_context_uses_colima_branch():
    """Colima-on-Linux is uncommon but should still get Colima hints."""
    sError = "Cannot connect to the Docker daemon at unix:///foo/docker.sock."
    dictDiagnosis = fdictDiagnoseDockerError(
        sError, sContext="colima", sPlatform="linux",
        dictRuntime=_fdictRuntime(S_RUNTIME_COLIMA, "default"),
    )
    assert dictDiagnosis["sCommand"] == "colima start"


def test_macos_diagnosis_unchanged_when_context_passed():
    """Passing sContext/sPlatform on macOS preserves the legacy hint."""
    sError = (
        "Cannot connect to the Docker daemon at "
        "unix:///Users/x/.colima/default/docker.sock."
    )
    dictDiagnosis = fdictDiagnoseDockerError(
        sError, sContext="colima", sPlatform="darwin",
        dictRuntime=_fdictRuntime(S_RUNTIME_COLIMA, "default"),
    )
    assert dictDiagnosis["sCommand"] == "colima start"


# -----------------------------------------------------------------------
# An absent socket is not an absent binary
# -----------------------------------------------------------------------


S_DOCKER_PY_SOCKET_ABSENT = (
    "Error while fetching server API version: ('Connection aborted.', "
    "FileNotFoundError(2, 'No such file or directory'))"
)


def test_docker_py_socket_absent_does_not_blame_the_binary():
    """The docker-py socket error must not read as a missing CLI.

    This is the verbatim string ``docker.from_env()`` raises when no
    socket exists at the endpoint it resolved. It names neither the
    socket path nor the word "docker", so the binary-missing patterns
    matched it and told an Ubuntu researcher with a working ``docker``
    command to ``apt-get install docker.io``.

    Kills: deleting the socket-absent branch, or moving it below
    the binary-missing one. It does NOT kill a restored bare
    ``filenotfounderror`` clause -- the branch above answers first,
    so that guard needs its own input; see the next test.
    """
    dictDiagnosis = fdictDiagnoseDockerError(
        S_DOCKER_PY_SOCKET_ABSENT, sContext="default", sPlatform="linux",
        dictRuntime=_fdictRuntime(S_RUNTIME_UNKNOWN),
    )
    assert "not found on path" not in dictDiagnosis["sHint"].lower()
    assert "apt-get" not in dictDiagnosis["sCommand"]
    assert "socket" in dictDiagnosis["sHint"].lower()


def test_docker_py_socket_absent_names_both_causes_when_runtime_unknown():
    """With no runtime identified, the hint must not pick a cause.

    No socket at the resolved endpoint means the daemon is stopped OR
    it listens where vaibify did not look. Naming only one repeats the
    wrong-remedy failure this branch exists to end, so the hint states
    both and the command is the one that tells them apart.
    """
    dictDiagnosis = fdictDiagnoseDockerError(
        S_DOCKER_PY_SOCKET_ABSENT, sContext="default", sPlatform="linux",
        dictRuntime=_fdictRuntime(S_RUNTIME_UNKNOWN),
    )
    sHint = dictDiagnosis["sHint"].lower()
    assert "stopped" in sHint
    assert "context" in sHint
    assert dictDiagnosis["sCommand"] == "docker context ls"


def test_docker_py_socket_absent_on_a_known_runtime_names_that_runtime():
    """A classified runtime turns the absent socket into one cause.

    The dashboard reported "No Docker socket exists ... compare the
    endpoint" while `vaibify doctor`, from the same stopped Colima,
    said "The Colima virtual machine is not running" and named
    `colima start`. The socket-absent branch must give the runtime's
    own remedy whenever the classifier has one, so the two surfaces
    cannot disagree about one failure.
    """
    dictDiagnosis = fdictDiagnoseDockerError(
        S_DOCKER_PY_SOCKET_ABSENT, sContext="colima", sPlatform="darwin",
        dictRuntime=_fdictRuntime(S_RUNTIME_COLIMA, "gpu"),
    )
    assert "Colima virtual machine is not running" in dictDiagnosis["sHint"]
    assert dictDiagnosis["sCommand"] == "colima start --profile gpu"
    # The Desktop remedy reads the HOST platform, so pin it: on Linux
    # CI the same runtime answers `systemctl --user start docker-desktop`.
    with patch("vaibify.docker.runtimeRemedies.sys.platform", "darwin"):
        dictDesktop = fdictDiagnoseDockerError(
            S_DOCKER_PY_SOCKET_ABSENT, sContext="desktop-linux",
            sPlatform="darwin",
            dictRuntime=_fdictRuntime(S_RUNTIME_DOCKER_DESKTOP),
        )
    assert "Docker Desktop is not running" in dictDesktop["sHint"]
    assert dictDesktop["sCommand"] == "open -a Docker"


def test_a_genuinely_missing_binary_still_says_so():
    """The other direction: a subprocess FileNotFoundError names 'docker'.

    That string DOES support the claim, and must keep producing the
    install hint -- a socket-absent branch that swallowed it would
    leave a researcher with no Docker at all reading about contexts.
    """
    sError = "FileNotFoundError: [Errno 2] No such file or directory: 'docker'"
    dictDiagnosis = fdictDiagnoseDockerError(
        sError, sContext="", sPlatform="linux",
    )
    assert "not found on PATH" in dictDiagnosis["sHint"]
    assert "apt-get" in dictDiagnosis["sCommand"]


def test_docker_py_permission_denied_still_reaches_the_group_hint():
    """The neighbouring docker-py failure must keep its own diagnosis.

    ``PermissionError`` on the socket is the one that really is fixed
    by the docker group, and the new connection-failure predicate sits
    above it -- so this pins that it was not captured too.
    """
    sError = (
        "Error while fetching server API version: ('Connection aborted.', "
        "PermissionError(13, 'Permission denied'))"
    )
    dictDiagnosis = fdictDiagnoseDockerError(
        sError, sContext="default", sPlatform="linux",
        dictRuntime=_fdictRuntime(S_RUNTIME_LINUX_ROOTFUL),
    )
    assert "usermod" in dictDiagnosis["sCommand"]


def test_an_unrelated_missing_file_is_not_read_as_a_missing_binary():
    """A ``FileNotFoundError`` naming something else says nothing about the CLI.

    The socket-absent branch cannot cover this: the text is not a
    connection failure at all, so it falls straight through to the
    binary-missing patterns. Without the "docker" guard there, ANY
    missing file raised during connection setup -- a certificate, a
    config -- is reported as an uninstalled Docker.

    Kills: dropping the ``if "docker" not in sLower`` guard from
    ``_fbErrorIsBinaryMissing``.
    """
    sError = (
        "FileNotFoundError: [Errno 2] No such file or directory: "
        "'/etc/ssl/certs/ca.pem'"
    )
    dictDiagnosis = fdictDiagnoseDockerError(
        sError, sContext="default", sPlatform="linux",
    )
    assert "not found on PATH" not in dictDiagnosis["sHint"]
    assert "apt-get" not in dictDiagnosis["sCommand"]


# -----------------------------------------------------------------------
# The three answers this catalog used to get wrong, each pinned.
#
# It decided them from the CONTEXT NAME, so a Docker Desktop user on
# macOS was told to run `colima start`, somebody running `colima
# --profile gpu` was given the DEFAULT profile's command (which
# operates on a different virtual machine than their context points
# at), and a rootless daemon was answered with `sudo systemctl start
# docker` -- which starts a second, rootful daemon their context does
# not point at, so the advice appears simply not to work.
# -----------------------------------------------------------------------


def test_docker_desktop_is_never_told_to_start_colima():
    """The wrong-product answer: Colima is not installed on that machine."""
    sError = "Cannot connect to the Docker daemon. Is the docker daemon running?"
    dictDiagnosis = fdictDiagnoseDockerError(
        sError, sContext="desktop-linux", sPlatform="darwin",
        dictRuntime=_fdictRuntime(S_RUNTIME_DOCKER_DESKTOP),
    )
    assert "colima" not in dictDiagnosis["sCommand"].lower()
    assert "colima" not in dictDiagnosis["sHint"].lower()
    assert "Docker Desktop" in dictDiagnosis["sHint"]


def test_a_named_colima_profile_gets_its_own_profile():
    """The default profile's command operates on a DIFFERENT machine."""
    sError = "Cannot connect to the Docker daemon at unix:///foo/docker.sock."
    dictDiagnosis = fdictDiagnoseDockerError(
        sError, sContext="colima-gpu", sPlatform="darwin",
        dictRuntime=_fdictRuntime(S_RUNTIME_COLIMA, "gpu"),
    )
    assert dictDiagnosis["sCommand"] == "colima start --profile gpu"


def test_a_rootless_daemon_is_never_told_to_sudo():
    """`sudo systemctl start docker` starts the wrong daemon entirely."""
    sError = (
        "Cannot connect to the Docker daemon at "
        "unix:///run/user/1000/docker.sock. Is the docker daemon running?"
    )
    dictDiagnosis = fdictDiagnoseDockerError(
        sError, sContext="rootless", sPlatform="linux",
        dictRuntime=_fdictRuntime(S_RUNTIME_LINUX_ROOTLESS),
    )
    assert dictDiagnosis["sCommand"] == "systemctl --user start docker"
    assert "sudo" not in dictDiagnosis["sCommand"]


def test_a_rootless_permission_denial_is_not_a_group_problem():
    """The docker group governs a rootful socket and nothing else."""
    sError = (
        "permission denied while trying to connect to the Docker "
        "daemon socket"
    )
    dictDiagnosis = fdictDiagnoseDockerError(
        sError, sContext="rootless", sPlatform="linux",
        dictRuntime=_fdictRuntime(S_RUNTIME_LINUX_ROOTLESS),
    )
    assert "usermod" not in dictDiagnosis["sCommand"]


def test_an_unidentified_runtime_names_a_diagnostic_not_a_guess():
    """A command that does not apply is worse than saying "I cannot tell"."""
    sError = "Cannot connect to the Docker daemon. Is the docker daemon running?"
    dictDiagnosis = fdictDiagnoseDockerError(
        sError, dictRuntime=_fdictRuntime(S_RUNTIME_UNKNOWN),
    )
    assert dictDiagnosis["sCommand"] == "docker context ls"
    assert "could not identify" in dictDiagnosis["sHint"]


def test_a_stale_colima_lock_names_the_active_profile():
    """Force-stopping the default VM does nothing for a named profile."""
    dictDiagnosis = fdictDiagnoseDockerError(
        "the instance is in use by instance colima-gpu",
        dictRuntime=_fdictRuntime(S_RUNTIME_COLIMA, "gpu"),
    )
    assert "--profile gpu" in dictDiagnosis["sCommand"]


# -----------------------------------------------------------------------
# Container operations: the daemon's stderr, in the researcher's terms
# -----------------------------------------------------------------------


S_DAEMON_IMAGE_MISSING = (
    "docker create failed: Unable to find image 'fillet:latest' locally "
    "Error response from daemon: pull access denied for fillet, "
    "repository does not exist or may require 'docker login'"
)


def test_a_missing_image_is_explained_as_not_built():
    """Docker Hub's wording becomes a sentence about the project.

    A researcher who had just created a project read "repository does
    not exist" as vaibify denying that the project existed; the image
    had simply never been built.
    """
    dictDiagnosis = fdictDiagnoseContainerOperationError(
        S_DAEMON_IMAGE_MISSING, "fillet",
    )
    assert "has not been built yet" in dictDiagnosis["sHint"]
    assert "fillet" in dictDiagnosis["sHint"]
    assert "Rebuild" in dictDiagnosis["sHint"]
    assert dictDiagnosis["sCommand"] == "vaibify build -p fillet"


def test_a_taken_port_names_the_port_and_where_to_change_it():
    dictDiagnosis = fdictDiagnoseContainerOperationError(
        "docker start failed: Error response from daemon: driver failed "
        "programming external connectivity on endpoint x: Bind for "
        "0.0.0.0:8888 failed: port is already allocated", "proj",
    )
    assert "port 8888" in dictDiagnosis["sHint"]
    assert "settings" in dictDiagnosis["sHint"]
    assert "8888" in dictDiagnosis["sCommand"]


def test_a_stale_container_name_names_the_removal():
    dictDiagnosis = fdictDiagnoseContainerOperationError(
        'docker create failed: Error response from daemon: Conflict. The '
        'container name "/proj" is already in use by container "abc"',
        "proj",
    )
    assert "already exists" in dictDiagnosis["sHint"]
    assert dictDiagnosis["sCommand"] == "docker rm -f proj"


def test_a_full_disk_uses_the_runtime_remedy_not_a_blanket_prune():
    dictDiagnosis = fdictDiagnoseContainerOperationError(
        "docker create failed: write /var/lib/docker: no space left on "
        "device", "proj", dictRuntime=_fdictRuntime(S_RUNTIME_COLIMA),
    )
    assert dictDiagnosis["sCommand"] == "docker builder prune"
    assert "system prune -a" in dictDiagnosis["sHint"]


S_PULL_THAT_RAN_OUT_OF_DISK = (
    "docker create failed: Unable to find image 'example:latest' locally "
    "latest: Pulling from example docker: failed to register layer: "
    "write /usr/lib/x86_64-linux-gnu/libLLVM.so.18: no space left on device"
)


@pytest.mark.falsification
def test_a_pull_that_ran_out_of_disk_is_named_a_full_disk_not_an_unbuilt_image():
    """A full disk is judged before any other cause, here as in a build.

    ``docker run`` of an image the daemon lacks pulls it first, so a
    pull that could not write carries "Unable to find image" ahead of
    the reason. Read in the catalog's old order, a researcher whose
    daemon disk was full was told to build an image they had.

    Kills: dropping the disk check that stands ahead of the
    image-not-built patterns, under which this text is explained as an
    image nobody built.
    """
    dictDiagnosis = fdictDiagnoseContainerOperationError(
        S_PULL_THAT_RAN_OUT_OF_DISK, "proj",
        dictRuntime=_fdictRuntime(S_RUNTIME_COLIMA),
    )
    assert "not been built" not in dictDiagnosis["sHint"]
    assert "disk is full" in dictDiagnosis["sHint"]
    assert dictDiagnosis["sCommand"] == "docker builder prune"


@pytest.mark.parametrize("sDaemonText", [
    "npm ERR! code ENOSPC npm ERR! syscall write",
    "Error: failed to write session file (os error 28)",
    "OSError: [Errno 28] while writing /home/researcher/.cache/x",
    "write /var/lib/docker/tmp/GetImageBlob1: No Space Left On Device",
])
def test_every_spelling_of_a_full_disk_is_recognized(sDaemonText):
    """Docker's own text, a container program's errno, and Node's code.

    Recognized by the message's pattern, never by a status code: the
    same 500 carries every daemon failure there is.
    """
    dictDiagnosis = fdictDiagnoseContainerOperationError(
        sDaemonText, "proj", dictRuntime=_fdictRuntime(S_RUNTIME_COLIMA),
    )
    assert dictDiagnosis["sCommand"] == "docker builder prune"


@pytest.mark.parametrize("sDaemonText", [
    "OSError: [Errno 280] something unrelated",
    "FileNotFoundError: [Errno 2] No such file or directory: 'x'",
    "listening on 0.0.0.0:28080",
])
def test_a_number_that_merely_contains_28_is_not_a_full_disk(sDaemonText):
    dictDiagnosis = fdictDiagnoseContainerOperationError(
        sDaemonText, "proj", dictRuntime=_fdictRuntime(S_RUNTIME_COLIMA),
    )
    assert dictDiagnosis is None or (
        dictDiagnosis["sCommand"] != "docker builder prune"
    )


def test_a_daemon_that_failed_for_a_full_disk_is_told_to_reclaim_not_restart():
    """The init catalog reads journal and hostagent-log lines too."""
    dictDiagnosis = fdictDiagnoseDockerError(
        "failed to start daemon: write /var/lib/docker/engine-id: no "
        "space left on device",
        dictRuntime=_fdictRuntime(S_RUNTIME_COLIMA, "default"),
    )
    assert dictDiagnosis["sCommand"] == "docker builder prune"
    assert "disk is full" in dictDiagnosis["sHint"]


def test_the_full_disk_remedy_says_what_holds_the_space_and_how_to_grow_it():
    """Reclaim first; enlarging is the runtime's own sentence, or no guess."""
    sError = "write /var/lib/docker/x: no space left on device"
    dictColima = fdictDiagnoseContainerOperationError(
        sError, "proj", dictRuntime=_fdictRuntime(S_RUNTIME_COLIMA, "gpu"),
    )
    assert "docker system df" in dictColima["sHint"]
    assert "colima start --profile gpu --disk" in dictColima["sHint"]
    with patch("vaibify.docker.runtimeRemedies.sys.platform", "darwin"):
        dictDesktop = fdictDiagnoseContainerOperationError(
            sError, "proj",
            dictRuntime=_fdictRuntime(S_RUNTIME_DOCKER_DESKTOP),
        )
    assert "Virtual disk limit" in dictDesktop["sHint"]
    dictUnknown = fdictDiagnoseContainerOperationError(
        sError, "proj", dictRuntime=_fdictRuntime(S_RUNTIME_UNKNOWN),
    )
    assert "enlarge the daemon's disk" in dictUnknown["sHint"]
    assert "colima" not in dictUnknown["sHint"].lower()
    assert dictUnknown["sCommand"] == "docker builder prune"


def test_unrecognised_daemon_text_is_not_guessed_at():
    assert fdictDiagnoseContainerOperationError(
        "docker create failed: something entirely new", "proj",
    ) is None


def test_the_explained_sentence_keeps_the_daemons_words_as_evidence():
    """A translation that hid its evidence could not be checked."""
    sSentence = fsExplainContainerOperationFailure(
        "Start", "fillet", S_DAEMON_IMAGE_MISSING,
    )
    assert sSentence.startswith("Start of 'fillet' failed. The image for")
    assert "Command: vaibify build -p fillet" in sSentence
    assert "(Docker said: docker create failed: Unable to find image" in sSentence
    sUntranslated = fsExplainContainerOperationFailure(
        "Stop", "proj", "docker stop failed: something new",
    )
    assert sUntranslated == "Stop of 'proj' failed: docker stop failed: something new"


# -----------------------------------------------------------------------
# Image builds: the reason, not the command line
# -----------------------------------------------------------------------


S_TOOLCHAIN_BUILD_TAIL = """#14 12.31 E: Version '13.3.0-6ubuntu2~24.04.1' for 'gcc-13-x86-64-linux-gnu' was not found
#14 12.40 =============================================================
#14 12.40 This build stopped on purpose. The compiler is an INPUT to your
#14 12.40 results: code compiled by a different gcc can differ in the last
#14 12.41 Currently available in this archive:
#14 ERROR: process "/bin/bash -o pipefail -c set -eu; apt-get install" did not complete successfully: exit code: 1
------
 > [toolchain 3/9] RUN set -eu; apt-get install:
------
Dockerfile:250
--------------------
 249 |     RUN set -eu; \\
 250 | >>>     apt-get install -y --no-install-recommends \\
 251 | >>>         gcc-13-x86-64-linux-gnu=13.3.0-6ubuntu2~24.04.1 \\
--------------------
ERROR: failed to solve: process "/bin/bash -o pipefail -c set -eu" did not complete successfully: exit code: 1
"""


def test_decisive_lines_skip_the_dockerfile_echo_and_keep_the_cause():
    """The sixty-line step echo is not evidence; the apt line is."""
    listLines = flistDecisiveBuildLines(S_TOOLCHAIN_BUILD_TAIL)
    assert listLines[0].startswith("E: Version '13.3.0")
    assert not any(">>>" in sLine for sLine in listLines)
    assert not any(sLine.startswith("#14") for sLine in listLines)
    assert any("stopped on purpose" in sLine for sLine in listLines)


def test_the_toolchain_pin_failure_is_named_as_vaibifys_not_the_projects():
    """An arm64 daemon meeting x86-64 pin names read as a project fault.

    The researcher saw "Docker command failed (exit 1): docker buildx
    build -f ... --build-arg" -- the command, cut off, and never the
    reason. The reason was the pin, which no project setting can fix.
    """
    sSentence = fsExplainBuildFailure(
        "fillet", "Docker command failed (exit 1): docker buildx build",
        S_TOOLCHAIN_BUILD_TAIL,
    )
    assert sSentence.startswith("Build of 'fillet' failed. vaibify's pinned")
    assert "not your project's packages" in sSentence
    # The catalog once said the names were x86-64 only. The Dockerfile
    # has carried an arm64 list since 2026-09-20, so that sentence would
    # send an Apple Silicon researcher to fight an architecture that is
    # supported.
    assert "x86-64 only" not in sSentence
    # The developer's command is for a vaibify checkout, which a
    # researcher's installed package does not contain; it rides in the
    # details as that, never as the command to run.
    assert ("In a vaibify checkout: python tools/checkToolchainEpoch.py "
            "--verify") in sSentence
    assert "Command: python tools/" not in sSentence
    assert "(Docker said: " in sSentence
    assert "docker buildx build" not in sSentence


def test_an_unrecognised_build_failure_shows_its_decisive_lines_not_the_argv():
    sSentence = fsExplainBuildFailure(
        "proj", "Docker command failed (exit 1): docker buildx build -f x",
        "#9 2.10 Something entirely new went wrong\n#9 ERROR: process did not complete successfully: exit code: 1\n",
    )
    # A line carrying no failure marker is context, not evidence; the
    # marked line is what the sentence shows.
    assert sSentence == (
        "Build of 'proj' failed: ERROR: process did not complete "
        "successfully: exit code: 1"
    )


def test_a_build_with_no_output_falls_back_to_the_raw_error():
    sSentence = fsExplainBuildFailure("proj", "config not found", "")
    assert sSentence == "Build of 'proj' failed: config not found"


S_MISSING_DISTRIBUTION_BUILD_TAIL = """0.600 [notice] A new release of pip is available: 26.1.2 -> 26.2.1
0.600 ERROR: No matching distribution found for matplolib
ERROR: failed to solve: process "/bin/bash -o pipefail -c mkdir -p /etc/vaibify && pip install --no-cache-dir ${PIP_FLAGS} -r /tmp/requirements.txt" did not complete successfully: exit code: 1
"""


@pytest.mark.falsification
def test_a_missing_python_package_is_named_in_the_sentence():
    """pip's own line names the requirement; the sentence must too.

    A researcher read "A name or version under pythonPackages ... does
    not exist" and was left to reread every name, while pip had said
    "matplolib" three lines up (live build, 2026-09-21).

    Kills: dropping the name from the sentence and sending the
    researcher back to the generic rereading.
    """
    sSentence = fsExplainBuildFailure(
        "fillet", "Docker command failed (exit 1): docker buildx build",
        S_MISSING_DISTRIBUTION_BUILD_TAIL,
    )
    assert sSentence.startswith("Build of 'fillet' failed. 'matplolib' under")
    assert "pythonPackages in vaibify.yml" in sSentence
    assert "(Docker said: " in sSentence


def test_a_missing_distribution_line_the_tail_lost_keeps_the_generic_sentence():
    sSentence = fsExplainBuildFailure(
        "fillet", "Docker command failed (exit 1): docker buildx build",
        "ERROR: no matching distribution\n",
    )
    assert "A name or version under pythonPackages" in sSentence


S_FULL_DISK_OVERLAY_BUILD_TAIL = """#7 0.402 mkdir: cannot create directory '/home/researcher/.claude': No space left on device
#7 0.418 
#7 0.418 vaibify build (claude overlay): Claude Code installer failed.
#7 0.418   - The installer's own message is directly above this banner; read it first.
#7 0.418 Pick one workaround:
#7 0.418   1. Disable the Claude overlay (features: { claude: false }).
#7 ERROR: process "/bin/bash -o pipefail -c if ! curl -fsSL https://claude.ai/install.sh -o /tmp/claude-install.sh; then exit 1; fi" did not complete successfully: exit code: 1
------
 > [2/2] RUN if ! curl -fsSL https://claude.ai/install.sh -o /tmp/claude-install.sh; then exit 1; fi:
------
ERROR: failed to solve: process "/bin/bash -o pipefail -c if ! curl" did not complete successfully: exit code: 1
"""


@pytest.mark.falsification
def test_a_full_daemon_disk_is_named_before_any_other_cause():
    """The step that could not write fails however it fails, and its
    own banner may blame something else; the disk is judged first.

    Kills: dropping the disk branch, under which the sentence carries
    only the overlay's banner and the researcher debugs the network.
    """
    sSentence = fsExplainBuildFailure(
        "fillet", "Docker command failed (exit 1): docker buildx build",
        S_FULL_DISK_OVERLAY_BUILD_TAIL,
    )
    sHint = sSentence.split("(Docker said:", 1)[0]
    assert "disk is full" in sHint
    assert "docker builder prune" in sSentence
    assert "network" not in sHint


# The legacy builder's own words, captured from Docker 28.4 with
# DOCKER_BUILDKIT=0 on 2026-10-26.
S_LEGACY_EMPTY_PLATFORM = (
    "Step 1/4 : FROM --platform=$BUILDPLATFORM alpine:3.20 AS probe\n"
    'failed to parse platform : "" is an invalid OS component of "": '
    "OSAndVersion specifier component must match "
    '"^([A-Za-z0-9_-]+)(?:\\(([A-Za-z0-9_.-]*)\\))?$": invalid argument\n'
)
S_LEGACY_MOUNT_REFUSAL = (
    "Step 2/2 : RUN --mount=type=cache,target=/c true\n"
    "the --mount option requires BuildKit. Refer to "
    "https://docs.docker.com/go/buildkit/ to learn how to build images "
    "with BuildKit enabled\n"
)


@pytest.mark.parametrize("sStderrTail", [
    S_LEGACY_EMPTY_PLATFORM, S_LEGACY_MOUNT_REFUSAL])
def testTheLegacyBuildersRefusalOfBuildKitSyntaxNamesBuildx(sStderrTail):
    from vaibify.docker.dockerErrorDiagnosis import fsExplainBuildFailure
    sSentence = fsExplainBuildFailure("projectAlpha", "", sStderrTail)
    assert "needs docker buildx" in sSentence
    assert "vaibify setup-docker" in sSentence


# apt's own words, captured from an arm64 image build on 2026-11-30
# while snapshot.ubuntu.com answered 503 for one index and served the
# rest; the vaibify lines are the Dockerfile's own banner.
S_ARCHIVE_SERVER_FAILURE_TAIL = (
    "#7 418.7 Err:5 https://snapshot.ubuntu.com/ubuntu/20261130T000000Z "
    "noble/main arm64 Packages\n"
    "#7 418.7   503  Service Unavailable [IP: 185.125.189.69 443]\n"
    "#7 419.1 W: https://snapshot.ubuntu.com/ubuntu/20261130T000000Z/dists/"
    "noble/InRelease: No system certificates available. Try installing "
    "ca-certificates.\n"
    "#7 419.1 E: Failed to fetch https://snapshot.ubuntu.com/ubuntu/"
    "20261130T000000Z/dists/noble/main/binary-arm64/Packages  503  "
    "Service Unavailable [IP: 185.125.189.69 443]\n"
    "#7 419.1 E: Some index files failed to download. They have been "
    "ignored, or old ones used instead.\n"
    "#7 419.1 vaibify: could not read Ubuntu's archive as of\n"
    "#7 419.1 20261130T000000Z from snapshot.ubuntu.com. This build reads "
    "one\n"
    "#7 419.1 archive state and does not fall back to the live mirrors;\n"
    "#7 419.1 check that snapshot.ubuntu.com is reachable, then rebuild.\n"
    '#7 ERROR: process "/bin/bash -o pipefail -c set -eu;" did not '
    "complete successfully: exit code: 1\n"
)


def _fsExtractHint(dictExplanation):
    """Return the sentence's own words, without Docker's evidence."""
    return dictExplanation["sMessage"].split("(Docker said:", 1)[0]


@pytest.mark.falsification
def testAnArchiveServerFailureIsTheServicesFaultNotTheNetwork():
    """A server that answered 503 was reached; the daemon's network is fine.

    The generic "failed to fetch" reading told a researcher that the
    daemon's resolver had failed and to restart Colima, while apt's own
    line carried the server's answer and its address. The expected host
    and status are read off that line, not off the classifier.

    Kills: In dockerErrorDiagnosis.fdictDiagnoseBuildFailure, skip the
    archive-answer branch, so the 503 reaches the network reading.
    """
    dictExplanation = fdictExplainBuildFailure(
        "projectAlpha", "", S_ARCHIVE_SERVER_FAILURE_TAIL)
    sHint = _fsExtractHint(dictExplanation)
    assert "snapshot.ubuntu.com" in sHint
    assert "HTTP 503 Service Unavailable" in sHint
    assert "Rebuild later" in sHint
    assert "name resolution" not in sHint
    assert "Colima" not in sHint
    assert "Command:" not in sHint
    assert dictExplanation["bOfferDiagnosis"] is False


def testAServerFailureOutranksTheMissingPackageItCaused():
    """apt goes on with the index it could not read, then misses a name."""
    sTail = S_ARCHIVE_SERVER_FAILURE_TAIL + (
        "#8 0.512 E: Unable to locate package gfortran\n")
    dictExplanation = fdictExplainBuildFailure("projectAlpha", "", sTail)
    assert "HTTP 503" in _fsExtractHint(dictExplanation)
    assert "systemPackages" not in _fsExtractHint(dictExplanation)


def testAMissingArchiveFileIsNotANetworkFailureButKeepsTheDiagnosis():
    sTail = (
        "#7 3.20 E: Failed to fetch https://archive.example.org/ubuntu/"
        "dists/noble/main/binary-arm64/Packages  404  Not Found "
        "[IP: 192.0.2.10 443]\n"
    )
    dictExplanation = fdictExplainBuildFailure("projectAlpha", "", sTail)
    sHint = _fsExtractHint(dictExplanation)
    assert "archive.example.org" in sHint
    assert "HTTP 404 Not Found" in sHint
    assert "not a network failure" in sHint
    assert dictExplanation["bOfferDiagnosis"] is True


@pytest.mark.parametrize("sFetchLine", [
    # No status: the request never got an answer.
    "E: Failed to fetch http://archive.example.org/ubuntu/dists/noble/"
    "InRelease  Temporary failure resolving 'archive.example.org'",
    # A status this catalog does not read: a proxy asking for login
    # is this side's, so the reading stays the network's.
    "E: Failed to fetch https://archive.example.org/ubuntu/dists/noble/"
    "InRelease  407  Proxy Authentication Required [IP: 192.0.2.10 3128]",
])
def testAFetchWithNoServerVerdictKeepsTheNetworkReading(sFetchLine):
    dictExplanation = fdictExplainBuildFailure(
        "projectAlpha", "", "#7 1.00 " + sFetchLine + "\n")
    assert "name resolution or the network failed" in _fsExtractHint(
        dictExplanation)
    assert dictExplanation["bOfferDiagnosis"] is True
