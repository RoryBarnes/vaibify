"""Tier 3 environment manifest capture for the PROOF L3 envelope.

Captures the container image digest, host-binary hashes, and system
tool versions whose output bytes can affect bit-level reproducibility.
The resulting JSON document is written to
``<sProjectRepo>/.vaibify/environment.json`` and joins
``MANIFEST.sha256`` (Tier 1) and ``requirements.lock`` (Tier 2) to
form the PROOF L3 verification envelope.
"""

import json
import platform
import posixpath
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from vaibify.config.mutationAdmission import fnReRaiseControlPlaneRefusal
from vaibify.docker.execLane import LIST_HUB_PYTHON_ARGV
from vaibify.reproducibility.repoFiles import (
    ffilesEnsureRepoFiles,
    fsRepoRootOf,
)


__all__ = [
    "EnvironmentImageUnresolvedError",
    "fbBinaryCaptured",
    "fbEnvironmentDigestPinned",
    "fbImageDigestPullable",
    "fdictCaptureContainerImageDigest",
    "fdictCaptureHostBinaryHashes",
    "fdictCaptureLiveImageIdentity",
    "fdictCaptureBuiltImageIdentity",
    "fbImageExistsLocally",
    "S_ARCHIVE_LINEAGE_KEY",
    "S_SUPERSEDED_ARCHIVE_KEY",
    "fdictArchiveLineageOf",
    "fdictCarryImageArchiveForward",
    "fsReadImageRecipeLabel",
    "fsResolveEnvironmentImageId",
    "fsReadContainerConfigurationLabel",
    "fsReadImageToolchainEpoch",
    "fdictCaptureSingleBinary",
    "fdictCaptureSystemTools",
    "fdictReadEnvironmentJson",
    "fiCaptureSourceDateEpoch",
    "fiRecordedSourceDateEpoch",
    "fbEnvironmentPayloadMatches",
    "fnWriteEnvironmentJson",
]


_SCHEMA_VERSION = "1"

# The record a promotion replaced. A NOTE, never an input: no gate
# reads it, and `flistDescribeArchiveMismatch` never consults it. It
# exists so a researcher can still see the identifiers of the deposit
# their permanent one superseded.
S_SUPERSEDED_ARCHIVE_KEY = "dictSupersededImageArchive"

# Which Zenodo record the environment was last archived under, kept when
# the image changes and the record stops covering the envelope. Also a
# NOTE: no gate reads it. The next deposit of a new image is made a new
# VERSION of that record, so an environment's images stay one lineage
# on Zenodo instead of a string of unrelated records.
S_ARCHIVE_LINEAGE_KEY = "dictImageArchiveLineage"
_T_LINEAGE_FIELDS = ("sVersionDoi", "sConceptDoi", "sZenodoService")
_OS_RELEASE_PATH = "/etc/os-release"
_DOCKER_INSTALL_HINT = (
    "docker executable not found on PATH. Install Docker Desktop, "
    "Colima, or another Docker-compatible runtime."
)


# ------------------------------------------------------------------
# Container image digest
# ------------------------------------------------------------------


def fdictCaptureContainerImageDigest(sContainerName):
    """Return the image digest and architecture for a running container.

    A container has no ``RepoDigests`` field of its own, so the
    capture resolves the container's image ID first (``{{.Image}}``)
    and then reads the *image's* ``RepoDigests``. A locally built
    image has no registry digest; its image ID — itself a sha256
    content digest — is recorded instead, with ``bLocalImageOnly``
    marking the local-only provenance honestly. Nothing is ever
    fabricated: when neither form is available the digest is None.

    ``sArchitecture`` is read from the image rather than derived from
    the digest, because a **manifest list** digest spans several
    platforms and pins none of them — so a matching digest does not
    imply a matching platform, and the environment archive's gate
    compares both.

    The image pinned is the agent-free ENVIRONMENT the container's
    image stands on (``fsResolveEnvironmentImageId``), never the coding
    agents stacked above it: they help write the code and compute no
    result, so a reproduction must not need them. Their names ride as
    ``listAgentOverlays``. An environment that cannot be vouched for
    pins nothing, with ``sUnpinnedReason`` saying why.
    """
    _fnEnsureDockerAvailable()
    sRunningImageId = _fsInspectFormatValue(sContainerName, "{{.Image}}")
    try:
        sImageId = fsResolveEnvironmentImageId(sRunningImageId)
    except EnvironmentImageUnresolvedError as errorUnresolved:
        return {
            "sContainerName": sContainerName, "sImageDigest": None,
            "bLocalImageOnly": False, "sArchitecture": "",
            "sUnpinnedReason": str(errorUnresolved),
        }
    sRepoDigest = None
    if sImageId:
        sRepoDigest = _fsParseRepoDigests(
            _fsInspectFormatValue(sImageId, "{{.RepoDigests}}"),
        )
    dictEntry = _fdictBuildImageDigestEntry(
        sContainerName, sImageId, sRepoDigest,
    )
    dictEntry["sArchitecture"] = fsReadImageArchitecture(sImageId)
    listAgentOverlays = _flistOverlaysAbove(sImageId, sRunningImageId)
    if listAgentOverlays:
        dictEntry["listAgentOverlays"] = listAgentOverlays
    return dictEntry


class EnvironmentImageUnresolvedError(Exception):
    """An image names an agent-free environment the daemon cannot vouch for."""


def fsResolveEnvironmentImageId(sImageId):
    """Return the ID of the agent-free image ``sImageId`` stands on.

    An image vaibify stacked coding agents onto names the agent-free
    stage below them in ``S_ENVIRONMENT_IMAGE_LABEL``; every other
    image IS its own environment and answers with its own ID. A value
    not shaped like an image ID is no claim at all -- a nil label map
    renders as ``<no value>`` -- so it reads as absent.

    A well-formed value is still only a claim until the daemon
    confirms it: the named image must be held here, and its layers
    must be a prefix of this image's, which is what "stacked on"
    means. Either failing RAISES, because answering with the running
    image instead would pin -- and publish -- the agents' image while
    every record said it had not.
    """
    from vaibify.reproducibility.dockerfileComposer import (
        S_ENVIRONMENT_IMAGE_LABEL,
    )
    if not sImageId:
        return sImageId
    sNamed = _fsInspectFormatValue(
        sImageId,
        '{{index .Config.Labels "' + S_ENVIRONMENT_IMAGE_LABEL + '"}}',
    ).strip()
    if not _fbIsImageIdDigest(sNamed) or sNamed == sImageId:
        return sImageId
    try:
        listEnvironmentLayers = _flistReadImageLayers(sNamed)
    except subprocess.CalledProcessError as errorInspect:
        raise EnvironmentImageUnresolvedError(
            f"the image this container runs was built on the agent-free "
            f"environment image {sNamed}, which this Docker no longer "
            "holds, so there is no environment to pin. Rebuild the "
            "project image and restart the container."
        ) from errorInspect
    listOwnLayers = _flistReadImageLayers(sImageId)
    if listOwnLayers[:len(listEnvironmentLayers)] != listEnvironmentLayers:
        raise EnvironmentImageUnresolvedError(
            f"the image this container runs names {sNamed} as the "
            "agent-free environment it was built on, but it is not built "
            "on that image. Rebuild the project image and restart the "
            "container."
        )
    return sNamed


def _flistReadImageLayers(sImageReference):
    """Return an image's layer diff IDs, bottom first."""
    return json.loads(_fsInspectFormatValue(
        sImageReference, "{{json .RootFS.Layers}}",
    ) or "[]")


def _flistOverlaysAbove(sEnvironmentImageId, sRunningImageId):
    """Return the coding agents the running image holds above its environment.

    Names only, read from the two images' own overlays labels, and
    agents only -- a prerequisite such as Node.js rides above the
    environment too but is no agent; the versions the researcher
    actually used are captured separately, in the AI provenance stamp.
    Empty when the two are one image or either label is unreadable -- a
    list that cannot be read is not evidence of no agents, so nothing is
    recorded rather than "none".
    """
    from vaibify.docker.imageBuilder import T_AGENT_OVERLAY_NAMES
    if not sRunningImageId or sRunningImageId == sEnvironmentImageId:
        return []
    listRunning = _flistReadOverlaysLabel(sRunningImageId)
    listEnvironment = _flistReadOverlaysLabel(sEnvironmentImageId)
    return [
        s for s in listRunning
        if s not in listEnvironment and s in T_AGENT_OVERLAY_NAMES
    ]


def _flistReadOverlaysLabel(sImageReference):
    """Return one image's overlays label as a list, or ``[]``."""
    from vaibify.reproducibility.dockerfileComposer import (
        S_OVERLAYS_IMAGE_LABEL,
    )
    try:
        sValue = _fsInspectFormatValue(
            sImageReference,
            '{{index .Config.Labels "' + S_OVERLAYS_IMAGE_LABEL + '"}}',
        ).strip()
    except subprocess.CalledProcessError:
        return []
    if sValue == "<no value>":
        return []
    return [s for s in sValue.split(",") if s]


def fsReadImageArchitecture(sImageReference):
    """Return the platform an IMAGE was built for, or ``''``.

    Empty means the image is not in the local store or the daemon is
    unreachable — "nothing determined", which downstream reads as
    UNCHECKED and never as a mismatch.
    """
    if not sImageReference:
        return ""
    try:
        _fnEnsureDockerAvailable()
        return _fsRunCheckedCommand([
            "docker", "image", "inspect", "--format",
            "{{.Architecture}}", sImageReference,
        ]).strip()
    except Exception:  # noqa: BLE001 — unreadable reads as undetermined
        return ""


def fbImageExistsLocally(sImageReference):
    """Return True/False/None for "the daemon still holds this image".

    ``None`` means nobody could look — no reference, no docker, or an
    unreachable daemon. The caller must not read that as absence: the
    row state it feeds says the archiving opportunity is GONE, which
    needs positive evidence, and an unreachable daemon is evidence of
    nothing.
    """
    if not sImageReference:
        return None
    try:
        _fnEnsureDockerAvailable()
    except FileNotFoundError:
        return None
    try:
        _fsRunCheckedCommand(
            ["docker", "image", "inspect", "--format", "{{.Id}}",
             sImageReference],
        )
    except subprocess.CalledProcessError:
        return False
    except (OSError, subprocess.TimeoutExpired):
        return None
    return True


def _fsInspectFormatValue(sTarget, sFormat):
    """Run ``docker inspect --format sFormat sTarget``; return stdout."""
    return _fsRunCheckedCommand(
        ["docker", "inspect", "--format", sFormat, sTarget],
    )


def fsReadContainerName(sContainerReference):
    """Return a container's own name (no leading slash) for an ID or name."""
    return _fsInspectFormatValue(
        sContainerReference, "{{.Name}}",
    ).strip().lstrip("/")


def fdictCaptureLiveImageIdentity(sContainerName):
    """Return both identities of the image a container is running NOW.

    ``sImageDigest`` is the same preferred form the envelope capture
    records (registry digest when one exists, else the image ID);
    ``sImageId`` is the raw content ID unconditionally. Both travel
    because the envelope may have pinned either form: an image pushed
    to a registry between the envelope capture and this call gains a
    registry digest without changing, and a comparison holding only
    the preferred form would flag that as a rebuild.

    One capture at connect is truth for the whole session — a
    container's image cannot change while it runs; a rebuild creates a
    fresh container, which arrives through a fresh connect.

    When the running image stands on an agent-free environment image,
    that image's two identities travel too, as
    ``sEnvironmentImageDigest`` / ``sEnvironmentImageId``: the envelope
    pins the environment, so the comparison must be able to see it.
    An environment that cannot be vouched for is simply left out,
    which the comparison reads as "not this container's environment".
    """
    _fnEnsureDockerAvailable()
    sImageId = _fsInspectFormatValue(sContainerName, "{{.Image}}")
    dictIdentity = _fdictImageIdentityForId(sContainerName, sImageId)
    try:
        sEnvironmentId = fsResolveEnvironmentImageId(sImageId)
    except EnvironmentImageUnresolvedError:
        sEnvironmentId = ""
    if sEnvironmentId and sEnvironmentId != sImageId:
        dictEnvironment = _fdictImageIdentityForId(
            sContainerName, sEnvironmentId,
        )
        dictIdentity["sEnvironmentImageDigest"] = dictEnvironment["sImageDigest"]
        dictIdentity["sEnvironmentImageId"] = dictEnvironment["sImageId"]
    return dictIdentity


def _fdictImageIdentityForId(sContainerName, sImageId):
    """Return ``{sImageDigest, sImageId}`` for one image ID."""
    sRepoDigest = None
    if sImageId:
        sRepoDigest = _fsParseRepoDigests(
            _fsInspectFormatValue(sImageId, "{{.RepoDigests}}"),
        )
    dictEntry = _fdictBuildImageDigestEntry(
        sContainerName, sImageId, sRepoDigest,
    )
    return {
        "sImageDigest": dictEntry.get("sImageDigest") or "",
        "sImageId": sImageId or "",
    }


def fdictCaptureBuiltImageIdentity(sImageReference):
    """Return both identities of an IMAGE, by tag, ID, or digest.

    The sibling above asks a CONTAINER which image it runs; this asks
    the image store directly, which is what a just-finished ``vaibify
    build`` has and a container it has not started yet does not.

    A freshly built image has no ``RepoDigests`` until it is pushed, so
    ``sImageDigest`` falls back to the content ID — the same preferred
    form the envelope capture records. Every failure degrades to empty
    strings rather than raising: this feeds a WARNING, and a warning
    that can abort a successful build is worse than the drift it
    reports.
    """
    try:
        _fnEnsureDockerAvailable()
        sImageId = _fsInspectFormatValue(sImageReference, "{{.Id}}")
        sRepoDigest = _fsParseRepoDigests(
            _fsInspectFormatValue(sImageReference, "{{.RepoDigests}}"),
        ) if sImageId else None
    except Exception:  # noqa: BLE001 — unreadable reads as undetermined
        return {"sImageDigest": "", "sImageId": ""}
    return {
        "sImageDigest": sRepoDigest or sImageId or "",
        "sImageId": sImageId or "",
    }


def fsReadImageToolchainEpoch(sImageReference):
    """Return the archive snapshot date an IMAGE was built from, or ''.

    Read off the image, never off whatever Dockerfile is installed on
    this host: the two answer different questions, and the installed
    recipe describes the image vaibify would build TODAY rather than
    the one the researcher is running. Empty means the image predates
    the label or could not be inspected -- "nothing determined", which
    the dashboard renders as unknown and never as an epoch.
    """
    from vaibify.reproducibility.dockerfileComposer import (
        S_TOOLCHAIN_EPOCH_IMAGE_LABEL,
    )
    if not sImageReference:
        return ""
    try:
        _fnEnsureDockerAvailable()
        sValue = _fsRunCheckedCommand([
            "docker", "image", "inspect", "--format",
            '{{index .Config.Labels "' + S_TOOLCHAIN_EPOCH_IMAGE_LABEL
            + '"}}',
            sImageReference,
        ])
    except Exception:  # noqa: BLE001 — unreadable reads as undetermined
        return ""
    sStripped = (sValue or "").strip()
    # A nil label map renders as "<no value>"; anything that is not an
    # eight-digit date is an absent label, not evidence of one.
    if len(sStripped) != 8 or not sStripped.isdigit():
        return ""
    return sStripped


def fsReadImageRecipeLabel(sImageReference):
    """Return the recipe fingerprint an IMAGE carries, or ''.

    ``sImageReference`` may be a registry digest, an image ID, or a
    tag — whatever the envelope pins; ``docker image inspect`` accepts
    all three against the local store. Empty means the image predates
    fingerprint labelling, is not in the local store, or the daemon is
    unreachable — every one of which reads as "nothing determined"
    downstream, never as a mismatch.
    """
    from vaibify.reproducibility.dockerfileComposer import (
        S_RECIPE_IMAGE_LABEL,
    )
    return _fsReadHexLabel(
        ["image", "inspect"], sImageReference, S_RECIPE_IMAGE_LABEL,
    )


def fsReadContainerConfigurationLabel(sContainerReference):
    """Return the configuration fingerprint a CONTAINER carries, or ''.

    Read off the container rather than its image because that is what
    the caller holds, and Docker merges an image's labels into the
    container's own ``Config.Labels`` — so this answers for the image
    the container is actually running, not for whatever tag of the same
    name exists now. That distinction is the point: a researcher who
    rebuilt but has not restarted must be told their RUNNING container
    still predates the edit.

    Empty means the container predates configuration labelling, does
    not exist, or the daemon is unreachable — each of which reads as
    "nothing determined" downstream, never as drift.
    """
    from vaibify.config.configurationFingerprint import (
        S_CONFIGURATION_IMAGE_LABEL,
    )
    return _fsReadHexLabel(
        ["inspect"], sContainerReference, S_CONFIGURATION_IMAGE_LABEL,
    )


def _fsReadHexLabel(listInspectVerb, sReference, sLabelName):
    """Return one SHA-256-shaped label off a docker object, or ''."""
    try:
        _fnEnsureDockerAvailable()
        sValue = _fsRunCheckedCommand(
            ["docker"] + list(listInspectVerb) + [
                "--format",
                '{{index .Config.Labels "' + sLabelName + '"}}',
                sReference,
            ],
        )
    except Exception:  # noqa: BLE001 — unreadable reads as undetermined
        return ""
    sStripped = (sValue or "").strip()
    # A nil label map renders as "<no value>"; anything that is not a
    # hex digest is an absent label, not evidence of one.
    if len(sStripped) != 64 or any(
        sCharacter not in "0123456789abcdef" for sCharacter in sStripped
    ):
        return ""
    return sStripped


def _fdictBuildImageDigestEntry(sContainerName, sImageId, sRepoDigest):
    """Assemble the digest entry, preferring the registry digest."""
    if sRepoDigest:
        return {
            "sContainerName": sContainerName,
            "sImageDigest": sRepoDigest,
            "bLocalImageOnly": False,
        }
    bImageIdUsable = _fbIsImageIdDigest(sImageId)
    return {
        "sContainerName": sContainerName,
        "sImageDigest": sImageId if bImageIdUsable else None,
        "bLocalImageOnly": bImageIdUsable,
    }


def _fbIsImageIdDigest(sImageId):
    """Return True iff sImageId is a ``sha256:<64 hex>`` content digest."""
    if not sImageId or not sImageId.startswith("sha256:"):
        return False
    sHexPart = sImageId[len("sha256:"):]
    return len(sHexPart) == 64 and all(
        sCharacter in "0123456789abcdef" for sCharacter in sHexPart
    )


def fdictCarryImageArchiveForward(dictPrevious, dictFresh):
    """Return ``dictFresh`` carrying the previous deposit record, or not.

    The envelope is regenerated automatically whenever a workflow
    crosses Level 1, and that rebuilds ``dictContainer`` from a fresh
    capture. Without this the deposit record -- written once, at the
    one moment vaibify held the bytes -- would be destroyed by the
    next ordinary regeneration.

    The record is carried only when the fresh capture agrees with the
    previous one on BOTH the digest and the architecture. Digest alone
    is not enough: a manifest-list digest spans several platforms, so
    the same digest can name a different build, and carrying the
    record across that boundary would claim a deposit covers an image
    nobody deposited. When they disagree the record is dropped, which
    is correct -- the archive still exists on Zenodo and still covers
    the image it names, but it no longer covers THIS envelope, and the
    Level 3 row says so.

    The superseded note -- the record a promotion replaced -- rides
    under the SAME condition. It is a note and never an input, but a
    note that evaporates at the next ordinary regeneration is worse
    than none: a researcher who promoted an archive would find the
    sandbox identifiers simply gone, with nothing saying they ever
    existed. When the capture disagrees both are dropped together;
    neither describes this envelope any more.
    """
    for sField in ("sImageDigest", "sArchitecture"):
        sPrevious = str((dictPrevious or {}).get(sField) or "")
        if not sPrevious or sPrevious != str(dictFresh.get(sField) or ""):
            return _fdictWithArchiveLineage(dictPrevious, dictFresh)
    dictCarried = dict(dictFresh)
    for sKey in (
        "dictImageArchive", S_SUPERSEDED_ARCHIVE_KEY, S_ARCHIVE_LINEAGE_KEY,
    ):
        dictRecord = (dictPrevious or {}).get(sKey)
        if isinstance(dictRecord, dict):
            dictCarried[sKey] = dictRecord
    return dictCarried if dictCarried != dict(dictFresh) else dictFresh


def _fdictWithArchiveLineage(dictPrevious, dictFresh):
    """Return ``dictFresh`` noting the record the previous image was archived under.

    The record itself is dropped -- it covers the old image, not this
    one -- but which Zenodo record it was is what lets the next deposit
    continue that record's versions. A previous envelope with no record
    of its own passes its lineage note on unchanged.
    """
    dictLineage = fdictArchiveLineageOf(dictPrevious)
    if not dictLineage:
        return dictFresh
    dictNoted = dict(dictFresh)
    dictNoted[S_ARCHIVE_LINEAGE_KEY] = dictLineage
    return dictNoted


def fdictArchiveLineageOf(dictContainer):
    """Return ``{sVersionDoi, sConceptDoi, sZenodoService}`` or ``{}``.

    The container block's own deposit record when it has one, else the
    lineage note it already carries; empty when neither names a
    version DOI.
    """
    dictContainer = dictContainer or {}
    for sKey in ("dictImageArchive", S_ARCHIVE_LINEAGE_KEY):
        dictRecord = dictContainer.get(sKey)
        if isinstance(dictRecord, dict) and dictRecord.get("sVersionDoi"):
            return {
                sField: str(dictRecord.get(sField) or "")
                for sField in _T_LINEAGE_FIELDS
            }
    return {}


def _fnEnsureDockerAvailable():
    """Raise FileNotFoundError with install hint if docker is absent."""
    if shutil.which("docker") is None:
        raise FileNotFoundError(_DOCKER_INSTALL_HINT)


def _fsRunCheckedCommand(saCommand):
    """Run a subprocess command and return stripped stdout or raise.

    A 30-second timeout prevents a hung docker daemon from blocking
    the snapshot indefinitely while still tolerating cold starts of
    Colima or Docker Desktop where ``docker inspect`` can take 3-8
    seconds before the VM is fully responsive;
    ``subprocess.TimeoutExpired`` is propagated so the caller (and
    ultimately the user) sees a clear actionable error rather than a
    silent hang.
    """
    processResult = subprocess.run(
        saCommand, capture_output=True, text=True, timeout=30.0,
        encoding="utf-8",
    )
    if processResult.returncode != 0:
        raise subprocess.CalledProcessError(
            processResult.returncode,
            saCommand,
            output=processResult.stdout,
            stderr=processResult.stderr,
        )
    return processResult.stdout.strip()


def _fsParseRepoDigests(sRawOutput):
    """Extract the first ``image@sha256:...`` from docker's output."""
    sStripped = sRawOutput.strip().strip("[]").strip()
    if not sStripped:
        return None
    sFirst = sStripped.split()[0]
    if "@sha256:" not in sFirst:
        return None
    return sFirst


# ------------------------------------------------------------------
# Host binary hashes
# ------------------------------------------------------------------


def fdictCaptureHostBinaryHashes(filesRepo, listBinaryPaths=None):
    """Hash each declared binary and capture its --version output.

    Hashing and version capture run through the repo-file adapter so
    a container-rooted repo records the *container's* binaries — a
    host-side hash of a container path would silently capture the
    wrong (or no) file. The legacy single-argument call form
    ``fdictCaptureHostBinaryHashes(listBinaryPaths)`` maps to a host
    adapter so host-side callers keep their semantics.
    """
    if listBinaryPaths is None and isinstance(filesRepo, (list, tuple)):
        filesRepo, listBinaryPaths = None, filesRepo
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    dictHashes = filesRepo.fdictHashAbsolutePaths(list(listBinaryPaths))
    listBinaries = []
    for sPath in listBinaryPaths:
        listBinaries.append(_fdictBuildBinaryEntry(
            filesRepo, sPath, dictHashes.get(sPath),
        ))
    return {"listBinaries": listBinaries}


def fdictCaptureSingleBinary(filesRepo, sBinaryPath=None):
    """Return the hash and version metadata for one binary path.

    The legacy single-argument form
    ``fdictCaptureSingleBinary(sBinaryPath)`` maps to a host adapter.
    """
    if sBinaryPath is None and isinstance(filesRepo, str):
        filesRepo, sBinaryPath = None, filesRepo
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    dictHashes = filesRepo.fdictHashAbsolutePaths([sBinaryPath])
    return _fdictBuildBinaryEntry(
        filesRepo, sBinaryPath, dictHashes.get(sBinaryPath),
    )


def _fdictBuildBinaryEntry(filesRepo, sBinaryPath, sSha256):
    """Assemble one binary entry; version capture only when hashable."""
    if not sSha256:
        return {
            "sBinaryPath": sBinaryPath,
            "sSha256": None,
            "sVersion": None,
        }
    return {
        "sBinaryPath": sBinaryPath,
        "sSha256": sSha256,
        "sVersion": _fsExecBinaryVersion(filesRepo, sBinaryPath),
    }


def fbBinaryCaptured(dictEnv, sBinaryPath):
    """Return True iff ``dictEnv`` records ``sBinaryPath`` with a real hash.

    Looks at ``dictHostBinaries.listBinaries`` first (the canonical
    layout written by the L3 envelope) and falls back to the top-level
    ``listBinaries`` shape produced by ``fdictCaptureHostBinaryHashes``
    so callers that pass the raw capture dict still work. An entry
    whose ``sSha256`` is missing or empty does NOT count as captured:
    a null-hash record proves nothing about the binary's identity, so
    the ``binary-not-captured`` blocker stays up until a real hash
    exists.
    """
    if not isinstance(dictEnv, dict) or not sBinaryPath:
        return False
    listBinaries = _flistResolveCapturedBinaries(dictEnv)
    for dictEntry in listBinaries:
        if not isinstance(dictEntry, dict):
            continue
        if dictEntry.get("sBinaryPath") != sBinaryPath:
            continue
        sSha256 = dictEntry.get("sSha256")
        if isinstance(sSha256, str) and sSha256:
            return True
    return False


def _flistResolveCapturedBinaries(dictEnv):
    """Return the ``listBinaries`` list from either supported layout."""
    dictHost = dictEnv.get("dictHostBinaries")
    if isinstance(dictHost, dict):
        listNested = dictHost.get("listBinaries")
        if isinstance(listNested, list):
            return listNested
    listTop = dictEnv.get("listBinaries")
    if isinstance(listTop, list):
        return listTop
    return []


def _fsExecBinaryVersion(filesRepo, sPath):
    """Return the first line of ``<sPath> --version`` or None on failure.

    Runs through the adapter so a container-rooted repo probes the
    container's binary. The adapter's 5-second timeout protects
    against user-supplied binaries that open a TTY-prompt or wait on
    stdin; timeout is a soft failure (returns None) so the SHA-256 is
    still captured by the caller. ``sPath`` that is empty or ``None``
    is rejected up-front so a corrupt config never builds a command
    with a missing first argument.
    """
    if not sPath:
        return None
    iExitCode, sStdout, sStderr = filesRepo.ftRunCommand(
        [sPath, "--version"], 5.0,
    )
    if iExitCode != 0:
        return None
    return _fsFirstLine(sStdout) or _fsFirstLine(sStderr)


def _fsCaptureBinaryVersion(sPath):
    """Host-adapter shim preserving the historical version-probe API."""
    return _fsExecBinaryVersion(ffilesEnsureRepoFiles(None), sPath)


def _fsFirstLine(sText):
    """Return the first non-empty stripped line of ``sText`` or None."""
    if not sText:
        return None
    for sLine in sText.splitlines():
        sStripped = sLine.strip()
        if sStripped:
            return sStripped
    return None


# ------------------------------------------------------------------
# System tools
# ------------------------------------------------------------------


def fiCaptureSourceDateEpoch(filesRepo):
    """Return the repo HEAD commit epoch at capture time, or 0.

    This is the value the pipeline exported as ``SOURCE_DATE_EPOCH``
    and as matplotlib's ``svg.hashsalt`` when it produced the pinned
    artefacts (assuming the usual flow of run, then capture, then
    commit — nothing moves HEAD in between). It must be *recorded*
    here rather than re-derived at reproduction time, because the
    commit that publishes the manifest moves HEAD: an epoch derived
    from HEAD on the reproducing side is guaranteed to differ from
    the one that salted the pinned figures, so every timestamped
    artefact would diverge on exactly the workflows the envelope
    exists to certify.
    """
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    iCode, sOutput, _sError = filesRepo.ftRunCommand(
        [
            "git", "-C", fsRepoRootOf(filesRepo),
            "log", "-1", "--format=%ct", "HEAD",
        ],
        5.0,
    )
    if iCode != 0:
        return 0
    try:
        return int(sOutput.strip())
    except ValueError:
        return 0


def fiRecordedSourceDateEpoch(filesRepo):
    """Return the epoch recorded in environment.json, or 0 when absent."""
    dictPayload = fdictReadEnvironmentJson(filesRepo)
    if not dictPayload:
        return 0
    iEpoch = dictPayload.get("iSourceDateEpoch")
    if isinstance(iEpoch, bool) or not isinstance(iEpoch, int):
        return 0
    return max(iEpoch, 0)


def fdictCaptureSystemTools(filesRepo=None):
    """Capture versions of system tools that affect reproducibility.

    When ``filesRepo`` is a container-rooted adapter, the python, gcc,
    and os-release probes run *inside* the container so the recorded
    values describe the environment that actually produced the
    outputs. Host-rooted adapters (and the legacy no-argument call)
    keep the historical host probes.
    """
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    bContainerRooted = (
        filesRepo.fsLocalRootOrNone() is None
        and bool(getattr(filesRepo, "sRootPath", ""))
    )
    if bContainerRooted:
        return _fdictCaptureContainerSystemTools(filesRepo)
    return {
        "sPython": _fsSinglePythonVersion(),
        "sGcc": _fsCaptureGccVersion(),
        "sLibc": _fsCaptureLibcVersion(),
        "sOsRelease": _fsReadOsRelease(),
    }


def _fdictCaptureContainerSystemTools(filesRepo):
    """Probe python/gcc/os-release through the adapter's command runner."""
    _iCode, sPython, _sErr = filesRepo.ftRunCommand(
        LIST_HUB_PYTHON_ARGV
        + ["-c", "import sys;print(' '.join(sys.version.split()))"],
        5.0,
    )
    iGccCode, sGcc, _sGccErr = filesRepo.ftRunCommand(
        ["gcc", "--version"], 5.0,
    )
    iOsCode, sOsRelease, _sOsErr = filesRepo.ftRunCommand(
        ["cat", _OS_RELEASE_PATH], 5.0,
    )
    return {
        "sPython": _fsFirstLine(sPython),
        "sGcc": _fsFirstLine(sGcc) if iGccCode == 0 else None,
        "sLibc": None,
        "sOsRelease": sOsRelease if iOsCode == 0 else None,
    }


def _fsSinglePythonVersion():
    """Return ``sys.version`` collapsed to a single line."""
    return " ".join(sys.version.split())


def _fsCaptureGccVersion():
    """Return the first line of ``gcc --version`` or None."""
    if shutil.which("gcc") is None:
        return None
    try:
        processResult = subprocess.run(
            ["gcc", "--version"], capture_output=True, text=True,
            timeout=5.0, encoding="utf-8",
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if processResult.returncode != 0:
        return None
    return _fsFirstLine(processResult.stdout)


def _fsCaptureLibcVersion():
    """Return ``platform.libc_ver()`` as ``"name version"`` or None."""
    try:
        tLibc = platform.libc_ver()
    except (OSError, ValueError):
        return None
    sName, sVersion = tLibc[0], tLibc[1]
    if not sName and not sVersion:
        return None
    return f"{sName} {sVersion}".strip()


def _fsReadOsRelease():
    """Return the contents of /etc/os-release or None if unavailable."""
    pathOsRelease = Path(_OS_RELEASE_PATH)
    if not pathOsRelease.is_file():
        return None
    try:
        return pathOsRelease.read_text(encoding="utf-8")
    except OSError:
        return None


# ------------------------------------------------------------------
# Persistence
# ------------------------------------------------------------------


def fnWriteEnvironmentJson(filesRepo, dictEnvironment):
    """Persist the environment manifest under ``<repo>/.vaibify/``.

    The adapter's atomic write (sibling temp file + rename) ensures a
    crash mid-write cannot leave a half-written ``environment.json``
    that downstream parsers would reject.

    A capture that DESCRIBES the same environment does not rewrite the
    file. Every write stamps a fresh ``sTimestamp``, so an unchanged
    capture still produced different bytes -- a new hash, divergence
    from GitHub and Zenodo, a dropped level, and on Zenodo an
    immutable version spent to republish a file whose content nobody
    changed (researcher-reported, 2026-09-09). The timestamp is the
    only field allowed to differ for this comparison, because it is
    the only one that describes the WRITE rather than the environment.
    """
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    dictPayload = _fdictAnnotateEnvironment(dictEnvironment)
    if fbEnvironmentPayloadMatches(
        fdictReadEnvironmentJson(filesRepo), dictPayload,
    ):
        return
    filesRepo.fnWriteJsonAtomic(
        _fsEnvironmentRelativePath(), dictPayload,
    )


def fbEnvironmentPayloadMatches(dictExisting, dictFresh):
    """Return True iff the two describe the same environment.

    ``sTimestamp`` is excluded and nothing else is: the schema version
    is compared, because a file written under an older schema is not
    the same file even when every other field agrees.
    """
    if not isinstance(dictExisting, dict):
        return False
    return {
        sKey: dictValue for sKey, dictValue in dictExisting.items()
        if sKey != "sTimestamp"
    } == {
        sKey: dictValue for sKey, dictValue in dictFresh.items()
        if sKey != "sTimestamp"
    }


def _fsEnvironmentRelativePath():
    """Return the repo-relative path of environment.json."""
    return posixpath.join(".vaibify", "environment.json")


def _fdictAnnotateEnvironment(dictEnvironment):
    """Return a copy of ``dictEnvironment`` with timestamp + schema."""
    dictPayload = dict(dictEnvironment)
    dictPayload["sTimestamp"] = _fsCurrentTimestamp()
    dictPayload["sSchemaVersion"] = _SCHEMA_VERSION
    return dictPayload


def _fsCurrentTimestamp():
    """Return the current UTC time as an ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat()


# ------------------------------------------------------------------
# Digest-form validation (consumed by PROOF L3 readiness gate)
# ------------------------------------------------------------------


def fdictReadEnvironmentJson(filesRepo):
    """Return the parsed ``.vaibify/environment.json`` or ``None``.

    A missing file, malformed JSON, or non-dict top-level all return
    ``None`` so the L3 readiness gate can treat all three as
    "envelope not coherent yet". Callers that need to distinguish
    causes should call this and then re-read the file themselves.
    """
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    sRelPath = _fsEnvironmentRelativePath()
    if not filesRepo.fbIsFile(sRelPath):
        return None
    try:
        dictPayload = json.loads(filesRepo.fsReadText(sRelPath))
    except (OSError, ValueError) as error:
        fnReRaiseControlPlaneRefusal(error)
        return None
    if not isinstance(dictPayload, dict):
        return None
    return dictPayload


def fbEnvironmentDigestPinned(filesRepo):
    """Return True iff environment.json records a sha256 content digest.

    The schema places the digest at either the top-level
    ``sImageDigest`` (legacy layout) or at
    ``dictContainer.sImageDigest`` (the layout the PROOF L3 envelope
    writes). Two forms pin honestly: a registry digest
    (``image@sha256:<hex>``) or a locally built image's ID
    (``sha256:<64 hex>``), which is itself a content digest. A
    floating tag (``image:latest``) fails the check honestly even
    though docker would accept it.
    """
    dictPayload = fdictReadEnvironmentJson(filesRepo)
    if dictPayload is None:
        return False
    sDigest = _fsExtractImageDigest(dictPayload)
    if not sDigest:
        return False
    return "@sha256:" in sDigest or _fbIsImageIdDigest(sDigest)


def fbImageDigestPullable(filesRepo):
    """Return True iff the recorded image digest is pullable on a fresh host.

    ``reproduce.sh``'s first act is ``docker pull`` of the recorded
    reference, which succeeds only for the registry form
    (``repo@sha256:<hex>``). A locally built image records its bare
    image ID (``sha256:<hex>``) — an honest content pin that satisfies
    ``fbEnvironmentDigestPinned`` but exists in no registry, so a
    fresh-host reproduction dies at step one. The verdict is derived
    from the digest's shape (so legacy envelopes without the flag are
    judged too), with the explicit ``bLocalImageOnly: true`` capture
    stamp honored as authoritative. A missing envelope or missing
    digest passes here: those gaps are owned by the
    ``environment-snapshot-missing`` criterion.
    """
    dictPayload = fdictReadEnvironmentJson(filesRepo)
    if dictPayload is None:
        return True
    dictContainer = dictPayload.get("dictContainer")
    if isinstance(dictContainer, dict):
        if dictContainer.get("bLocalImageOnly") is True:
            return False
    sDigest = _fsExtractImageDigest(dictPayload)
    if not sDigest:
        return True
    return not _fbIsImageIdDigest(sDigest)


def fdictCompareEnvelopePin(
    sPinnedDigest, sLiveImageDigest, sLiveImageId,
    sEnvironmentImageDigest="", sEnvironmentImageId="",
):
    """Compare an envelope's pinned image against the live one, as VALUES.

    The leaf both lanes call. The hub's caller reads the pin from a
    repo-files adapter and the live identity out of its own connect-time
    cache; the CLI reads both from the daemon and the container. Neither
    difference belongs in the comparison, and duplicating the comparison
    is how the two surfaces come to disagree about the same image.

    ``bPinnedImageIsLive`` is THREE-state and must stay that way. True
    is the same image; False is a container running an image the
    envelope does not pin, so the published claim does not cover
    current work; ``None`` means nothing was determined -- no pin, or
    no captured identity -- and NO surface may paint a warning from it.

    The pin matches EITHER identity form, because an image pushed to a
    registry after the capture gains a registry digest without
    changing.

    A pin naming the agent-free ENVIRONMENT the live image stands on
    is the ordinary state of a project with coding agents: the answer
    is ``sRelation: "derived"`` with ``bPinnedImageIsLive`` None,
    exactly as for agents stacked on an obtained image -- a note,
    never a warning, and never a claim that the container runs the
    pin.
    """
    dictAnswer = {
        "sPinnedImageDigest": sPinnedDigest,
        "sLiveImageDigest": sLiveImageDigest or sLiveImageId,
    }
    if not sPinnedDigest or not (sLiveImageDigest or sLiveImageId):
        dictAnswer["bPinnedImageIsLive"] = None
        return dictAnswer
    dictAnswer["bPinnedImageIsLive"] = sPinnedDigest in (
        sLiveImageDigest, sLiveImageId,
    )
    if not dictAnswer["bPinnedImageIsLive"] and sPinnedDigest in (
        sEnvironmentImageDigest or None, sEnvironmentImageId or None,
    ):
        dictAnswer["bPinnedImageIsLive"] = None
        dictAnswer["sRelation"] = "derived"
        dictAnswer["sPinnedBaseImageId"] = sEnvironmentImageId
        dictAnswer["sRunningImageId"] = sLiveImageId
    return dictAnswer


def _fsExtractImageDigest(dictPayload):
    """Return the image-digest string from either supported layout."""
    dictContainer = dictPayload.get("dictContainer")
    if isinstance(dictContainer, dict):
        sNested = dictContainer.get("sImageDigest") or ""
        if sNested:
            return sNested
    return dictPayload.get("sImageDigest") or ""
