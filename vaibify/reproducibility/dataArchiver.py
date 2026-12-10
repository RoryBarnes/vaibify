"""Workflow-aware archival of outputs to Zenodo.

After a workflow run, identifies new or changed outputs via the
provenance tracker and uploads them to Zenodo through the client.
Generates archive READMEs, checksums, and structured ZIP files.
"""

import logging
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from vaibify.reproducibility._hashing import fsHashFileSha256
from vaibify.reproducibility.manifestPaths import (
    TUPLE_OUTPUT_KEYS,
    flistStepDeclarationRepoPaths,
    flistStepStandardsRepoPaths,
)
from vaibify.reproducibility.manifestWriter import (
    fbWorkflowArchivesTests,
    flistStepTestFileRepoPaths,
)
from vaibify.reproducibility.provenanceTracker import (
    flistDetectChangedOutputs,
    fnUpdateProvenance,
    fsComputeFileHash,
)
from vaibify.reproducibility.repoFiles import (
    ffilesEnsureRepoFiles,
    fsRepoRootOf,
)
from vaibify.reproducibility.zenodoClient import (
    ZenodoClient,
    ZenodoError,
)

logger = logging.getLogger("vaibify")


# ------------------------------------------------------------------
# Public API
# ------------------------------------------------------------------


def fnArchiveOutputs(config, dictWorkflow, sWorkdir):
    """Identify changed outputs and upload them to Zenodo.

    NOT CALLED: nothing in vaibify (backend, CLI or frontend) calls this,
    nor ``fnUploadToZenodo`` behind it. Kept for now by the maintainer's
    decision. It uploads only changed outputs, so a deposit made with it
    could not reach Level 3; the dashboard's publish builds its file list
    from ``syncDispatcher.flistCollectZenodoArchiveCandidates`` instead.

    Parameters
    ----------
    config : dict
        Project configuration (must contain "sZenodoService" key).
    dictWorkflow : dict
        Parsed project.json with step definitions.
    sWorkdir : str
        Working directory for the workflow.
    """
    dictProvenance = _fdictLoadOrCreateProvenance(sWorkdir)
    listChanged = flistDetectChangedOutputs(dictProvenance, dictWorkflow)
    fdictGenerateReproducibilityEnvelope(
        sWorkdir, dictWorkflow,
        sContainerName=config.get("sContainerName"),
        listHostBinaries=config.get("listHostBinaries"),
    )
    if not listChanged:
        return
    fnUploadToZenodo(config, listChanged)
    fnUpdateProvenance(dictProvenance, dictWorkflow, sWorkdir)
    _fnSaveProvenanceFile(dictProvenance, sWorkdir)


def fdictGenerateReproducibilityEnvelope(filesRepo, dictWorkflow,
                                         sContainerName=None,
                                         listHostBinaries=None):
    """Write the three-tier PROOF Level 3 reproducibility envelope.

    ``filesRepo`` is a project-repo path string (host clone) or a
    repo-file adapter (container). The tiers RUN in dependency order
    and are REPORTED in envelope order: ``requirements.lock`` and
    ``.vaibify/environment.json`` are written first, and
    ``MANIFEST.sha256`` last, because the manifest pins the other two
    and a manifest written before them is stale about its own entries
    the moment it lands.

    Tier 1 writes ``MANIFEST.sha256``
    at the project repo root via ``manifestWriter.fnWriteManifest``.
    Tier 2 writes ``requirements.lock`` via
    ``dependencyPinning.fnGenerateRequirementsLock`` (uv on PATH,
    ``python -m uv``, or pip-tools, in that order); when no generator
    is installed or the project has no dependency input the failure
    is logged here and surfaced as the actionable
    ``dependency-lock-missing`` blocker hint, and the other tiers
    continue. Tier 3 writes
    ``.vaibify/environment.json`` via ``environmentSnapshot`` only when
    ``sContainerName`` is supplied. Each tier's failure is isolated so
    a partial envelope is preferred over no envelope.

    Returns ``{sArtifactPath: {bWritten, sSkipReason}}``. Isolating a
    failure is not the same as hiding it: with only a log to go on,
    the sole caller-visible signal was a readiness flag that stayed
    false, which reads identically to "regeneration is not what fixes
    this gate". The reason travels back with the result so the caller
    can say which tier skipped and why.
    """
    filesRepo = ffilesEnsureRepoFiles(filesRepo)
    # THE MANIFEST IS WRITTEN LAST, and the order is the whole point.
    # It pins the SHA-256 of every canonical file, and two of those
    # files are written by the tiers below it. Written first -- as it
    # was until 2026-09-16 -- it pinned the PREVIOUS bytes of
    # requirements.lock and .vaibify/environment.json, so every
    # regeneration produced a manifest that was already wrong about
    # two of its own entries. Nothing noticed: the manifest row asks
    # only whether every declared path is LISTED. The L3 rerun did
    # notice, on a real project, and reported exactly those two paths
    # as diverged -- a reproduction failure that never happened,
    # unfixable by any button, because regenerating recreated the skew.
    dictLock = _fdictWriteLockTier(filesRepo, sContainerName)
    dictEnvironment = _fdictWriteEnvironmentTier(
        filesRepo, sContainerName, listHostBinaries, dictWorkflow,
    )
    return {
        "MANIFEST.sha256": _fdictWriteManifestTier(
            filesRepo, dictWorkflow, sContainerName,
        ),
        "requirements.lock": dictLock,
        ".vaibify/environment.json": dictEnvironment,
    }


def _fdictTierOutcome(sSkipReason=""):
    """Return one tier's result record; empty reason means written."""
    return {
        "bWritten": not sSkipReason,
        "sSkipReason": sSkipReason,
    }


def _fnLogTierFailure(sMessage, sContainerName):
    """Log a tier failure so the in-container agent can also read it.

    Tagging the record with ``sContainerId`` is what puts it in the
    per-container incident ring; an untagged record is dropped by
    ``HostIncidentHandler`` and reaches the host log only, which the
    agent lane of ``get-host-log-tail`` deliberately withholds. So an
    untagged warning here was, from the agent's side, no signal at
    all -- a failed tier was indistinguishable from a no-op.
    """
    logger.warning(
        "Reproducibility envelope: %s", sMessage,
        extra={"sContainerId": sContainerName or ""},
    )


def _fdictWriteManifestTier(filesRepo, dictWorkflow, sContainerName):
    """Write MANIFEST.sha256 (Tier 1); report and swallow any failure."""
    from vaibify.reproducibility import manifestWriter
    try:
        manifestWriter.fnWriteManifest(filesRepo, dictWorkflow)
    except (OSError, ValueError) as error:
        sReason = (
            f"MANIFEST.sha256 write failed for "
            f"'{fsRepoRootOf(filesRepo)}': {error}"
        )
        _fnLogTierFailure(sReason, sContainerName)
        return _fdictTierOutcome(sReason)
    return _fdictTierOutcome()


def _fdictWriteLockTier(filesRepo, sContainerName):
    """Write requirements.lock (Tier 2); report and swallow any failure."""
    from vaibify.reproducibility import dependencyPinning
    try:
        dependencyPinning.fnGenerateRequirementsLock(filesRepo)
    except FileNotFoundError as error:
        sReason = (
            f"requirements.lock skipped for "
            f"'{fsRepoRootOf(filesRepo)}': {error}"
        )
    except subprocess.CalledProcessError as error:
        sReason = (
            f"lock compile failed for '{fsRepoRootOf(filesRepo)}' "
            f"(exit {error.returncode}): {error.stderr}"
        )
    else:
        return _fdictTierOutcome()
    _fnLogTierFailure(sReason, sContainerName)
    return _fdictTierOutcome(sReason)


def _fdictWriteEnvironmentTier(filesRepo, sContainerName,
                               listHostBinaries, dictWorkflow=None):
    """Write .vaibify/environment.json (Tier 3); skip when container absent.

    A workflow naming an execution profile this vaibify does not
    include is a failed tier with the reason, never an envelope that
    silently records some other profile.
    """
    if not sContainerName:
        return _fdictTierOutcome(
            "no container supplied; environment.json needs a running "
            "container's image digest"
        )
    from vaibify.reproducibility import environmentSnapshot
    try:
        dictEnvironment = _fdictBuildEnvironmentPayload(
            filesRepo, sContainerName, listHostBinaries, dictWorkflow,
        )
        environmentSnapshot.fnWriteEnvironmentJson(
            filesRepo, dictEnvironment,
        )
    except (FileNotFoundError, OSError, ValueError,
            subprocess.CalledProcessError) as error:
        sReason = (
            f"environment.json failed for "
            f"'{fsRepoRootOf(filesRepo)}': {error}"
        )
        _fnLogTierFailure(sReason, sContainerName)
        return _fdictTierOutcome(sReason)
    _fnTagTheNewPin(sContainerName, dictEnvironment)
    return _fdictTierOutcome()


def _fnTagTheNewPin(sContainerName, dictEnvironment):
    """Tag the image this envelope now pins, so no prune can delete it.

    Right after the write, because from that moment the envelope names
    the image and a rebuild's prune would otherwise take it. A HOST
    project pins no image. Best-effort and logged: the envelope is
    written, and a tag that could not be set is protected again before
    the next build's prune.
    """
    from vaibify.config.containerLock import fcontextHoldLifecycleLock
    from vaibify.docker.imageBuilder import fbTagPinnedEnvironment
    sPinned = (dictEnvironment.get("dictContainer") or {}).get(
        "sImageDigest") or ""
    if not sPinned:
        return
    try:
        sRepository = _fsRegisteredImageRepository(sContainerName)
        if sRepository:
            with fcontextHoldLifecycleLock(sRepository, "pinned"):
                fbTagPinnedEnvironment(sRepository, sPinned)
    except Exception as error:  # noqa: BLE001 -- the envelope is written
        _fnLogTierFailure(
            f"could not tag the pinned environment: {error}", sContainerName,
        )


def _fsRegisteredImageRepository(sContainerReference):
    """Return the registered project's image repository, or ``""``.

    The dashboard hands this module a Docker container ID, and an ID is
    a well-formed repository name: tagging under it would file the pin
    in a repository no rename, deletion or later build ever looks at.
    The tag goes under the REGISTERED project's name, asked of the
    registry by the container's own name, or nowhere.
    """
    from vaibify.config.registryManager import fdictGetProject
    from vaibify.reproducibility.environmentSnapshot import (
        fsReadContainerName,
    )
    sName = fsReadContainerName(sContainerReference)
    dictProject = fdictGetProject(sName) if sName else None
    if dictProject is None or dictProject.get("sMode") == "host":
        return ""
    return dictProject.get("sContainerName") or ""


def _fdictBuildEnvironmentPayload(filesRepo, sContainerName,
                                  listHostBinaries, dictWorkflow=None):
    """Assemble the environment.json payload from snapshot helpers.

    ``dictExecutionProfile`` records the concrete profile the workflow
    asks for -- its ID, requested settings, required level and floor
    keys -- so every lane replays these values and never looks the
    answer up again (I6, F9). Only non-volatile values belong here:
    this payload is compared with the file on disk before it is
    rewritten, and a run-specific value would rewrite a pinned file on
    every regeneration. The comparison policy is recorded in the
    rendered assessor, not here (I9). ``dictOutputProvenance`` copies
    each pinned output's recorded production context, bound to its
    digest (I7).

    A HOST project records ``sMode`` and no image digest. There is no
    container to inspect -- its resource id is a registry name Docker
    has never heard of -- so asking would shell out to ``docker
    inspect`` and fail. This capture runs automatically when a workflow
    crosses Level 1, and an error there would surface as a
    reproducibility envelope that failed to regenerate rather than as
    the honest "this project has no image".
    """
    from vaibify.config.registryManager import fbIsHostProject
    from vaibify.reproducibility import environmentSnapshot
    from vaibify.gui.outputProvenance import (
        fdictBuildEnvelopeOutputProvenance,
    )
    from vaibify.reproducibility.executionProfiles import (
        fdictWorkflowExecutionProfile,
    )
    dictPayload = {
        "dictSystemTools": environmentSnapshot.
            fdictCaptureSystemTools(filesRepo),
        "iSourceDateEpoch": environmentSnapshot.
            fiCaptureSourceDateEpoch(filesRepo),
        "dictExecutionProfile": fdictWorkflowExecutionProfile(dictWorkflow),
        "dictOutputProvenance": fdictBuildEnvelopeOutputProvenance(
            filesRepo, dictWorkflow),
    }
    if fbIsHostProject(sContainerName):
        dictPayload["sMode"] = "host"
    else:
        # The image-archive deposit record is written once, at deposit
        # time, and this rebuild would otherwise destroy it on the
        # next automatic regeneration. It survives only while the
        # fresh capture still names the image it covers.
        dictPrevious = (
            environmentSnapshot.fdictReadEnvironmentJson(filesRepo) or {}
        ).get("dictContainer")
        dictPayload["dictContainer"] = (
            environmentSnapshot.fdictCarryImageArchiveForward(
                dictPrevious,
                environmentSnapshot.fdictCaptureContainerImageDigest(
                    sContainerName,
                ),
            )
        )
    if listHostBinaries:
        dictPayload["dictHostBinaries"] = environmentSnapshot.\
            fdictCaptureHostBinaryHashes(filesRepo, listHostBinaries)
    return dictPayload


def flistCollectArchiveFilePaths(dictWorkflow, sWorkdir):
    """Return absolute paths of every artefact the archive should cover.

    Spans every declared output (``saPlotFiles``,
    ``saOutputDataFiles``) plus — unless the workflow opts out via
    ``bArchiveTests`` (default True) — each step's declared test files
    and test standards. Enumeration is pure path logic; existence is
    the caller's concern so a missing file surfaces as a divergence
    downstream, never as a silent exclusion here.
    """
    bArchiveTests = fbWorkflowArchivesTests(dictWorkflow)
    listAbsolutePaths = []
    for dictStep in dictWorkflow.get("listSteps", []):
        for sDeclared in _flistStepArchiveDeclaredPaths(
            dictStep, bArchiveTests,
        ):
            listAbsolutePaths.append(
                str(_fpathResolveOutput(sDeclared, sWorkdir))
            )
    return listAbsolutePaths


def _flistStepArchiveDeclaredPaths(dictStep, bArchiveTests):
    """Return one step's declared archive-relevant paths."""
    listDeclared = []
    for sKey in TUPLE_OUTPUT_KEYS:
        listDeclared.extend(dictStep.get(sKey, []) or [])
    if bArchiveTests:
        listDeclared.extend(flistStepTestFileRepoPaths(dictStep))
        listDeclared.extend(flistStepStandardsRepoPaths(dictStep))
        listDeclared.extend(flistStepDeclarationRepoPaths(dictStep))
    return listDeclared


def fdictCollectOutputFiles(dictWorkflow, sWorkdir):
    """Collect archivable file paths from project.json steps.

    Covers every declared output plus, by default, each step's test
    files and test standards (see ``flistCollectArchiveFilePaths``).

    Parameters
    ----------
    dictWorkflow : dict
        Parsed project.json with step definitions.
    sWorkdir : str
        Working directory (used for resolving relative paths).

    Returns
    -------
    dict
        Mapping of file path to SHA-256 hash for every existing
        archivable file.
    """
    dictOutputs = {}
    for sPath in flistCollectArchiveFilePaths(dictWorkflow, sWorkdir):
        if Path(sPath).is_file():
            dictOutputs[sPath] = fsComputeFileHash(sPath)
    return dictOutputs


def fnUploadToZenodo(config, listFilePaths):
    """Create a Zenodo deposit, upload files, and publish.

    Parameters
    ----------
    config : dict
        Must contain "sZenodoService" (e.g. "sandbox" or "zenodo").
    listFilePaths : list of str
        Absolute paths to files to upload.
    """
    sService = config.get("sZenodoService", "sandbox")
    clientZenodo = ZenodoClient(sService=sService)
    dictDraft = clientZenodo.fdictCreateDraft()
    iDepositId = dictDraft["id"]
    try:
        _fnUploadAllFiles(clientZenodo, iDepositId, listFilePaths)
        clientZenodo.fnPublishDraft(iDepositId)
    except ZenodoError:
        _fnCleanupFailedDraft(clientZenodo, iDepositId)
        raise


def fsRecordDoi(dictProvenance, sDoi):
    """Store a DOI string in the provenance metadata.

    Parameters
    ----------
    dictProvenance : dict
        Provenance dictionary to update in place.
    sDoi : str
        DOI string to record.

    Returns
    -------
    str
        The stored DOI (echoed back for convenience).
    """
    dictProvenance["sDoi"] = sDoi
    return sDoi


# ------------------------------------------------------------------
# Archive generation
# ------------------------------------------------------------------


def _flistReadmeStepLines(dictWorkflow):
    """Return the numbered step lines for the archive README body."""
    listLines = []
    for iStep, dictStep in enumerate(dictWorkflow.get("listSteps", [])):
        sName = dictStep.get("sName", f"Step {iStep + 1}")
        listLines.append(f"{iStep + 1}. {sName}")
    return listLines


def _flistReadmeHeaderLines(sTitle, sTimestamp):
    """Return the static header (title + contents) lines for the README."""
    return [
        f"# {sTitle}",
        "",
        f"Generated by Vaibify on {sTimestamp}.",
        "",
        "## Contents",
        "",
        "- `config/` — Pipeline workflow definition",
        "- `data/` — Data analysis outputs by step",
        "- `figures/` — Archive-quality publication figures",
        "",
        "## Pipeline Steps",
        "",
    ]


def _flistReadmeFooterLines():
    """Return the static reproduction-instruction lines for the README.

    This text goes into a Zenodo archive, so it is permanent, public,
    and read by someone who was not here. It used to say ``python
    director.py --config config/project.json`` -- a command that could
    not run even when the file was shipped (package-relative imports,
    no siblings staged) and that names a file no archive contains. A
    reproduction instruction that fails on the first line is worse for
    a reproducibility tool than none at all, and it fails in public.
    """
    return [
        "",
        "## Reproduction",
        "",
        "Install vaibify, then from the project repository:",
        "```",
        "vaibify reproduce",
        "```",
        "",
        "This verifies the archive's reproducibility envelope without "
        "recomputing anything, and is the instruction to follow.",
        "",
        "To also re-run the workflow and re-hash its outputs against "
        "`MANIFEST.sha256`, add `--rerun` — but only against a "
        "container that no vaibify session owns and that has no "
        "operation in flight. `--rerun` drives the container directly "
        "and does not yet coordinate with the hub, so it can act on a "
        "container something else is already using. Closing the "
        "dashboard is NOT sufficient: work started from it can outlive "
        "the browser, and a closed tab proves nothing about whether "
        "the container is quiet. Use a fresh container if you are not "
        "certain.",
    ]


def fsGenerateArchiveReadme(dictWorkflow):
    """Generate a README.md for a Zenodo archive."""
    sTitle = dictWorkflow.get("sProjectTitle",
        dictWorkflow.get("sWorkflowName", "Vaibify Workflow"))
    sTimestamp = datetime.now(timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S UTC")
    listLines = _flistReadmeHeaderLines(sTitle, sTimestamp)
    listLines.extend(_flistReadmeStepLines(dictWorkflow))
    listLines.extend(_flistReadmeFooterLines())
    return "\n".join(listLines)


def fsGenerateChecksums(listFilePaths):
    """Generate SHA256 checksums for a list of files."""
    listLines = []
    for sPath in sorted(listFilePaths):
        if not os.path.isfile(sPath):
            continue
        sHash = fsHashFileSha256(sPath)
        sRelative = os.path.basename(sPath)
        listLines.append(f"{sHash}  {sRelative}")
    return "\n".join(listLines) + "\n"


def fdictBuildZenodoMetadata(dictWorkflow):
    """Build Zenodo metadata from workflow fields."""
    sTitle = dictWorkflow.get("sProjectTitle",
        dictWorkflow.get("sWorkflowName", "Dataset"))
    listCreators = dictWorkflow.get("listCreators", [])
    if not listCreators:
        listCreators = [{"name": "Vaibify User"}]
    return {
        "title": f"Data for: {sTitle}",
        "upload_type": "dataset",
        "description": fsGenerateArchiveReadme(dictWorkflow),
        "creators": listCreators,
        "license": dictWorkflow.get("sLicense", "CC-BY-4.0"),
        "keywords": dictWorkflow.get("listKeywords", []),
    }


# ------------------------------------------------------------------
# Internal helpers
# ------------------------------------------------------------------


def _fdictLoadOrCreateProvenance(sWorkdir):
    """Load existing provenance or return a fresh empty dict."""
    pathProvenance = Path(sWorkdir) / ".provenance.json"
    if pathProvenance.is_file():
        from vaibify.reproducibility.provenanceTracker import (
            fdictLoadProvenance,
        )
        return fdictLoadProvenance(str(pathProvenance))
    return {"saSteps": [], "dictFileHashes": {}, "sTimestamp": ""}


def _fnSaveProvenanceFile(dictProvenance, sWorkdir):
    """Save provenance data to the standard location."""
    from vaibify.reproducibility.provenanceTracker import (
        fnSaveProvenance,
    )
    sPath = str(Path(sWorkdir) / ".provenance.json")
    fnSaveProvenance(dictProvenance, sPath)


def _fnCollectStepOutputs(dictStep, sWorkdir, dictOutputs):
    """Hash each output file in a step and add to dictOutputs."""
    for sOutputPath in dictStep.get("saPlotFiles", []):
        pathFile = _fpathResolveOutput(sOutputPath, sWorkdir)
        if pathFile.is_file():
            dictOutputs[str(pathFile)] = fsComputeFileHash(
                str(pathFile)
            )


def _fpathResolveOutput(sOutputPath, sWorkdir):
    """Resolve an output path, making it absolute if necessary."""
    pathOutput = Path(sOutputPath)
    if not pathOutput.is_absolute():
        pathOutput = Path(sWorkdir) / pathOutput
    return pathOutput


def _fnUploadAllFiles(clientZenodo, iDepositId, listFilePaths):
    """Upload every file in the list to the given deposit."""
    for sFilePath in listFilePaths:
        clientZenodo.fnUploadFile(iDepositId, sFilePath)


def _fnCleanupFailedDraft(clientZenodo, iDepositId):
    """Attempt to delete a draft that failed during upload."""
    try:
        clientZenodo.fnDeleteDraft(iDepositId)
    except ZenodoError:
        pass
