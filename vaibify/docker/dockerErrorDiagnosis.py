"""Pattern-match Docker init errors into actionable hints.

Common runtime failures (Colima stale disk lock, daemon not running,
absent socket, docker binary missing, socket permission denied) get
specific hints and copy-pasteable shell commands. Unrecognized
failures still produce a generic fallback so the caller can pair the
hint with the verbatim error text.

The same catalog feeds the FastAPI lazy-init path
(``pipelineServer._fnRecordDockerError``), the CLI preflight
(``preflightChecks.fpreflightDaemon``), and the ``vaibify doctor``
diagnostic probes that tail the Colima hostagent log or the systemd
journal. Keeping one catalog avoids drift between those surfaces.

**The runtime-dependent answers are not written here.** Three of them
-- what starts a stopped daemon, what restarts a stale Colima, and
what a permission-denied socket needs -- depend on WHICH runtime this
host talks to, and this module used to decide that from the context
NAME alone. It therefore answered ``colima start`` to a Docker Desktop
user, the default profile to somebody running ``colima --profile
gpu``, and ``sudo systemctl start docker`` to a rootless daemon whose
unit is a ``--user`` one. Those answers now come from
``runtimeRemedies``, which asks the classifier; this module keeps the
PATTERN MATCHING, which is what it is actually good at.

**A sentence this module composes about a failed archive read quotes no
host bind-source path**: every source the container mounts is replaced
in the daemon's words before they are bounded.
"""


import re
from urllib.parse import urlsplit


__all__ = [
    "fdictDiagnoseDockerError", "fdictDiagnoseContainerOperationError",
    "fsExplainContainerOperationFailure", "fsExplainArchiveReadFailure",
    "flistDecisiveBuildLines",
    "fdictDiagnoseBuildFailure", "fdictExplainBuildFailure",
    "fsExplainBuildFailure",
    "fbErrorIsDiskFull", "fdictDiagnoseDaemonDiskFull",
    "fdictDescribeBuildOutcome", "fsDescribeBuildFailureSafety",
    "S_OUTCOME_TRY_AGAIN_LATER", "S_OUTCOME_FIX_THE_FILE",
    "S_OUTCOME_FIX_THIS_COMPUTER", "S_OUTCOME_UPDATE_VAIBIFY",
    "S_OUTCOME_DIAGNOSE",
]


# ENOSPC is 28 on Linux and macOS alike. Docker and Go say the phrase;
# a program inside the container may say only its errno (Python's
# "[Errno 28]", Rust's "(os error 28)") or Node's code.
_RE_DISK_FULL = re.compile(
    r"no space left|\benospc\b|(?:errno|os error)\s*28\b", re.IGNORECASE,
)


def fbErrorIsDiskFull(sError):
    """True if the text says a write failed because a disk had no room."""
    return bool(_RE_DISK_FULL.search(sError or ""))


def fdictDiagnoseDaemonDiskFull(
    dictRuntime=None, sCause="The Docker daemon's disk is full.",
):
    """Return ``{sHint, sCommand}`` for a Docker daemon with no room left.

    Reclaiming is the command, because it costs nothing an envelope
    pins. Enlarging the disk is the runtime's own sentence, and an
    unidentified runtime is told only that it can be done -- a guessed
    ``colima`` command on Docker Desktop is the failure the remedy
    catalog exists to prevent.
    """
    from .dockerContext import S_RUNTIME_UNKNOWN
    from .runtimeRemedies import (
        S_SITUATION_MORE_DAEMON_DISK, S_SITUATION_RECLAIM_DISK,
        ftRemedyForSituation,
    )
    dictRuntime = _fdictResolveRuntime(dictRuntime)
    sReclaim, sCommand = ftRemedyForSituation(
        S_SITUATION_RECLAIM_DISK, dictRuntime,
    )
    sHint = f"{sCause} `docker system df` shows what holds it. {sReclaim}"
    if dictRuntime.get("sRuntime", S_RUNTIME_UNKNOWN) == S_RUNTIME_UNKNOWN:
        return {
            "sHint": sHint + " If that is not enough, enlarge the "
                             "daemon's disk.",
            "sCommand": sCommand,
        }
    sEnlarge, sEnlargeCommand = ftRemedyForSituation(
        S_SITUATION_MORE_DAEMON_DISK, dictRuntime,
    )
    sHint += f" If that is not enough: {sEnlarge}"
    if sEnlargeCommand:
        sHint += f" ({sEnlargeCommand})"
    return {"sHint": sHint, "sCommand": sCommand}


def fdictDiagnoseDockerError(
    sError, sContext="", sPlatform="", dictRuntime=None,
):
    """Return ``{sHint, sCommand}`` for a Docker init error string.

    ``sContext`` is the active Docker context name (``"colima"``,
    ``"desktop-linux"``, …). ``sPlatform`` is ``sys.platform``.

    ``dictRuntime`` is the answer from
    :func:`dockerContext.fdictClassifyDockerRuntime`, and it is what
    the three runtime-dependent branches are decided from. A caller
    that has already classified passes it; one that has not gets a
    classification made here, because the alternative -- falling back
    to the context NAME -- is exactly the guess that answered ``colima
    start`` to Docker Desktop users. The classification is made only
    on the branches that need it, so the common paths cost nothing.
    """
    sLower = (sError or "").lower()
    if fbErrorIsDiskFull(sLower):
        return fdictDiagnoseDaemonDiskFull(dictRuntime)
    if "in use by instance" in sLower:
        return _fdictColimaStaleLockDiagnosis(
            _fdictResolveRuntime(dictRuntime),
        )
    if _fbErrorIsDaemonUnreachable(sLower):
        return _fdictDaemonUnreachableDiagnosis(
            _fdictResolveRuntime(dictRuntime),
        )
    if _fbErrorIsSocketAbsent(sLower):
        return _fdictSocketAbsentDiagnosis(
            _fdictResolveRuntime(dictRuntime),
        )
    if _fbErrorIsBinaryMissing(sLower):
        return _fdictBinaryMissingDiagnosis(sPlatform)
    if "permission denied" in sLower:
        return _fdictPermissionDeniedDiagnosis(
            _fdictResolveRuntime(dictRuntime),
        )
    return _fdictUnknownErrorDiagnosis()


def _fdictResolveRuntime(dictRuntime):
    """Return the caller's classification, or make one."""
    if dictRuntime:
        return dictRuntime
    from .dockerContext import fdictClassifyDockerRuntime
    return fdictClassifyDockerRuntime()


def _fdictRuntimeRemedy(sSituation, dictRuntime):
    """Return the catalog shape for one runtime-dependent situation."""
    from .runtimeRemedies import ftRemedyForSituation
    sHint, sCommand = ftRemedyForSituation(sSituation, dictRuntime)
    return {"sHint": sHint, "sCommand": sCommand}


def _fdictColimaStaleLockDiagnosis(dictRuntime):
    """Diagnosis for a Colima VM disk lock left from an unclean shutdown."""
    from .runtimeRemedies import S_SITUATION_STALE_COLIMA_LOCK
    return _fdictRuntimeRemedy(S_SITUATION_STALE_COLIMA_LOCK, dictRuntime)


def _fdictDaemonUnreachableDiagnosis(dictRuntime):
    """Diagnosis for a daemon-unreachable error, from the RUNTIME."""
    from .runtimeRemedies import S_SITUATION_DAEMON_UNREACHABLE
    return _fdictRuntimeRemedy(S_SITUATION_DAEMON_UNREACHABLE, dictRuntime)


def _fdictSocketAbsentDiagnosis(dictRuntime):
    """Diagnosis for a connection that found no socket file to open.

    This must be answered separately from a missing binary, and the
    two are easy to confuse: docker-py reports it as ``Error while
    fetching server API version: ('Connection aborted.',
    FileNotFoundError(2, 'No such file or directory'))``, a message
    naming neither the socket path nor the word "docker". The
    binary-missing patterns below therefore matched it and told
    researchers with a working ``docker`` CLI to install Docker
    (researcher-reported on Ubuntu, 2026-09-04).

    When the classifier knows WHICH runtime owns the endpoint, an
    absent socket there has one meaning -- that runtime is not
    running -- and the answer is the same one the daemon-unreachable
    branch gives, so the dashboard and ``vaibify doctor`` cannot
    describe one stopped Colima two different ways (they did, on
    2026-09-18). Only an UNKNOWN runtime leaves the ambiguity real:
    the daemon is stopped, or it listens somewhere vaibify did not
    resolve -- a rootless or Docker Desktop context the researcher's
    shell inherits and the hub process did not -- and then the
    command is the one that tells them which.
    """
    from .dockerContext import S_RUNTIME_UNKNOWN
    from .runtimeRemedies import S_SITUATION_DAEMON_UNREACHABLE
    if dictRuntime.get("sRuntime", S_RUNTIME_UNKNOWN) != S_RUNTIME_UNKNOWN:
        return _fdictRuntimeRemedy(
            S_SITUATION_DAEMON_UNREACHABLE, dictRuntime,
        )
    return {
        "sHint": "No Docker socket exists at the endpoint vaibify "
                 "resolved. Compare the active endpoint the command "
                 "below prints with the one vaibify used: if they "
                 "match, the daemon is stopped; if they differ, "
                 "vaibify inherited a different Docker context than "
                 "your shell.",
        "sCommand": "docker context ls",
    }


def _fdictBinaryMissingDiagnosis(sPlatform):
    """Diagnosis for a missing 'docker' binary on PATH."""
    if sPlatform == "linux":
        return {
            "sHint": "The 'docker' command was not found on PATH. "
                     "Install Docker Engine for your distribution.",
            "sCommand": "sudo apt-get install -y docker.io",
        }
    return {
        "sHint": "The 'docker' command was not found on PATH. "
                 "Install Docker Desktop or Colima.",
        "sCommand": "brew install colima docker",
    }


def _fdictPermissionDeniedDiagnosis(dictRuntime):
    """Diagnosis for a permission-denied error on the Docker socket.

    The ``docker`` group answer belongs to a ROOTFUL Linux daemon and
    nowhere else. A rootless daemon's socket is the caller's own and
    the group does not govern it, so that advice is not merely
    unhelpful there -- it sends a researcher to add themselves to a
    group that changes nothing.
    """
    from .dockerContext import S_RUNTIME_LINUX_ROOTFUL
    from .runtimeRemedies import S_SITUATION_RESTART_RUNTIME
    if dictRuntime.get("sRuntime") == S_RUNTIME_LINUX_ROOTFUL:
        return {
            "sHint": "Docker socket permission was denied. Add your "
                     "user to the 'docker' group and re-login.",
            "sCommand": "sudo usermod -aG docker $USER",
        }
    dictRemedy = _fdictRuntimeRemedy(
        S_SITUATION_RESTART_RUNTIME, dictRuntime,
    )
    return {
        "sHint": (
            "Docker socket permission was denied, so the socket is "
            "not owned the way this host expects. " + dictRemedy["sHint"]
        ),
        "sCommand": dictRemedy["sCommand"],
    }


def _fdictUnknownErrorDiagnosis():
    """Fallback diagnosis when no pattern matches the error string."""
    return {
        "sHint": "Docker is not reachable. Verify that your Docker "
                 "runtime is running and that 'docker info' succeeds.",
        "sCommand": "docker info",
    }


def _fbErrorIsDaemonUnreachable(sLower):
    """True if the error text suggests the daemon socket is down."""
    if "cannot connect" in sLower and (
        "daemon" in sLower or "docker.sock" in sLower
    ):
        return True
    if "connection refused" in sLower and "docker" in sLower:
        return True
    if "is the docker daemon running" in sLower:
        return True
    return False


def _fbErrorIsConnectionFailure(sLower):
    """True if the error text came from a daemon CONNECTION attempt."""
    if "error while fetching server api version" in sLower:
        return True
    return "connection aborted" in sLower


def _fbErrorIsSocketAbsent(sLower):
    """True if a connection attempt found no socket file at its endpoint."""
    if not _fbErrorIsConnectionFailure(sLower):
        return False
    return "filenotfounderror" in sLower or "[errno 2]" in sLower


def _fbErrorIsBinaryMissing(sLower):
    """True if the error text suggests the 'docker' binary is absent.

    Every clause requires the word "docker": a bare
    ``FileNotFoundError`` says only that SOMETHING was absent, and
    claiming it was the CLI is a statement the text does not support.
    """
    if ".sock" in sLower:
        return False
    if "docker" not in sLower:
        return False
    if "filenotfounderror" in sLower:
        return True
    if "no such file or directory" in sLower:
        return True
    return "[errno 2]" in sLower


_RE_ALLOCATED_PORT = re.compile(r"(?:0\.0\.0\.0|127\.0\.0\.1|\[::\]|:)(\d{2,5})\b")


def _fdictImageNotBuiltDiagnosis(sProjectName):
    """The daemon looked for an image nobody has built yet.

    Docker's own wording -- "pull access denied ... repository does not
    exist or may require 'docker login'" -- is about Docker Hub, and a
    researcher who had just created the project read it as vaibify
    denying that the project existed (2026-09-18).
    """
    return {
        "sHint": (
            f"The image for '{sProjectName}' has not been built yet, so "
            "there is nothing to start. Click its tile to build it, or "
            "choose Rebuild from its \u22ee menu."
        ),
        "sCommand": f"vaibify build -p {sProjectName}",
    }


def _fdictPortTakenDiagnosis(sLower):
    """A port the container publishes is held by another program."""
    matchPort = _RE_ALLOCATED_PORT.search(sLower)
    sPort = matchPort.group(1) if matchPort else ""
    sWhich = f"port {sPort}" if sPort else "a port this container publishes"
    return {
        "sHint": (
            f"Another program on this machine is already listening on "
            f"{sWhich}. Stop that program, or change the port in the "
            "project's settings (\u2699 on its tile), then start again."
        ),
        "sCommand": f"lsof -nP -iTCP:{sPort} -sTCP:LISTEN" if sPort else "",
    }


def _fdictNameTakenDiagnosis(sProjectName):
    """A container with this name survives from an earlier start."""
    return {
        "sHint": (
            f"A container named '{sProjectName}' already exists from an "
            "earlier start, so a new one cannot be created under that "
            "name. Remove the old one, then start again."
        ),
        "sCommand": f"docker rm -f {sProjectName}",
    }


def _fdictMountSourceMissingDiagnosis():
    """A host directory the container mounts is gone."""
    return {
        "sHint": (
            "A directory this container mounts from this machine no "
            "longer exists. Restore it, or remove that entry from the "
            "project's bind mounts, then start again."
        ),
        "sCommand": "",
    }


def fdictDiagnoseContainerOperationError(
    sError, sProjectName, dictRuntime=None,
):
    """Return ``{sHint, sCommand}`` for a failed create/start/stop/build.

    The daemon's stderr is precise and useless to a researcher: it
    names Docker Hub, port bindings and mount configs in Docker's own
    vocabulary. This branch of the catalog translates the failures
    vaibify has watched researchers hit into a sentence about THEIR
    project and the control that fixes it. ``None`` means the text
    matched nothing, and the caller shows it as it came -- a guess
    dressed as a diagnosis is the failure the whole catalog exists to
    prevent.
    """
    sLower = (sError or "").lower()
    if not sLower:
        return None
    if fbErrorIsDiskFull(sLower):
        # First: a pull that could not write leads with "Unable to find
        # image", and a create that could not write with whatever the
        # daemon was doing when the disk ran out.
        return fdictDiagnoseDaemonDiskFull(dictRuntime)
    if (
        "unable to find image" in sLower
        or "pull access denied" in sLower
        or "repository does not exist" in sLower
        or "no such image" in sLower
    ):
        return _fdictImageNotBuiltDiagnosis(sProjectName)
    if "port is already allocated" in sLower or "address already in use" in sLower:
        return _fdictPortTakenDiagnosis(sLower)
    if "is already in use by container" in sLower:
        return _fdictNameTakenDiagnosis(sProjectName)
    if "bind source path does not exist" in sLower or (
        "invalid mount config" in sLower
    ):
        return _fdictMountSourceMissingDiagnosis()
    if _fbErrorIsDaemonUnreachable(sLower):
        return _fdictDaemonUnreachableDiagnosis(
            _fdictResolveRuntime(dictRuntime),
        )
    if "permission denied" in sLower:
        return _fdictPermissionDeniedDiagnosis(
            _fdictResolveRuntime(dictRuntime),
        )
    return None


def fsExplainContainerOperationFailure(sOperation, sProjectName, sRawError):
    """Return the one sentence a researcher reads for a failed operation.

    Leads with the translated cause and what to do; keeps the daemon's
    own words, bounded, in parentheses, because a translation that hid
    its evidence could not be checked and a wrong one could not be
    caught.
    """
    sRaw = " ".join((sRawError or "").split())[:240]
    dictDiagnosis = fdictDiagnoseContainerOperationError(sRaw, sProjectName)
    if dictDiagnosis is None:
        return f"{sOperation} of '{sProjectName}' failed: {sRaw}"
    sSentence = f"{sOperation} of '{sProjectName}' failed. {dictDiagnosis['sHint']}"
    if dictDiagnosis["sCommand"]:
        sSentence += f" Command: {dictDiagnosis['sCommand']}"
    return f"{sSentence} (Docker said: {sRaw})"


S_REDACTED_HOST_PATH = "<host path>"


def fsExplainArchiveReadFailure(
    sWhat, sPath, sRawError, listMissingSecretTargets, listHostSources,
):
    """Return the sentence a researcher reads for a failed archive read.

    With no missing secret it is the sentence the read always raised.
    With one or more, it names them as the LIKELY cause, because the
    archive behavior behind it was measured on one runtime, and names
    the control that replaces them. Each host source is replaced before
    the daemon's words are bounded: a bound taken first can cut a path
    into a fragment that no replacement matches.
    """
    sRedacted = _fsRedactHostSources(sRawError, listHostSources)
    if not listMissingSecretTargets:
        return f"Cannot read {sWhat} from container: {sPath}: {sRedacted}"
    sQuoted = " ".join(sRedacted.split())[:240]
    return (
        f"Cannot read {sPath} from the container. A file it mounts from "
        f"this computer is missing ({', '.join(listMissingSecretTargets)}), "
        "which is the likely cause: on some Docker runtimes a missing mount "
        "source stops every copy out of a container. Use Restart Container "
        "in vaibify (or `vaibify stop && vaibify start`), which starts a "
        "new container with a fresh copy; `docker restart` reuses the "
        f"missing file. (Docker said: {sQuoted})"
    )


def _fsRedactHostSources(sText, listHostSources):
    """Return ``sText`` with every host source replaced, longest first."""
    sRedacted = sText or ""
    for sSource in sorted(set(listHostSources), key=len, reverse=True):
        if sSource:
            sRedacted = sRedacted.replace(sSource, S_REDACTED_HOST_PATH)
    return sRedacted


_RE_BUILDKIT_LINE_PREFIX = re.compile(r"^#\d+\s+(?:\d+\.\d+\s+)?")
_T_BUILD_DECISIVE_MARKERS = (
    "this build stopped on purpose", "e: ", "error", "could not resolve",
    "temporary failure resolving", "failed to fetch", "no space left",
    "enospc", "errno 28",
    "pull access denied", "not found", "unable to locate package",
    "no matching distribution", "could not find a version",
    "did not complete successfully", "returned a non-zero code",
    "permission denied", "connection refused", "timed out",
    "requires buildkit", "failed to parse platform",
    "toomanyrequests", "pull rate limit", "tls handshake",
    "tls or network failure", "failed building wheel", "killed",
)


def flistDecisiveBuildLines(sStderrTail, iLimit=6):
    """Return the lines of a build's output that say why it failed.

    BuildKit ends a failed build by echoing the whole failing Dockerfile
    step, sixty lines of ``>>>``-prefixed source, which is what filled
    the tail a researcher was shown while the one apt line that named
    the cause had scrolled out of it. The echo and the separators are
    dropped, the ``#12 3.45`` prefixes stripped, and only lines carrying
    a failure marker survive, newest last.
    """
    listDecisive = []
    for sRawLine in (sStderrTail or "").splitlines():
        sLine = _RE_BUILDKIT_LINE_PREFIX.sub("", sRawLine).strip()
        if not sLine or ">>>" in sLine or set(sLine) <= {"-", "="}:
            continue
        if re.match(r"^\s*\d+\s*\|", sRawLine):
            continue
        sLower = sLine.lower()
        if any(sMarker in sLower for sMarker in _T_BUILD_DECISIVE_MARKERS):
            if sLine not in listDecisive:
                listDecisive.append(sLine)
    return listDecisive[-iLimit:]


_REGEX_PIP_MISSING_DISTRIBUTION = re.compile(
    r"No matching distribution found for (\S+)"
    r"|Could not find a version that satisfies the requirement (\S+)",
)


def _fsMissingRequirementName(sStderrTail):
    """Return the requirement pip refused, or ``""`` when its line is gone."""
    matchName = _REGEX_PIP_MISSING_DISTRIBUTION.search(sStderrTail or "")
    if matchName is None:
        return ""
    return (matchName.group(1) or matchName.group(2)).strip("'\"")


def _fsExplainMissingDistribution(sStderrTail):
    """Name the requirement pip refused, when its line survives the tail.

    The generic sentence sent a researcher to reread every name in
    vaibify.yml while pip's own line, three lines up, said "matplolib".
    """
    sRequirement = _fsMissingRequirementName(sStderrTail)
    if not sRequirement:
        return (
            "A name or version under pythonPackages in vaibify.yml does "
            "not exist on the package index. Fix it, then rebuild."
        )
    return (
        f"'{sRequirement}' under pythonPackages in vaibify.yml does not "
        "exist on the package index, or no release of it matches. Fix "
        "the name or version in vaibify.yml, then rebuild."
    )


def _fbLegacyBuilderMetBuildKitSyntax(sLower):
    """Return True for the legacy builder's two refusals of BuildKit syntax.

    Its words, measured on Docker 28.4: "the --mount option requires
    BuildKit", and an empty ``$BUILDPLATFORM`` read as "failed to parse
    platform : \"\"". vaibify refuses such a build before Docker runs
    (``buildKitRequirement``); this names the cause if one gets past.
    """
    return "requires buildkit" in sLower or (
        'failed to parse platform : ""' in sLower)


# apt's words for a request the server ANSWERED with an error status:
# "Failed to fetch https://host/path  503  Service Unavailable [IP: ...]".
_REGEX_APT_FETCH_ANSWERED = re.compile(
    r"Failed to fetch\s+(?P<sUrl>\S+)\s+(?P<sStatus>\d{3})\s+"
    r"(?P<sReason>[^\[\r\n]*)",
    re.IGNORECASE,
)


def _ftDescribeArchiveAnswer(matchAnswer):
    """Return ``(sHost, sStatusText)`` for one answered fetch."""
    sUrl = matchAnswer.group("sUrl")
    sHost = urlsplit(sUrl).hostname or sUrl
    sStatusText = " ".join(
        [matchAnswer.group("sStatus")] + matchAnswer.group("sReason").split())
    return sHost, sStatusText


def _fdictDiagnoseArchiveAnswer(listDecisive):
    """Return the hint for a fetch the archive server answered, or None.

    A "failed to fetch" that carries an HTTP status reached the server,
    so the generic reading -- the daemon's resolver or network failed --
    is false. It sent a researcher to restart Colima while
    snapshot.ubuntu.com answered 503 for one index (2026-11-30). A 5xx
    is the service failing: nothing on this side fixes it, so no
    diagnosis is offered. A 404 or 410 says the address does not exist
    there. Any other status keeps the generic reading.
    """
    listAnswers = [
        matchAnswer for matchAnswer in
        (_REGEX_APT_FETCH_ANSWERED.search(sLine) for sLine in listDecisive)
        if matchAnswer is not None
    ]
    for matchAnswer in listAnswers:
        if matchAnswer.group("sStatus").startswith("5"):
            sHost, sStatusText = _ftDescribeArchiveAnswer(matchAnswer)
            return {"sHint": (
                f"The package archive at {sHost} was reached and refused "
                f"part of what the build asked for (HTTP {sStatusText}), "
                "so the fault is that service's: nothing on this "
                "computer, its network or this project will fix it. "
                f"Rebuild later, when {sHost} serves it again; an image "
                "this project already has is untouched and still starts."
            ), "sCommand": "", "bOfferDiagnosis": False,
                "sBranch": S_BRANCH_ARCHIVE_UNAVAILABLE, "sHost": sHost}
    for matchAnswer in listAnswers:
        if matchAnswer.group("sStatus") in ("404", "410"):
            sHost, sStatusText = _ftDescribeArchiveAnswer(matchAnswer)
            return {"sHint": (
                f"The package archive at {sHost} was reached and answered "
                f"that it has no such file (HTTP {sStatusText}), so this "
                "is not a network failure: the address in Docker's words "
                "below does not exist on that server. The address comes "
                "from vaibify's own Dockerfile, so update vaibify, then "
                "rebuild; if it still fails, report it with this output."
            ), "sCommand": "", "sBranch": S_BRANCH_ARCHIVE_FILE_MISSING,
                "sHost": sHost}
    return None


# Which recognised cause a build failure is. Each diagnosis carries one,
# so a reader that must decide what to OFFER (try again, fix the file,
# fix this computer, update vaibify, diagnose) reads the classifier's
# verdict instead of re-reading its prose.
S_BRANCH_DISK_FULL = "disk-full"
S_BRANCH_OUT_OF_MEMORY = "out-of-memory"
S_BRANCH_BUILDX_MISSING = "buildx-missing"
S_BRANCH_ARCHIVE_UNAVAILABLE = "archive-unavailable"
S_BRANCH_ARCHIVE_FILE_MISSING = "archive-file-missing"
S_BRANCH_REGISTRY_RATE_LIMIT = "registry-rate-limit"
S_BRANCH_TOOLCHAIN = "toolchain"
S_BRANCH_SYSTEM_PACKAGE_UNKNOWN = "system-package-unknown"
S_BRANCH_PYTHON_PACKAGE_UNKNOWN = "python-package-unknown"
S_BRANCH_PYTHON_PACKAGE_BUILD = "python-package-build"
S_BRANCH_NETWORK = "network"
S_BRANCH_BASE_IMAGE_UNAVAILABLE = "base-image-unavailable"

# A step the kernel killed for memory exits 137 (128 + SIGKILL); BuildKit
# says "exit code: 137", the docker client "exit 137".
_RE_OUT_OF_MEMORY = re.compile(
    r"exit (?:code: )?137\b|killed signal 9|signal: killed", re.IGNORECASE,
)


def fdictDiagnoseBuildFailure(
    sStderrTail, sProjectName, dictRuntime=None, sRawError="",
):
    """Return ``{sHint, sCommand, sBranch}`` for a failed image build, or None.

    A cause that lies on another machine adds ``bOfferDiagnosis: False``:
    the diagnosis runs this host's checks, which cannot find it. The
    causes are judged in order: a full disk or a killed step first,
    because a step that could not write or was killed fails in whatever
    way it fails, and its own banner may blame something else; a server
    that refused the index before the "unable to locate package" that
    follows from it.
    """
    listDecisive = flistDecisiveBuildLines(sStderrTail, 200)
    sLower = "\n".join(listDecisive).lower()
    if _RE_OUT_OF_MEMORY.search(sRawError or "") and not fbErrorIsDiskFull(
            sLower):
        return _fdictOutOfMemoryDiagnosis(dictRuntime)
    if not sLower:
        return None
    for fnDiagnose in _T_BUILD_DIAGNOSES:
        dictDiagnosis = fnDiagnose(sLower, listDecisive, sStderrTail,
                                   dictRuntime)
        if dictDiagnosis is not None:
            return dictDiagnosis
    return None


def _fdictDiagnoseDiskFull(sLower, listDecisive, sStderrTail, dictRuntime):
    """A full daemon disk, judged before every other cause."""
    if not fbErrorIsDiskFull(sLower):
        return None
    return dict(fdictDiagnoseDaemonDiskFull(dictRuntime, sCause=(
        "The Docker daemon's disk is full, so the failing step could "
        "not write; whatever else that step printed follows from that."
    )), sBranch=S_BRANCH_DISK_FULL)


def _fdictOutOfMemoryDiagnosis(dictRuntime):
    """Return the diagnosis for a step the kernel killed for memory."""
    from .runtimeRemedies import (
        S_SITUATION_MORE_DAEMON_MEMORY, ftRemedyForSituation,
    )
    sRemedy, sCommand = ftRemedyForSituation(
        S_SITUATION_MORE_DAEMON_MEMORY, _fdictResolveRuntime(dictRuntime))
    return {"sHint": (
        "A build step was killed (exit 137), which is what the kernel "
        "does to a process when the Docker daemon runs out of memory. "
        f"{sRemedy}"
    ), "sCommand": sCommand, "sBranch": S_BRANCH_OUT_OF_MEMORY}


def _fdictDiagnoseOutOfMemory(sLower, listDecisive, sStderrTail, dictRuntime):
    """A step the kernel killed, by its exit status in the step's own line."""
    if not _RE_OUT_OF_MEMORY.search(sLower):
        return None
    return _fdictOutOfMemoryDiagnosis(dictRuntime)


def _fdictDiagnoseBuildKit(sLower, listDecisive, sStderrTail, dictRuntime):
    """The legacy builder refusing syntax only buildx can build."""
    if not _fbLegacyBuilderMetBuildKitSyntax(sLower):
        return None
    return {"sHint": (
        "This Dockerfile needs docker buildx (BuildKit), and the build "
        "ran on Docker's legacy builder, which cannot build it. Install "
        "buildx, then build again."
    ), "sCommand": "vaibify setup-docker", "sBranch": S_BRANCH_BUILDX_MISSING}


def _fdictDiagnoseArchive(sLower, listDecisive, sStderrTail, dictRuntime):
    """An archive server that answered the fetch with an error status."""
    return _fdictDiagnoseArchiveAnswer(listDecisive)


def _fdictDiagnoseRateLimit(sLower, listDecisive, sStderrTail, dictRuntime):
    """Docker Hub refusing more anonymous pulls from this address."""
    if "toomanyrequests" not in sLower and "pull rate limit" not in sLower:
        return None
    return {"sHint": (
        "Docker Hub refused to send the base image because this address "
        "has used up its pull allowance for now. Wait a few hours, run "
        "`docker login` (a free account has a higher allowance), or set "
        "baseImage in vaibify.yml to a mirror."
    ), "sCommand": "docker login", "bOfferDiagnosis": False,
        "sBranch": S_BRANCH_REGISTRY_RATE_LIMIT,
        "sHost": "registry-1.docker.io"}


def _fdictDiagnoseToolchain(sLower, listDecisive, sStderrTail, dictRuntime):
    """vaibify's own pinned compilers could not be installed."""
    if "this build stopped on purpose" not in sLower and (
            "toolchain" not in sLower):
        return None
    return {"sHint": (
        "vaibify's pinned compiler toolchain could not be installed from "
        "Ubuntu's archive snapshot. This is vaibify's own pin, not your "
        "project's packages: either the pin list and the snapshot date in "
        "vaibify's Dockerfile disagree, snapshot.ubuntu.com could not be "
        "reached, or the daemon's architecture has no pin list (amd64 and "
        "arm64 do). Update vaibify, or report the build output, which "
        "lists what the archive offers. In a vaibify checkout: "
        "python tools/checkToolchainEpoch.py --verify"
    ), "sCommand": "", "sBranch": S_BRANCH_TOOLCHAIN}


def _fdictDiagnoseSystemPackage(sLower, listDecisive, sStderrTail, dictRuntime):
    """apt does not know a name under systemPackages."""
    if "unable to locate package" not in sLower:
        return None
    return {"sHint": (
        "A name under systemPackages in vaibify.yml is not a package "
        "Ubuntu's archive knows. Fix the name, then rebuild."
    ), "sCommand": "", "sBranch": S_BRANCH_SYSTEM_PACKAGE_UNKNOWN}


def _fdictDiagnosePythonPackage(sLower, listDecisive, sStderrTail, dictRuntime):
    """pip found no distribution for a name under pythonPackages."""
    if "no matching distribution" not in sLower and (
            "could not find a version" not in sLower):
        return None
    return {"sHint": _fsExplainMissingDistribution(sStderrTail),
            "sCommand": "", "sBranch": S_BRANCH_PYTHON_PACKAGE_UNKNOWN,
            "sRequirement": _fsMissingRequirementName(sStderrTail)}


_T_SOURCE_BUILD_MARKERS = (
    "gcc: error:", "error: invalid command 'bdist_wheel'",
    "failed building wheel for", "error: command '",
)


def _fdictDiagnoseSourceBuild(sLower, listDecisive, sStderrTail, dictRuntime):
    """pip fell back to compiling a package, and the compile failed."""
    if not any(sMarker in sLower for sMarker in _T_SOURCE_BUILD_MARKERS):
        return None
    return {"sHint": (
        "A package under pythonPackages in vaibify.yml had no prebuilt "
        "wheel for this platform, and compiling it from source failed "
        "(--prefer-binary is already applied). Pin a version that ships "
        "a wheel, or add the system library it needs to systemPackages, "
        "then rebuild."
    ), "sCommand": "", "sBranch": S_BRANCH_PYTHON_PACKAGE_BUILD}


_T_NETWORK_MARKERS = (
    "could not resolve", "temporary failure resolving", "failed to fetch",
    "timed out", "tls handshake", "ssleoferror", "error:0a00010b",
    "tls or network failure",
)


def _fdictDiagnoseNetwork(sLower, listDecisive, sStderrTail, dictRuntime):
    """The daemon could not reach what the build downloads."""
    if not any(sMarker in sLower for sMarker in _T_NETWORK_MARKERS):
        return None
    return {"sHint": (
        "The build could not reach the package archives from inside "
        "Docker: name resolution or the network failed in the daemon, not "
        "on this machine. Check the daemon's network with a diagnosis; on "
        "Colima a restart usually clears a stale resolver."
    ), "sCommand": "vaibify doctor", "sBranch": S_BRANCH_NETWORK}


_T_BASE_IMAGE_MARKERS = (
    "pull access denied", "manifest unknown", "not found: manifest",
)


def _fdictDiagnoseBaseImage(sLower, listDecisive, sStderrTail, dictRuntime):
    """The base image could not be pulled from its registry."""
    if not any(sMarker in sLower for sMarker in _T_BASE_IMAGE_MARKERS):
        return None
    return {"sHint": (
        "The base image the build starts from could not be pulled. Check "
        "the baseImage in vaibify.yml and that this machine can reach the "
        "registry."
    ), "sCommand": "", "sBranch": S_BRANCH_BASE_IMAGE_UNAVAILABLE}


# Judged in this order; the first that recognises the output answers.
_T_BUILD_DIAGNOSES = (
    _fdictDiagnoseDiskFull, _fdictDiagnoseOutOfMemory, _fdictDiagnoseBuildKit,
    _fdictDiagnoseArchive, _fdictDiagnoseRateLimit, _fdictDiagnoseToolchain,
    _fdictDiagnoseSystemPackage, _fdictDiagnosePythonPackage,
    _fdictDiagnoseSourceBuild, _fdictDiagnoseNetwork, _fdictDiagnoseBaseImage,
)


def fdictExplainBuildFailure(sProjectName, sRawError, sStderrTail):
    """Return ``{sMessage, bOfferDiagnosis}`` for a failed image build.

    Leads with the translated cause when the output is recognised,
    otherwise with the decisive lines of the output itself; the bare
    "Docker command failed (exit 1): docker buildx build ..." that used
    to be the whole message names the command and never the reason.
    ``bOfferDiagnosis`` is the classifier's word on whether this host's
    checks can find the cause, so the page never decides it.
    """
    listDecisive = flistDecisiveBuildLines(sStderrTail, 3)
    sEvidence = " | ".join(listDecisive) or " ".join(
        (sRawError or "").split())[:240]
    dictDiagnosis = fdictDiagnoseBuildFailure(
        sStderrTail, sProjectName, sRawError=sRawError)
    if dictDiagnosis is None:
        return {"sMessage": f"Build of '{sProjectName}' failed: {sEvidence}",
                "bOfferDiagnosis": True}
    sSentence = f"Build of '{sProjectName}' failed. {dictDiagnosis['sHint']}"
    if dictDiagnosis["sCommand"]:
        sSentence += f" Command: {dictDiagnosis['sCommand']}"
    return {"sMessage": f"{sSentence} (Docker said: {sEvidence})",
            "bOfferDiagnosis": dictDiagnosis.get("bOfferDiagnosis", True)}


def fsExplainBuildFailure(sProjectName, sRawError, sStderrTail):
    """Return the sentence a researcher reads for a failed image build."""
    return fdictExplainBuildFailure(
        sProjectName, sRawError, sStderrTail)["sMessage"]


# ---------------------------------------------------------------------
# One build outcome, read by every surface.
# ---------------------------------------------------------------------

S_OUTCOME_TRY_AGAIN_LATER = "try-again-later"
S_OUTCOME_FIX_THE_FILE = "fix-the-file"
S_OUTCOME_FIX_THIS_COMPUTER = "fix-this-computer"
S_OUTCOME_UPDATE_VAIBIFY = "update-vaibify"
S_OUTCOME_DIAGNOSE = "diagnose"

# What the researcher can do about each recognised cause. An
# unrecognised one is always "diagnose": nothing here knows better.
_DICT_BRANCH_OUTCOME_KIND = {
    S_BRANCH_ARCHIVE_UNAVAILABLE: S_OUTCOME_TRY_AGAIN_LATER,
    S_BRANCH_REGISTRY_RATE_LIMIT: S_OUTCOME_TRY_AGAIN_LATER,
    S_BRANCH_SYSTEM_PACKAGE_UNKNOWN: S_OUTCOME_FIX_THE_FILE,
    S_BRANCH_PYTHON_PACKAGE_UNKNOWN: S_OUTCOME_FIX_THE_FILE,
    S_BRANCH_PYTHON_PACKAGE_BUILD: S_OUTCOME_FIX_THE_FILE,
    S_BRANCH_DISK_FULL: S_OUTCOME_FIX_THIS_COMPUTER,
    S_BRANCH_OUT_OF_MEMORY: S_OUTCOME_FIX_THIS_COMPUTER,
    S_BRANCH_BUILDX_MISSING: S_OUTCOME_FIX_THIS_COMPUTER,
    S_BRANCH_TOOLCHAIN: S_OUTCOME_UPDATE_VAIBIFY,
    S_BRANCH_ARCHIVE_FILE_MISSING: S_OUTCOME_UPDATE_VAIBIFY,
    S_BRANCH_NETWORK: S_OUTCOME_DIAGNOSE,
    S_BRANCH_BASE_IMAGE_UNAVAILABLE: S_OUTCOME_DIAGNOSE,
}

# One plain sentence per cause; ``{noun}`` is "rebuild" when an earlier
# image exists and "build" otherwise.
_DICT_BRANCH_HEADLINE = {
    S_BRANCH_SYSTEM_PACKAGE_UNKNOWN: (
        "The {noun} stopped because vaibify.yml names a system package "
        "Ubuntu doesn't have."),
    S_BRANCH_PYTHON_PACKAGE_BUILD: (
        "The {noun} stopped because a Python package in vaibify.yml could "
        "not be compiled on this platform."),
    S_BRANCH_DISK_FULL: (
        "The {noun} stopped because Docker ran out of disk space."),
    S_BRANCH_OUT_OF_MEMORY: (
        "The {noun} stopped because Docker ran out of memory."),
    S_BRANCH_BUILDX_MISSING: (
        "This {noun} needs Docker's buildx plugin, which this computer "
        "doesn't have."),
    S_BRANCH_TOOLCHAIN: (
        "The {noun} stopped while installing vaibify's own pinned "
        "compilers. This is vaibify's problem, not your project's."),
    S_BRANCH_ARCHIVE_FILE_MISSING: (
        "The {noun} stopped because Ubuntu's package archive no longer has "
        "a file the build asked for."),
    S_BRANCH_REGISTRY_RATE_LIMIT: (
        "The {noun} stopped because Docker Hub has limited how many images "
        "this computer may download for now."),
    S_BRANCH_NETWORK: (
        "The {noun} stopped because Docker couldn't download what it "
        "needed."),
    S_BRANCH_BASE_IMAGE_UNAVAILABLE: (
        "The {noun} stopped because the base image in vaibify.yml couldn't "
        "be downloaded."),
}

_S_UNRECOGNISED_HEADLINE = (
    "The {noun} stopped for a reason vaibify doesn't recognize.")

_S_UPDATE_VAIBIFY_ACTION = (
    "Update vaibify, then try again. If it still fails, report it with "
    "the details below.")


def _fsHeadlineForDiagnosis(dictDiagnosis, sNoun):
    """Return the one plain sentence for a recognised cause, or the fallback."""
    sBranch = dictDiagnosis.get("sBranch", "")
    if sBranch == S_BRANCH_ARCHIVE_UNAVAILABLE:
        sHost = dictDiagnosis.get("sHost", "")
        sServer = (
            "Ubuntu's package server" if sHost.endswith(".ubuntu.com")
            or sHost == "ubuntu.com" else f"the package server at {sHost}")
        return (f"The {sNoun} stopped because {sServer} was temporarily "
                "unavailable.")
    if sBranch == S_BRANCH_PYTHON_PACKAGE_UNKNOWN:
        sName = dictDiagnosis.get("sRequirement", "")
        sWhat = f"'{sName}'" if sName else "a package"
        return (f"The {sNoun} stopped because PyPI has no {sWhat} matching "
                "vaibify.yml.")
    return _DICT_BRANCH_HEADLINE.get(
        sBranch, _S_UNRECOGNISED_HEADLINE).format(noun=sNoun)


def _ftNextAction(sKind, dictDiagnosis, sProjectName):
    """Return ``(sNextAction, sCommand)``: the primary offer and its CLI form."""
    if sKind == S_OUTCOME_TRY_AGAIN_LATER:
        return "Try again", f"vaibify build --project {sProjectName}"
    if sKind == S_OUTCOME_FIX_THE_FILE:
        return "Fix vaibify.yml, then try again.", ""
    if sKind == S_OUTCOME_UPDATE_VAIBIFY:
        return _S_UPDATE_VAIBIFY_ACTION, "pip install --upgrade vaibify"
    if sKind == S_OUTCOME_FIX_THIS_COMPUTER:
        return _fsFixThisComputerAction(dictDiagnosis), dictDiagnosis.get(
            "sCommand", "")
    return "Run a diagnosis", "vaibify doctor"


def _fsFixThisComputerAction(dictDiagnosis):
    """Name the fix on this computer that the cause calls for."""
    sBranch = dictDiagnosis.get("sBranch", "")
    if sBranch == S_BRANCH_BUILDX_MISSING:
        return "Install Docker's buildx plugin, then try again."
    if sBranch == S_BRANCH_OUT_OF_MEMORY:
        return "Give Docker more memory, then try again."
    return "Free space for Docker, then try again."


def fsDescribeBuildFailureSafety(dictFacts):
    """Say what a failed build left safe, from facts measured after it.

    Three facts, each True, False or None: whether the container is
    running, whether the project's previous image is still here, and
    whether the workspace volume is. A fact nobody could measure makes
    the line claim nothing at all, and "your files are untouched" is
    said only when the volume was found.
    """
    dictFacts = dictFacts or {}
    bRunning, bImage, bVolume = (dictFacts.get(sKey) for sKey in (
        "bContainerRunning", "bPreviousImagePresent",
        "bWorkspaceVolumePresent"))
    if None in (bRunning, bImage, bVolume):
        return "vaibify could not check the container after the failure."
    if not bImage:
        sFiles = "Your files are untouched. " if bVolume else ""
        return sFiles + "There is no earlier image to fall back on yet."
    if bRunning:
        return ("Nothing changed: your container is still running on its "
                "previous image" + (
                    ", and your files are untouched." if bVolume else "."))
    sKept = ("Your files are untouched and your previous image is "
             "unchanged." if bVolume else "Your previous image is unchanged.")
    return sKept + " Start the container to keep working on it."


def _fdictDiagnoseRaisedBuildError(error, sStderrTail, sProjectName):
    """Return the diagnosis for a refusal vaibify raised itself, or Docker's."""
    from .buildKitRequirement import BuildKitRequiredError
    if isinstance(error, BuildKitRequiredError):
        return {"sHint": str(error), "sCommand": "vaibify setup-docker",
                "sBranch": S_BRANCH_BUILDX_MISSING}
    return fdictDiagnoseBuildFailure(
        sStderrTail, sProjectName, sRawError=str(error)) or {}


def fdictDescribeBuildOutcome(
    sProjectName, error, sStderrTail, dictFacts, sAttemptedIso, sFinishedIso,
):
    """Return the one description of a failed build every surface renders.

    ``sKind`` says what the researcher can do about it, ``sHeadline``
    says what happened in one plain sentence, ``sSafety`` what is safe
    (built from measured facts, never fixed text), ``sNextAction`` and
    ``sCommand`` the primary offer and its command-line form, and
    ``sDetails`` the full explanation with Docker's own words. The
    dashboard's failure card and ``vaibify build`` both print this, so
    the two can never describe one failure differently.
    """
    dictDiagnosis = _fdictDiagnoseRaisedBuildError(
        error, sStderrTail, sProjectName)
    sKind = _DICT_BRANCH_OUTCOME_KIND.get(
        dictDiagnosis.get("sBranch", ""), S_OUTCOME_DIAGNOSE)
    sNoun = "rebuild" if (dictFacts or {}).get(
        "bPreviousImagePresent") else "build"
    dictExplanation = fdictExplainBuildFailure(
        sProjectName, str(error), sStderrTail)
    sNextAction, sCommand = _ftNextAction(sKind, dictDiagnosis, sProjectName)
    return {
        "sKind": sKind,
        "sHeadline": _fsHeadlineForDiagnosis(dictDiagnosis, sNoun),
        "sSafety": fsDescribeBuildFailureSafety(dictFacts),
        "sNextAction": sNextAction, "sCommand": sCommand,
        "sDetails": _fsOutcomeDetails(error, dictExplanation),
        "bOfferDiagnosis": dictExplanation["bOfferDiagnosis"],
        "sAttemptedIso": sAttemptedIso or "", "sFinishedIso": sFinishedIso or "",
        # The server that failed, for the card's "Check whether it's
        # back", and the project it is asked for.
        "sHost": dictDiagnosis.get("sHost", ""), "sProjectName": sProjectName,
    }


def _fsOutcomeDetails(error, dictExplanation):
    """Return the full explanation: vaibify's own refusal, or the build's."""
    from .buildKitRequirement import BuildKitRequiredError
    if isinstance(error, BuildKitRequiredError):
        return str(error)
    return dictExplanation["sMessage"]
