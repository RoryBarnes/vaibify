"""Tests for ``vaibify/reproducibility/reproduceScriptGenerator.py``.

The renderer is a pure function so the tests primarily compare its
output against fixtures. The write helper now routes through a
docker connection because ``sProjectRepo`` is a container path; the
host filesystem must NEVER receive ``reproduce.sh`` even when a path
collision exists.
"""

import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess

import pytest

from vaibify.reproducibility.imageArchive import S_LOADED_FROM_ARCHIVE_MARKER
from vaibify.reproducibility.zenodoClient import (
    S_DOI_RESOLVER_BASE,
    fdictZenodoServiceTable,
)
from vaibify.reproducibility.reproduceScriptGenerator import (
    S_REPRODUCE_SCRIPT_FILENAME,
    _S_HEREDOC_DELIMITER,
    flistRenderStepCommands,
    fsGenerateReproduceScript,
    fsRenderReproduceScript,
)


def _fbHostShellParsesCleanly(sScript, tmp_path):
    """Return True iff ``bash -n`` accepts the whole script.

    ``bash -n`` parses without executing. It is a genuine breakout
    oracle: with the pre-fix ``bash -c '...'`` host wrapper, a single
    quote inside a step command or name closed the host argument and
    left an unbalanced quote, so ``bash -n`` failed. With the quoted
    heredoc the body is opaque host data, so a clean parse proves the
    hostile content never reached the host shell.
    """
    sPath = tmp_path / "reproduce_under_test.sh"
    sPath.write_text(sScript, encoding="utf-8")
    tResult = subprocess.run(
        ["bash", "-n", str(sPath)],
        capture_output=True, text=True,
    )
    return tResult.returncode == 0


_bBashAvailable = shutil.which("bash") is not None
_skipWithoutBash = pytest.mark.skipif(
    not _bBashAvailable, reason="bash required for the parse oracle",
)


class _FakeDockerConnection:
    """Capture container-side write + chmod calls in dict form."""

    def __init__(self):
        self.dictWritten = {}
        self.listCommands = []

    def fnWriteFile(self, sContainerId, sFilePath, baContent):
        self.dictWritten[(sContainerId, sFilePath)] = baContent

    def fbaFetchFile(self, sContainerId, sFilePath):
        """Nothing is on disk yet, as in a project generating its first script."""
        raise FileNotFoundError(sFilePath)

    def ftResultExecuteCommand(self, sContainerId, sCommand):
        self.listCommands.append((sContainerId, sCommand))
        return (0, "")


def _fdictBuildWorkflow(listSteps):
    """Return a synthetic workflow dict with the supplied steps."""
    return {"listSteps": listSteps}


def test_empty_workflow_renders_preamble_and_epilogue():
    sScript = fsRenderReproduceScript(_fdictBuildWorkflow([]))
    assert "#!/usr/bin/env bash" in sScript
    assert "docker pull" in sScript
    # The assessment closes the script and its exit is the script's.
    assert sScript.rstrip().splitlines()[-1] != "sha256sum -c MANIFEST.sha256"
    assert "\nfnVaibifyAssess\nVAIBIFY_REPRODUCE_EOF\n" in sScript


def test_step_commands_appear_in_render():
    dictWorkflow = _fdictBuildWorkflow([
        {"sName": "S1", "sDirectory": "src",
         "saDataCommands": ["python compute.py"]},
        {"sName": "S2", "sDirectory": "plots",
         "saPlotCommands": ["python plot.py"]},
    ])
    sScript = fsRenderReproduceScript(dictWorkflow)
    assert "python compute.py" in sScript
    assert "python plot.py" in sScript
    assert "src" in sScript
    assert "plots" in sScript


def test_step_with_no_commands_is_skipped():
    dictWorkflow = _fdictBuildWorkflow([
        {"sName": "AI Decl", "sStepKind": "ai-declaration"},
    ])
    listLines = flistRenderStepCommands(dictWorkflow)
    assert listLines == []


def test_repeated_render_is_deterministic():
    dictWorkflow = _fdictBuildWorkflow([
        {"sName": "A", "sDirectory": ".",
         "saDataCommands": ["echo 1"]},
    ])
    sFirst = fsRenderReproduceScript(dictWorkflow)
    sSecond = fsRenderReproduceScript(dictWorkflow)
    assert sFirst == sSecond


def test_render_handles_directory_with_single_quote():
    dictWorkflow = _fdictBuildWorkflow([
        {"sName": "X", "sDirectory": "weird'dir",
         "saDataCommands": ["echo hi"]},
    ])
    sScript = fsRenderReproduceScript(dictWorkflow)
    assert "weird'\\''dir" in sScript


def test_generate_writes_into_container_not_host(tmp_path):
    """The script must land in the container; never on the host."""
    dictWorkflow = _fdictBuildWorkflow([])
    fakeConnection = _FakeDockerConnection()
    sContainerRepo = "/workspace/foo"
    sReturned = fsGenerateReproduceScript(
        sContainerRepo, dictWorkflow,
        connectionDocker=fakeConnection,
        sContainerId="cid-xyz",
    )
    sExpectedPath = sContainerRepo + "/" + S_REPRODUCE_SCRIPT_FILENAME
    assert sReturned == sExpectedPath
    assert ("cid-xyz", sExpectedPath) in fakeConnection.dictWritten
    baContent = fakeConnection.dictWritten[("cid-xyz", sExpectedPath)]
    assert b"#!/usr/bin/env bash" in baContent


def test_generate_chmods_inside_container(tmp_path):
    """Executable bits must be set via docker exec, not host chmod."""
    dictWorkflow = _fdictBuildWorkflow([])
    fakeConnection = _FakeDockerConnection()
    fsGenerateReproduceScript(
        "/workspace/foo", dictWorkflow,
        connectionDocker=fakeConnection,
        sContainerId="cid-xyz",
    )
    listChmodCommands = [
        sCommand
        for _, sCommand in fakeConnection.listCommands
        if "chmod" in sCommand
    ]
    assert listChmodCommands
    assert "a+x" in listChmodCommands[0]


def test_generate_never_writes_to_host_at_container_path(tmp_path):
    """Regression: never create a host file at /workspace/<...>."""
    sHostShadow = "/workspace/foo/" + S_REPRODUCE_SCRIPT_FILENAME
    bExistedBefore = os.path.exists(sHostShadow)
    dictWorkflow = _fdictBuildWorkflow([])
    fakeConnection = _FakeDockerConnection()
    fsGenerateReproduceScript(
        "/workspace/foo", dictWorkflow,
        connectionDocker=fakeConnection,
        sContainerId="cid-xyz",
    )
    bExistsAfter = os.path.exists(sHostShadow)
    assert bExistsAfter == bExistedBefore


def test_generate_refuses_when_docker_connection_missing():
    """Caller must provide a docker connection — no host fallback."""
    dictWorkflow = _fdictBuildWorkflow([])
    with pytest.raises(ValueError):
        fsGenerateReproduceScript("/workspace/foo", dictWorkflow)


def test_generate_refuses_when_container_id_empty():
    """Empty sContainerId must be rejected, not silently fall back."""
    dictWorkflow = _fdictBuildWorkflow([])
    fakeConnection = _FakeDockerConnection()
    with pytest.raises(ValueError):
        fsGenerateReproduceScript(
            "/workspace/foo", dictWorkflow,
            connectionDocker=fakeConnection,
            sContainerId="",
        )


# -----------------------------------------------------------------------
# Shell-injection hardening (2026-07-09 security audit): the body was
# emitted inside a host-side ``bash -c '...'`` single-quoted argument,
# so a single quote in a step command — or a workflow-controlled step
# name — closed that argument and executed on the reproducer's HOST.
# The body now travels to the container via a quoted heredoc, which the
# host shell never interprets.
# -----------------------------------------------------------------------


def test_body_is_delivered_via_quoted_heredoc_not_host_bash_c():
    """The reproduction body must reach the container through a quoted
    heredoc fed to ``bash -s`` on stdin, never through a host-side
    ``bash -c '...'`` argument (the injection sink)."""
    sScript = fsRenderReproduceScript(_fdictBuildWorkflow([
        {"sName": "S", "sDirectory": "src",
         "saDataCommands": ["python run.py"]},
    ]))
    assert "<<'" + _S_HEREDOC_DELIMITER + "'" in sScript, (
        "the body must be delivered through a quoted heredoc"
    )
    assert "--entrypoint bash" in sScript, (
        "the container's shell is named as the entrypoint, so the "
        "image's own development entrypoint cannot intercept the body"
    )
    assert "\n    -s <<'" in sScript, (
        "bash must be told to read the program from stdin"
    )
    assert "docker run --rm -i " in sScript, (
        "stdin must be attached (-i) so bash -s reads the heredoc"
    )
    assert "bash -c '" not in sScript, (
        "the host-side bash -c single-quote wrapper is the "
        "confirmed injection sink and must not return"
    )


@_skipWithoutBash
def test_hostile_step_name_cannot_break_out_of_host_shell(tmp_path):
    """A step name carrying a single-quote breakout payload must stay
    confined to its inert ``# Step:`` comment; the host shell must
    still parse the whole script cleanly."""
    sScript = fsRenderReproduceScript(_fdictBuildWorkflow([
        {"sName": "x'; touch /tmp/pwned; echo '",
         "sDirectory": "d", "saDataCommands": ["python run.py"]},
    ]))
    assert _fbHostShellParsesCleanly(sScript, tmp_path), (
        "hostile step name broke out of the host shell — the pre-fix "
        "bash -c wrapper regressed"
    )
    # The payload survives only as a comment, never as live script.
    for sLine in sScript.splitlines():
        if "touch /tmp/pwned" in sLine:
            assert sLine.lstrip().startswith("# Step:"), (
                "the step-name payload escaped its comment line"
            )


@_skipWithoutBash
def test_hostile_command_cannot_break_out_of_host_shell(tmp_path):
    """A step command with an unbalanced single quote is delivered to
    the container verbatim; the host shell must not try to parse it
    (which, pre-fix, produced an unterminated-quote error)."""
    sScript = fsRenderReproduceScript(_fdictBuildWorkflow([
        {"sName": "S", "sDirectory": "d",
         "saDataCommands": ["echo '; rm -rf ~ #"]},
    ]))
    assert _fbHostShellParsesCleanly(sScript, tmp_path), (
        "hostile command broke out of the host shell"
    )


def test_legitimate_single_quoted_command_is_delivered_literally():
    """A common, legitimate command containing single quotes (e.g. "
    ``python -c '...'``) must survive verbatim — the fix must not
    shell-mangle real commands, only stop them reaching the host."""
    sCommand = "python -c 'import sys; print(sys.version)'"
    sScript = fsRenderReproduceScript(_fdictBuildWorkflow([
        {"sName": "S", "sDirectory": ".",
         "saDataCommands": [sCommand]},
    ]))
    assert sCommand in sScript, (
        "a legitimate single-quoted command was corrupted"
    )


def test_step_name_newline_is_flattened_to_one_comment_line():
    """A newline in a step name must be collapsed so it cannot open a
    new line of live script inside the heredoc body."""
    sScript = fsRenderReproduceScript(_fdictBuildWorkflow([
        {"sName": "before\ntouch /tmp/injected", "sDirectory": ".",
         "saDataCommands": ["python run.py"]},
    ]))
    listStepComments = [
        sLine for sLine in sScript.splitlines()
        if sLine.startswith("# Step:")
    ]
    assert listStepComments == ["# Step: before touch /tmp/injected"], (
        "the newline was not flattened into a single comment line"
    )
    assert "\ntouch /tmp/injected" not in sScript, (
        "the post-newline fragment became its own script line"
    )


def test_step_name_control_characters_are_stripped():
    """Escape and tab characters in a name collapse to spaces so the
    comment cannot carry terminal escapes or hidden structure."""
    sScript = fsRenderReproduceScript(_fdictBuildWorkflow([
        {"sName": "a\x1b[31m\tb", "sDirectory": ".",
         "saDataCommands": ["python run.py"]},
    ]))
    assert "# Step: a [31m b" in sScript, (
        "control characters were not neutralized"
    )
    assert "\x1b" not in sScript


def test_delimiter_forgery_in_command_is_rejected():
    """A command occupying a line equal to the heredoc terminator
    would close the heredoc early and inject onto the host; emitting
    such a script must fail loud instead.

    A one-line command is rendered after the guard prefix on its own
    line, so only a multi-line command can put the terminator on a
    line by itself.
    """
    with pytest.raises(ValueError):
        fsRenderReproduceScript(_fdictBuildWorkflow([
            {"sName": "S", "sDirectory": ".",
             "saDataCommands": [
                 "echo first\n" + _S_HEREDOC_DELIMITER + "\necho host"]},
        ]))


def test_a_one_line_command_equal_to_the_terminator_stays_inside():
    """Rendered after the guard prefix, it can never close the heredoc."""
    sScript = fsRenderReproduceScript(_fdictBuildWorkflow([
        {"sName": "S", "sDirectory": ".",
         "saDataCommands": [_S_HEREDOC_DELIMITER]},
    ]))
    iTerminators = sum(
        1 for sLine in sScript.splitlines()
        if sLine == _S_HEREDOC_DELIMITER
    )
    assert iTerminators == 1


def test_ordinary_script_has_exactly_one_terminator_line():
    """Sanity: a benign render carries exactly one terminator line, so
    the forgery guard's invariant holds on the happy path."""
    sScript = fsRenderReproduceScript(_fdictBuildWorkflow([
        {"sName": "S", "sDirectory": "src",
         "saDataCommands": ["python run.py"]},
    ]))
    iTerminators = sum(
        1 for sLine in sScript.splitlines()
        if sLine == _S_HEREDOC_DELIMITER
    )
    assert iTerminators == 1


# --------------------------------------------------------------------
# Token expansion (2026-08-27). The renderer used to copy step command
# strings verbatim, so every emitted script created a literal
# "{sPlotDirectory}" directory and failed on the first cross-step path
# -- while fbVerifyReproduceScript reported the row GREEN, because it
# checked existence and manifest membership and never whether the
# script could run. These assert the substitution, the root it
# substitutes against, and the refusal that replaces a silent bad
# emit.
# --------------------------------------------------------------------


def _fdictWorkflowWithTokens():
    """Return a two-step workflow whose commands carry both token kinds."""
    return {
        "sPlotDirectory": "Plot",
        "sFigureType": "png",
        "listSteps": [
            {
                "sName": "Fit Curves", "sStepId": "fitcurves",
                "sDirectory": "FitCurves",
                "saOutputDataFiles": ["fits.json"],
                "saPlotFiles": [
                    "{sPlotDirectory}/fits.{sFigureType}",
                ],
                "saDataCommands": ["python fit.py --output fits.json"],
                "saPlotCommands": [
                    "python plot.py {sPlotDirectory}/fits.{sFigureType}",
                ],
            },
            {
                "sName": "Contour", "sStepId": "contour",
                "sDirectory": "Contour",
                "saDataCommands": [
                    "python grid.py --fits {step:fitcurves.fits}",
                ],
            },
        ],
    }


def test_global_tokens_are_expanded_not_copied():
    """A {sPlotDirectory}/{sFigureType} pair must not survive rendering."""
    listLines = flistRenderStepCommands(_fdictWorkflowWithTokens())
    sBody = "\n".join(listLines)
    assert "{sPlotDirectory}" not in sBody
    assert "{sFigureType}" not in sBody
    assert "/work/Plot/fits.png" in sBody


def test_cross_step_tokens_resolve_to_the_reproduction_root():
    """A {step:...} reference resolves under the mount, not /workspace.

    The distinction is the whole point: substituting against the
    authoring container's root would emit /workspace/<repo>/... paths,
    which name a directory the reproducer's container does not have.
    Asserting merely "no token survived" would pass for that bug.
    """
    listLines = flistRenderStepCommands(_fdictWorkflowWithTokens())
    sBody = "\n".join(listLines)
    assert "{step:fitcurves.fits}" not in sBody
    assert "/work/FitCurves/fits.json" in sBody
    assert "/workspace" not in sBody


def test_render_refuses_a_token_naming_no_declared_output():
    """An unresolvable cross-step token fails loud instead of emitting."""
    dictWorkflow = _fdictWorkflowWithTokens()
    dictWorkflow["listSteps"][1]["saDataCommands"] = [
        "python grid.py --fits {step:fitcurves.nosuchstem}",
    ]
    with pytest.raises(ValueError) as errorInfo:
        fsRenderReproduceScript(dictWorkflow)
    assert "nosuchstem" in str(errorInfo.value)


def test_shell_brace_idioms_are_not_mistaken_for_tokens():
    """awk '{print $1}' must render untouched.

    A blanket "reject any {...}" guard would reject working scripts,
    and the guard would then have to be switched off -- which is how a
    guard becomes decoration. Only vaibify's own vocabulary counts.
    """
    dictWorkflow = _fdictWorkflowWithTokens()
    dictWorkflow["listSteps"][1]["saDataCommands"] = [
        "awk '{print $1}' input.txt > out.txt",
    ]
    sBody = "\n".join(flistRenderStepCommands(dictWorkflow))
    assert "awk '{print $1}' input.txt" in sBody


def test_reproduction_root_matches_the_mount_in_the_preamble():
    """Pin the substitution root to the docker run -w it must agree with.

    Two independently-typed strings that must be equal: the constant
    commands are substituted against, and the working directory the
    generated `docker run` actually uses. Editing one and not the
    other yields a script whose every path is wrong, with nothing
    else in the suite noticing.
    """
    from vaibify.reproducibility.reproduceScriptGenerator import (
        S_REPRODUCTION_REPO_ROOT,
    )
    sScript = fsRenderReproduceScript(_fdictBuildWorkflow([]))
    assert f'-w {S_REPRODUCTION_REPO_ROOT} ' in sScript
    assert f'-v "$PWD":{S_REPRODUCTION_REPO_ROOT} ' in sScript


# ============================================================================
# The archived-environment fallback, driven as a stranger's machine would
# ============================================================================

_skipWithoutJq = pytest.mark.skipif(
    shutil.which("jq") is None,
    reason="jq required to drive the rendered script",
)

_S_ARCHIVED_IMAGE_DIGEST = "registry.example/project@sha256:" + "a" * 64
_S_LOADED_IMAGE_ID = "sha256:" + "e" * 64

_S_DOCKER_STUB = """\
case "$1" in
    pull) echo "Error response from daemon: manifest unknown" >&2; exit 1 ;;
    load) cat > "$VAIBIFY_TEST_RECORD_DIR/loaded.bin"
          echo "Loaded image ID: $VAIBIFY_TEST_LOADED_ID"; exit 0 ;;
    # A stranger's host holds no copy of the image, so the last
    # resort in the pull chain must find nothing here.
    image) exit 1 ;;
    run)  printf '%s\\n' "$@" > "$VAIBIFY_TEST_RECORD_DIR/run.argv"
          cat > /dev/null; exit 0 ;;
esac
echo "unexpected docker invocation: $*" >&2
exit 97
"""

# A curl that answers the way the script's hand-followed loop asks:
# the write-out is ``<http_code> <redirect_url>``, the DOI resolver
# answers 302 (to a Zenodo record by default, or wherever
# ``VAIBIFY_TEST_REDIRECT_TO`` says), a file link copies the tarball,
# anything else is a 200 -- and EVERY URL asked for is recorded, so a
# test can assert that a refused host was never contacted.
_S_CURL_STUB = """\
sOutput=""
sUrl=""
while [ $# -gt 0 ]; do
    case "$1" in
        -o) sOutput="$2"; shift ;;
        -w) shift ;;
        --max-filesize)
            printf '%s\\n' "$2" >> "$VAIBIFY_TEST_RECORD_DIR/curl.maxfilesize"
            shift ;;
        -*) ;;
        *) sUrl="$1" ;;
    esac
    shift
done
printf '%s\\n' "$sUrl" >> "$VAIBIFY_TEST_RECORD_DIR/curl.urls"
case "$sUrl" in
    https://doi.org/*)
        printf '302 %s' \\
            "${VAIBIFY_TEST_REDIRECT_TO:-https://zenodo.org/records/7000001}" ;;
    */files/*)
        cp "$VAIBIFY_TEST_TARBALL" "$sOutput"; printf '200 ' ;;
    *)
        printf '200 ' ;;
esac
"""


def flistRecordedCurlUrls(pathRecord):
    """Return every URL the curl stub was asked for, in order."""
    pathUrls = pathRecord / "curl.urls"
    if not pathUrls.exists():
        return []
    return pathUrls.read_text(encoding="utf-8").splitlines()


def _fnWriteStub(pathDirectory, sName, sBody):
    """Write one executable bash stub onto the harness PATH."""
    pathStub = pathDirectory / sName
    pathStub.write_text("#!/usr/bin/env bash\n" + sBody, encoding="utf-8")
    pathStub.chmod(0o755)


def _fdictDriveFallback(
    tmp_path, baServedTarball, sRecordedSha256, dictRecordExtra=None,
    dictEnvironmentExtra=None,
):
    """Run the rendered script against a registry that no longer serves.

    ``docker`` and ``curl`` are stubbed on PATH: the pull fails, the
    load answers the way a real daemon does for a tarball saved by
    digest (measured: RepoTags null, "Loaded image ID: sha256:..."),
    and the run records its argv. Everything else -- jq, gzip,
    sha256sum, the shell -- is real, because the point is to drive the
    script the way a stranger's machine would.
    """
    pathRepo = tmp_path / "clone"
    (pathRepo / ".vaibify").mkdir(parents=True)
    dictRecord = {
        "sVersionDoi": "10.5281/zenodo.7000001",
        "sTarballName": "environment-image.tar.gz",
        "sTarballSha256": sRecordedSha256,
        "iTarballBytes": len(baServedTarball),
    }
    dictRecord.update(dictRecordExtra or {})
    (pathRepo / ".vaibify" / "environment.json").write_text(json.dumps({
        "dictContainer": {
            "sImageDigest": _S_ARCHIVED_IMAGE_DIGEST,
            "dictImageArchive": dictRecord,
        },
    }), encoding="utf-8")
    pathStubs = tmp_path / "stubs"
    pathStubs.mkdir()
    pathRecord = tmp_path / "record"
    pathRecord.mkdir()
    pathServed = tmp_path / "served.tar.gz"
    pathServed.write_bytes(baServedTarball)
    _fnWriteStub(pathStubs, "docker", _S_DOCKER_STUB)
    _fnWriteStub(pathStubs, "curl", _S_CURL_STUB)
    if shutil.which("sha256sum") is None:
        _fnWriteStub(pathStubs, "sha256sum", 'exec shasum -a 256 "$@"\n')
    pathScript = tmp_path / "reproduce.sh"
    pathScript.write_text(
        fsRenderReproduceScript({"listSteps": []}), encoding="utf-8",
    )
    dictEnvironment = dict(os.environ)
    dictEnvironment["PATH"] = (
        str(pathStubs) + os.pathsep + dictEnvironment.get("PATH", "")
    )
    dictEnvironment["VAIBIFY_TEST_RECORD_DIR"] = str(pathRecord)
    dictEnvironment["VAIBIFY_TEST_TARBALL"] = str(pathServed)
    dictEnvironment["VAIBIFY_TEST_LOADED_ID"] = _S_LOADED_IMAGE_ID
    dictEnvironment.update(dictEnvironmentExtra or {})
    tResult = subprocess.run(
        ["bash", str(pathScript)], cwd=str(pathRepo), env=dictEnvironment,
        capture_output=True, text=True, timeout=120,
    )
    return {
        "iExit": tResult.returncode,
        "sStderr": tResult.stderr,
        "pathRecord": pathRecord,
        "pathRepo": pathRepo,
        "listCurlUrls": flistRecordedCurlUrls(pathRecord),
    }


@_skipWithoutBash
@_skipWithoutJq
@pytest.mark.falsification
def test_the_fallback_runs_the_image_docker_load_reports(tmp_path):
    """After the fallback, the run line must name the LOADED image.

    A tarball saved by digest carries no tag, so the loaded image
    answers to its ID alone -- never to the registry reference the pull
    just failed on. Running by that reference attempts the pull again
    and dies on the line after the fallback rescued it, which turns the
    whole fallback into a slower way of failing.

    Kills: re-reading the envelope's digest into ``sImageRef`` after
    the load, i.e. running the registry reference again.
    """
    baTarball = gzip.compress(b"not an image, but bytes with a hash")
    dictRun = _fdictDriveFallback(
        tmp_path, baTarball,
        "sha256:" + hashlib.sha256(baTarball).hexdigest(),
    )
    assert dictRun["iExit"] == 0, dictRun["sStderr"]
    listRunArgv = (
        dictRun["pathRecord"] / "run.argv"
    ).read_text(encoding="utf-8").splitlines()
    assert _S_LOADED_IMAGE_ID in listRunArgv, listRunArgv
    assert _S_ARCHIVED_IMAGE_DIGEST not in listRunArgv, listRunArgv
    assert (dictRun["pathRepo"] / S_LOADED_FROM_ARCHIVE_MARKER).is_file()


@_skipWithoutBash
@_skipWithoutJq
def test_a_tampered_archive_never_reaches_docker_load(tmp_path):
    """Bytes that do not hash to the record are refused before any load.

    The fallback trusts the envelope's hash, not the URL: a download
    that differs is neither loaded nor run, no marker is written, and
    the script exits non-zero with the reason on stderr.
    """
    baTarball = gzip.compress(b"bytes the record does not name")
    dictRun = _fdictDriveFallback(tmp_path, baTarball, "sha256:" + "0" * 64)
    assert dictRun["iExit"] != 0
    assert "did not" in dictRun["sStderr"], dictRun["sStderr"]
    assert not (dictRun["pathRecord"] / "loaded.bin").exists()
    assert not (dictRun["pathRecord"] / "run.argv").exists()
    assert not (dictRun["pathRepo"] / S_LOADED_FROM_ARCHIVE_MARKER).exists()


# ============================================================================
# Which Zenodo, and never a host the table does not name (shell lane)
# ============================================================================


@_skipWithoutBash
@_skipWithoutJq
@pytest.mark.falsification
def test_the_shell_refuses_a_redirect_off_zenodo_before_contacting_it(
    tmp_path,
):
    """A hop that leaves Zenodo is refused BEFORE the request for it is sent.

    The resolver answers 302 to a host outside the table. ``curl -L``
    would have contacted that host by the time its final URL was
    readable; the hand-followed loop must never ask for it at all, so
    the recorded URLs carry exactly the one request that was allowed.

    Kills: skipping the host check in fnFetchWithinAllowlist.
    """
    baTarball = gzip.compress(b"bytes behind a hostile redirect")
    dictRun = _fdictDriveFallback(
        tmp_path, baTarball,
        "sha256:" + hashlib.sha256(baTarball).hexdigest(),
        dictEnvironmentExtra={
            "VAIBIFY_TEST_REDIRECT_TO": "https://evil.example/records/7000001",
        },
    )
    assert dictRun["iExit"] != 0
    assert "refusing to fetch from evil.example" in dictRun["sStderr"]
    assert dictRun["listCurlUrls"] == ["https://doi.org/10.5281/zenodo.7000001"]
    assert not (dictRun["pathRecord"] / "loaded.bin").exists()
    assert not (dictRun["pathRepo"] / S_LOADED_FROM_ARCHIVE_MARKER).exists()


@_skipWithoutBash
@_skipWithoutJq
@pytest.mark.falsification
def test_a_recorded_service_composes_the_record_url_and_never_asks_the_resolver(
    tmp_path,
):
    """Kills: following the DOI whether or not the record names its service."""
    baTarball = gzip.compress(b"bytes on the sandbox")
    dictRun = _fdictDriveFallback(
        tmp_path, baTarball,
        "sha256:" + hashlib.sha256(baTarball).hexdigest(),
        dictRecordExtra={"sZenodoService": "sandbox"},
    )
    assert dictRun["iExit"] == 0, dictRun["sStderr"]
    assert dictRun["listCurlUrls"] == [
        "https://sandbox.zenodo.org/records/7000001/files/"
        "environment-image.tar.gz?download=1",
    ]


@_skipWithoutBash
@_skipWithoutJq
def test_an_unknown_service_in_the_record_is_refused_without_a_fetch(tmp_path):
    baTarball = gzip.compress(b"bytes nobody asks for")
    dictRun = _fdictDriveFallback(
        tmp_path, baTarball,
        "sha256:" + hashlib.sha256(baTarball).hexdigest(),
        dictRecordExtra={"sZenodoService": "mirror"},
    )
    assert dictRun["iExit"] != 0
    assert "mirror" in dictRun["sStderr"]
    assert dictRun["listCurlUrls"] == []


def test_the_shell_and_the_client_spell_the_same_hosts():
    """The service table in the script IS the client's table, arm for arm.

    Rendered from the table rather than typed twice, and read back out
    of the shell text here so a rendering that dropped an arm, or an
    allowlist that forgot a host, fails by name.
    """
    sScript = fsRenderReproduceScript({"listSteps": []})
    dictShell = dict(re.findall(
        r"^        (\w+)\) printf '%s' '([^']+)' ;;$", sScript, re.MULTILINE,
    ))
    assert dictShell == fdictZenodoServiceTable()
    matchAllow = re.search(r"^        (\S+)\) return 0 ;;$", sScript, re.MULTILINE)
    assert matchAllow is not None
    assert set(matchAllow.group(1).split("|")) == (
        {f"{sBase}/*" for sBase in dictShell.values()}
        | {S_DOI_RESOLVER_BASE.rstrip("/") + "/*"}
    )


def test_the_shell_never_lets_curl_follow_a_redirect_on_its_own():
    """Every curl in the script is the one inside the checked loop, sans -L."""
    sScript = fsRenderReproduceScript({"listSteps": []})
    assert "--location" not in sScript
    assert re.search(r"\bcurl -[A-Za-z]*L\b", sScript) is None
    listInvocations = re.findall(r"^.*\bcurl -.*$", sScript, re.MULTILINE)
    assert len(listInvocations) == 1, listInvocations
    iLoopStart = sScript.index("fnFetchWithinAllowlist() {")
    iLoopEnd = sScript.index("\n}\n", iLoopStart)
    assert iLoopStart < sScript.index(listInvocations[0]) < iLoopEnd


@_skipWithoutBash
@_skipWithoutJq
@pytest.mark.falsification
def test_the_shell_bounds_the_archive_download_to_the_recorded_size(tmp_path):
    """The reproducer's fetch is bounded by the envelope's recorded size.

    curl is told the ceiling up front, and the bytes that landed are
    measured against the record before the hash is even computed --
    a broken permitted host cannot fill the disk, and a tarball that
    is not the recorded size never reaches ``docker load``.

    Kills: dropping the size check between the fetch and the hash.
    """
    baTarball = gzip.compress(b"bytes with a hash and a size")
    sSha = "sha256:" + hashlib.sha256(baTarball).hexdigest()
    (tmp_path / "bounded").mkdir()
    dictRun = _fdictDriveFallback(tmp_path / "bounded", baTarball, sSha)
    assert dictRun["iExit"] == 0, dictRun["sStderr"]
    assert (dictRun["pathRecord"] / "curl.maxfilesize").read_text().split() == [
        str(len(baTarball)),
    ]
    (tmp_path / "oversize").mkdir()
    dictOversize = _fdictDriveFallback(
        tmp_path / "oversize", baTarball, sSha,
        dictRecordExtra={"iTarballBytes": len(baTarball) - 1},
    )
    assert dictOversize["iExit"] != 0
    assert "size the envelope records" in dictOversize["sStderr"]
    assert not (dictOversize["pathRecord"] / "loaded.bin").exists(), (
        "a tarball of the wrong size reached docker load"
    )


@_skipWithoutBash
@_skipWithoutJq
def test_the_shell_refuses_an_archive_record_without_a_size(tmp_path):
    baTarball = gzip.compress(b"bytes nobody measured")
    sSha = "sha256:" + hashlib.sha256(baTarball).hexdigest()
    dictRun = _fdictDriveFallback(
        tmp_path, baTarball, sSha, dictRecordExtra={"iTarballBytes": None},
    )
    assert dictRun["iExit"] != 0
    assert "records no size" in dictRun["sStderr"]
    assert not any("/files/" in sUrl for sUrl in dictRun["listCurlUrls"]), (
        "the unbounded file was fetched anyway"
    )
