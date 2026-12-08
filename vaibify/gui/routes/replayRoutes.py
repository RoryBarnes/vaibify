"""HTTP routes for the Replay axis: AI-model declarations + context.

The Replay axis records the provenance of the development process.
Phase one is the model declaration: every AI model used on the project
is declared with vendor, model identifier, and date range of use —
open-weights models additionally declare their weights source and
revision hash. Undeclared is the only failing state of the criterion.

Declarations live in ``dictWorkflow["dictAiProvenance"]`` (see
:mod:`vaibify.reproducibility.replayGate`), validated here at the
write routes like every other project-scope declaration block.

The project-context routes manage ``<repo>/.vaibify/AGENTS.md`` — the
researcher's standing instructions to the in-container agent. The
path is fixed server-side, so the generic file route's ``.vaibify``
write denylist stays fully intact; these are dedicated endpoints, not
a carve-out. The host-import route is intentionally excluded from the
agent-action catalog: an agent-invokable host read would let a
compromised in-container agent exfiltrate home-directory files into a
public repository.

The personal-layer routes account for the researcher's private
host-side agent configuration (instruction stack layer 4). The
declaration records one of three statuses — ``none``,
``declared-private``, ``included`` — and, for ``declared-private``,
optional hash commitments: {sLabel, sSha256, iByteCount,
sDeclaredIso} computed from a host file whose path is NEVER
persisted, logged, or echoed. The hash route is browser-only: it is
excluded from the agent catalog AND rejects the agent token lane
outright, because an agent-reachable variant would be a hash oracle
over host files.
"""

__all__ = ["fnRegisterAll"]

import asyncio
import logging
import posixpath
from datetime import datetime, timezone

from fastapi import HTTPException, Request

from ..actionCatalog import ffnAgentAction
from ..routeContext import (
    fdictCarryARefusalBackInsteadOfRaising,
    fdictRequireLaneTupleForCommit,
    fdictCommitWorkflowSave,
    fdictStampDockerIdForJournal,
    fnRejectAgentTokenLane,
    fgenericRunWorkerUnderTheDrain,
    fsHashContainerFileOrEmpty,
)
from ..routeScope import (
    S_CARRIER_MODE_A_SYNCHRONOUS,
    S_CARRIER_MODE_B_LOCK_HELD,
    S_CARRIER_SEPARATE_AUTHORITY,
    ffnDeclareCarrierMode,
)
from ..personalLayerManager import (
    fdictComputeHashCommitment,
    fdictValidateHashCommitment,
    flistValidateIncludedPaths,
)
from ..pipelineServer import fdictRequireWorkflow, fsContainerNameForId
from ...docker.execLane import S_EXEC_LANE_HUB_INTERNAL
from ..projectContextManager import (
    I_MAX_CONTEXT_CONTENT_BYTES,
    S_CONTEXT_TEMPLATE,
    S_PROJECT_CONTEXT_RELATIVE_PATH,
    fsReadHostImportFile,
)
from ...reproducibility.replayGate import (
    S_AI_PROVENANCE_KEY,
    S_DECLARED_MODELS_KEY,
    S_PERSONAL_LAYER_KEY,
    SET_PERSONAL_LAYER_STATUSES,
    flistDescribeModelDeclarationGaps,
)

logger = logging.getLogger(__name__)

_LIST_MODEL_FIELDS = [
    "sVendor", "sModelId", "sUseStartDate", "sUseEndDate",
    "bOpenWeights", "sWeightsSource", "sWeightsRevisionHash",
]
_LIST_DATE_FIELDS = ["sUseStartDate", "sUseEndDate"]


def _fbDateIsIsoFormat(sDate):
    """Return True iff the value parses as a YYYY-MM-DD date."""
    try:
        datetime.strptime(str(sDate), "%Y-%m-%d")
    except ValueError:
        return False
    return True


def _fdictValidateModelBody(dictBody):
    """Return the sanitized model declaration or raise HTTP 400."""
    if not isinstance(dictBody, dict):
        raise HTTPException(400, "Model declaration must be an object.")
    dictModel = {
        sField: dictBody[sField]
        for sField in _LIST_MODEL_FIELDS
        if sField in dictBody
    }
    listGaps = flistDescribeModelDeclarationGaps(dictModel)
    if listGaps:
        raise HTTPException(
            400, "Model declaration is missing: " + ", ".join(listGaps),
        )
    for sField in _LIST_DATE_FIELDS:
        if not _fbDateIsIsoFormat(dictModel.get(sField)):
            raise HTTPException(
                400, f"{sField} must be a YYYY-MM-DD date.",
            )
    return dictModel


def _flistUpsertModel(listModels, dictModel):
    """Replace the (vendor, model id) entry or append a new one."""
    tKey = (dictModel.get("sVendor"), dictModel.get("sModelId"))
    listUpdated = [
        dictExisting
        for dictExisting in listModels
        if (dictExisting.get("sVendor"), dictExisting.get("sModelId")) != tKey
    ]
    listUpdated.append(dictModel)
    return listUpdated


def _fdictProvenanceOf(dictWorkflow):
    """Return the workflow's mutable AI-provenance block, creating it."""
    dictProvenance = dict(dictWorkflow.get(S_AI_PROVENANCE_KEY) or {})
    dictWorkflow[S_AI_PROVENANCE_KEY] = dictProvenance
    return dictProvenance


def _fnRegisterDeclareAiModel(app, dictCtx):
    """Register POST /api/workflow/{sContainerId}/ai-models/declare."""

    @ffnAgentAction("declare-ai-model")
    @app.post("/api/workflow/{sContainerId}/ai-models/declare")
    @ffnDeclareCarrierMode(S_CARRIER_MODE_A_SYNCHRONOUS)
    async def fdictDeclareAiModel(
        sContainerId: str, dictBody: dict, requestHttp: Request,
    ):
        dictCtx["require"](sContainerId)
        dictWorkflow = fdictRequireWorkflow(
            dictCtx["workflows"], sContainerId,
        )
        dictModel = _fdictValidateModelBody(dictBody)
        dictProvenance = _fdictProvenanceOf(dictWorkflow)
        dictProvenance[S_DECLARED_MODELS_KEY] = _flistUpsertModel(
            list(dictProvenance.get(S_DECLARED_MODELS_KEY) or []),
            dictModel,
        )
        fdictCommitWorkflowSave(
            dictCtx, sContainerId, dictWorkflow, requestHttp,
            "The AI-model declaration",
        )
        return {
            "listDeclaredModels": dictProvenance[S_DECLARED_MODELS_KEY],
        }


def _fnRegisterRemoveAiModel(app, dictCtx):
    """Register POST /api/workflow/{sContainerId}/ai-models/remove."""

    @ffnAgentAction("remove-ai-model")
    @app.post("/api/workflow/{sContainerId}/ai-models/remove")
    @ffnDeclareCarrierMode(S_CARRIER_MODE_A_SYNCHRONOUS)
    async def fdictRemoveAiModel(
        sContainerId: str, dictBody: dict, requestHttp: Request,
    ):
        dictCtx["require"](sContainerId)
        dictWorkflow = fdictRequireWorkflow(
            dictCtx["workflows"], sContainerId,
        )
        tKey = (dictBody.get("sVendor"), dictBody.get("sModelId"))
        dictProvenance = _fdictProvenanceOf(dictWorkflow)
        listModels = list(dictProvenance.get(S_DECLARED_MODELS_KEY) or [])
        listRemaining = [
            dictModel
            for dictModel in listModels
            if (dictModel.get("sVendor"), dictModel.get("sModelId")) != tKey
        ]
        if len(listRemaining) == len(listModels):
            raise HTTPException(404, "No such declared model.")
        dictProvenance[S_DECLARED_MODELS_KEY] = listRemaining
        fdictCommitWorkflowSave(
            dictCtx, sContainerId, dictWorkflow, requestHttp,
            "The AI-model removal",
        )
        return {"listDeclaredModels": listRemaining}


def _flistReplaceModel(listModels, tOriginalKey, dictModel):
    """Return the list with one declaration replaced where it stood.

    404 when the original is not declared, 409 when the edit would give
    it the (vendor, model id) of ANOTHER declaration -- an in-place edit
    must never merge two entries silently. Keeping the position keeps
    the researcher's list in the order they built it.
    """
    listKeys = [
        (dictExisting.get("sVendor"), dictExisting.get("sModelId"))
        for dictExisting in listModels
    ]
    if tOriginalKey not in listKeys:
        raise HTTPException(404, "No such declared model.")
    tNewKey = (dictModel.get("sVendor"), dictModel.get("sModelId"))
    if tNewKey != tOriginalKey and tNewKey in listKeys:
        raise HTTPException(
            409, "Another declaration already names that vendor and "
            "model ID; edit that one instead.",
        )
    listUpdated = list(listModels)
    listUpdated[listKeys.index(tOriginalKey)] = dictModel
    return listUpdated


def _fnRegisterUpdateAiModel(app, dictCtx):
    """Register POST /api/workflow/{sContainerId}/ai-models/update.

    Edits one declaration in place, identified by its ORIGINAL vendor
    and model id. Declaring an entry with a corrected model id used to
    add a second entry beside the wrong one.
    """

    @ffnAgentAction("update-ai-model")
    @app.post("/api/workflow/{sContainerId}/ai-models/update")
    @ffnDeclareCarrierMode(S_CARRIER_MODE_A_SYNCHRONOUS)
    async def fdictUpdateAiModel(
        sContainerId: str, dictBody: dict, requestHttp: Request,
    ):
        dictCtx["require"](sContainerId)
        dictWorkflow = fdictRequireWorkflow(
            dictCtx["workflows"], sContainerId,
        )
        tOriginalKey = (
            dictBody.get("sOriginalVendor"), dictBody.get("sOriginalModelId"),
        )
        dictModel = _fdictValidateModelBody(dictBody)
        dictProvenance = _fdictProvenanceOf(dictWorkflow)
        dictProvenance[S_DECLARED_MODELS_KEY] = _flistReplaceModel(
            list(dictProvenance.get(S_DECLARED_MODELS_KEY) or []),
            tOriginalKey, dictModel,
        )
        fdictCommitWorkflowSave(
            dictCtx, sContainerId, dictWorkflow, requestHttp,
            "The AI-model edit",
        )
        return {
            "listDeclaredModels": dictProvenance[S_DECLARED_MODELS_KEY],
        }


def _fsContextAbsolutePath(dictWorkflow):
    """Return the container-absolute context path or raise HTTP 400."""
    sProjectRepoPath = dictWorkflow.get("sProjectRepoPath") or ""
    if not sProjectRepoPath:
        raise HTTPException(
            400, "This workflow has no project repository.",
        )
    return posixpath.join(
        sProjectRepoPath, S_PROJECT_CONTEXT_RELATIVE_PATH,
    )


def _fsFetchContextOrNone(dictCtx, sContainerId, sAbsPath):
    """Return the context file text, or ``None`` when absent."""
    try:
        baContent = dictCtx["docker"].fbaFetchFile(
            sContainerId, sAbsPath,
        )
    except Exception:  # noqa: BLE001 — absent file, unreachable exec
        return None
    return baContent.decode("utf-8", errors="replace")


def _fnWriteContextFile(dictCtx, sContainerId, sAbsPath, sContent):
    """Write the context file with the container-user ownership default."""
    dictCtx["docker"].fnWriteFile(
        sContainerId, sAbsPath, sContent.encode("utf-8"),
    )


def _fdictCommitContextWrite(
    dictCtx, sContainerId, sAbsPath, sContent, requestHttp,
    sOperationName,
):
    """Commit one context-file write through carrier mode (a).

    Mode (a) because this is a single write with a hash the journal can
    adjudicate afterwards: the expected sha256 IS the sha256 of the
    bytes about to be written, so a crash inside the commit window
    resolves to "landed" or "did not" rather than to a quarantine.

    Deliberately NOT routed through ``fdictCommitWorkflowSave``: that
    helper's target is project.json and its expected hash is the
    workflow's fingerprint, so reusing it would hand the probe a hash
    belonging to a different file.
    """
    from .. import commitCarrier
    import hashlib
    dictLaneTuple = fdictRequireLaneTupleForCommit(
        requestHttp, sContainerId, sOperationName,
    )
    return commitCarrier.fdictCommitSynchronousMutation(
        requestHttp.app.state, dictLaneTuple["sContainerName"],
        sContainerId, dictLaneTuple, "file-write", sAbsPath,
        lambda: _fnWriteContextFile(
            dictCtx, sContainerId, sAbsPath, sContent,
        ),
        {
            **fdictStampDockerIdForJournal(sContainerId),
            "sExpectedSha256": hashlib.sha256(
                sContent.encode("utf-8"),
            ).hexdigest(),
            "sPriorSha256": fsHashContainerFileOrEmpty(
                dictCtx, sContainerId, sAbsPath,
            ),
        },
    )


def _fnRequireContentWithinCap(sContent):
    """Raise HTTP 413 when the content exceeds the context size cap."""
    if len(sContent.encode("utf-8")) > I_MAX_CONTEXT_CONTENT_BYTES:
        raise HTTPException(
            413, "Context content exceeds the 256 KiB cap.",
        )


def _fnRegisterReadProjectContext(app, dictCtx):
    """Register GET /api/workflow/{sContainerId}/project-context."""

    @ffnAgentAction("read-project-context")
    @app.get("/api/workflow/{sContainerId}/project-context")
    async def fdictReadProjectContext(sContainerId: str):
        dictCtx["require"](sContainerId)
        dictWorkflow = fdictRequireWorkflow(
            dictCtx["workflows"], sContainerId,
        )
        sAbsPath = _fsContextAbsolutePath(dictWorkflow)
        sContent = _fsFetchContextOrNone(dictCtx, sContainerId, sAbsPath)
        return {
            "bExists": sContent is not None,
            "sContent": sContent or "",
            "sRelativePath": S_PROJECT_CONTEXT_RELATIVE_PATH,
        }


def _fnRegisterUpdateProjectContext(app, dictCtx):
    """Register PUT /api/workflow/{sContainerId}/project-context."""

    @ffnAgentAction("update-project-context")
    @app.put("/api/workflow/{sContainerId}/project-context")
    @ffnDeclareCarrierMode(S_CARRIER_MODE_A_SYNCHRONOUS)
    async def fdictUpdateProjectContext(
        sContainerId: str, dictBody: dict, requestHttp: Request,
    ):
        dictCtx["require"](sContainerId)
        dictWorkflow = fdictRequireWorkflow(
            dictCtx["workflows"], sContainerId,
        )
        sContent = str(dictBody.get("sContent") or "")
        _fnRequireContentWithinCap(sContent)
        sAbsPath = _fsContextAbsolutePath(dictWorkflow)
        _fdictCommitContextWrite(
            dictCtx, sContainerId, sAbsPath, sContent, requestHttp,
            "The project-context update",
        )
        from ..routeContext import fnRecordAttributionEvent
        fnRecordAttributionEvent(
            dictCtx, sContainerId, dictWorkflow,
            "project-context", "update-project-context",
        )
        return {"bOk": True}


def _fnRegisterContextTemplate(app, dictCtx):
    """Register POST .../project-context/template (409 if it exists)."""

    @ffnAgentAction("generate-project-context-template")
    @app.post("/api/workflow/{sContainerId}/project-context/template")
    @ffnDeclareCarrierMode(S_CARRIER_MODE_B_LOCK_HELD)
    async def fdictGenerateContextTemplate(
        sContainerId: str, requestHttp: Request,
    ):
        dictCtx["require"](sContainerId)
        dictWorkflow = fdictRequireWorkflow(
            dictCtx["workflows"], sContainerId,
        )
        sAbsPath = _fsContextAbsolutePath(dictWorkflow)
        await _fnWriteTheTemplateUnderTheDrain(
            dictCtx, sContainerId, sAbsPath, requestHttp,
        )
        return {"bOk": True}


async def _fnWriteTheTemplateUnderTheDrain(
    dictCtx, sContainerId, sAbsPath, requestHttp,
):
    """Probe for an existing context file and write the template as one.

    Mode (b) rather than (a) because the probe and the write must share
    ONE held drain. The probe IS the guard -- the whole contract of this
    route is "create it only if it is not there" -- so with the drain
    dropped between them two sessions both read "absent" and the second
    silently overwrites the first researcher's freshly written context.
    Mode (a) could hold them together too, but it runs its effect on the
    event loop, and the probe is a container round-trip.

    The 409 is carried back rather than raised out of the worker.
    Nothing has been written when it fires, so there is nothing to
    reconcile, and a raise would quarantine the container for the
    ordinary case of asking twice.
    """
    def fnProbeThenWrite():
        if _fsFetchContextOrNone(
            dictCtx, sContainerId, sAbsPath,
        ) is not None:
            raise HTTPException(
                409, "A project context file already exists.",
            )
        _fnWriteContextFile(
            dictCtx, sContainerId, sAbsPath, S_CONTEXT_TEMPLATE,
        )

    def fdictWriteTheTemplate(supervisor=None):
        del supervisor
        return fdictCarryARefusalBackInsteadOfRaising(fnProbeThenWrite)

    await fgenericRunWorkerUnderTheDrain(
        sContainerId, fdictWriteTheTemplate, "project-context-template",
        requestHttp,
    )


_SET_ADOPTABLE_ROOT_BASENAMES = frozenset({"CLAUDE.md", "AGENTS.md"})


def _fsResolveImportContent(dictCtx, sContainerId, dictWorkflow, dictBody):
    """Return the imported content from the host or the repo root."""
    if dictBody.get("bAdoptRepoRoot") is True:
        sBasename = str(dictBody.get("sRootBasename") or "")
        if sBasename not in _SET_ADOPTABLE_ROOT_BASENAMES:
            raise HTTPException(
                400, "sRootBasename must be CLAUDE.md or AGENTS.md.",
            )
        sRootPath = posixpath.join(
            dictWorkflow.get("sProjectRepoPath") or "", sBasename,
        )
        sContent = _fsFetchContextOrNone(
            dictCtx, sContainerId, sRootPath,
        )
        if sContent is None:
            raise HTTPException(404, f"No {sBasename} at the repo root.")
        return sContent
    try:
        return fsReadHostImportFile(str(dictBody.get("sHostPath") or ""))
    except ValueError as error:
        raise HTTPException(400, str(error))


def _fnReplaceRootWithSymlink(dictCtx, sContainerId, dictWorkflow, dictBody):
    """After adopting a root file, point it at the canonical context.

    One source of truth: the adopted root file becomes a symlink to
    ``.vaibify/AGENTS.md`` so future edits cannot diverge. A failed
    replacement is surfaced, never silently ignored.
    """
    if dictBody.get("bAdoptRepoRoot") is not True:
        return
    from ..pipelineRunner import fsShellQuote
    sRepo = dictWorkflow.get("sProjectRepoPath") or ""
    sBasename = str(dictBody.get("sRootBasename") or "")
    sCommand = (
        "cd " + fsShellQuote(sRepo)
        + " && rm -f " + fsShellQuote(sBasename)
        + " && ln -s "
        + fsShellQuote(S_PROJECT_CONTEXT_RELATIVE_PATH)
        + " " + fsShellQuote(sBasename)
    )
    tExecResult = dictCtx["docker"].ftRunInContainerStreamed(
        sContainerId, sCommand,
    )
    if tExecResult.iExitCode != 0:
        raise HTTPException(
            500, "Adopted the content, but replacing the root file "
            "with a symlink failed: " + tExecResult.sStderr,
        )


def _fnRegisterContextImport(app, dictCtx):
    """Register POST .../project-context/import (researcher-only).

    Excluded from the agent-action catalog: it reads the HOST
    filesystem, and an agent-invokable host read would let a
    compromised in-container agent pull arbitrary home-directory
    files into a public repository — the imported file lands at
    ``.vaibify/AGENTS.md``, which is readable through the agent-safe
    read-project-context action and pushable through the agent-safe
    push-to-github one.

    Catalog exclusion is metadata, not a gate, so the route rejects
    the agent token lane itself, exactly as the personal-layer hash
    route does. A docstring promising unreachability with no
    enforcement point is how this stayed open.
    """

    @app.post("/api/workflow/{sContainerId}/project-context/import")
    @ffnDeclareCarrierMode(S_CARRIER_MODE_B_LOCK_HELD)
    async def fdictImportProjectContext(
        sContainerId: str, dictBody: dict, requestHttp: Request,
    ):
        fnRejectAgentTokenLane(requestHttp)
        dictCtx["require"](sContainerId)
        dictWorkflow = fdictRequireWorkflow(
            dictCtx["workflows"], sContainerId,
        )
        await _fnImportTheContextUnderTheDrain(
            dictCtx, sContainerId, dictWorkflow, dictBody, requestHttp,
        )
        return {"bOk": True}


async def _fnImportTheContextUnderTheDrain(
    dictCtx, sContainerId, dictWorkflow, dictBody, requestHttp,
):
    """Probe, read the source, write, and re-point the root as one.

    Four operations that must not be separated. The overwrite probe
    guards the write, so a dropped drain between them lets a second
    import land on top of the first without ever seeing it. The symlink
    replacement is stranger and more important: it deletes the adopted
    root file and recreates it pointing at the canonical context, so
    between the write and the symlink there is a window in which the
    repository holds two real files with different contents -- exactly
    the divergence the symlink exists to prevent.

    The 4xx refusals are carried back: a missing root file, a bad
    basename, an unreadable host path and "it already exists" are all
    decided before any container write, so none is a state to
    reconcile. The 500 from a failed symlink replacement is NOT carried,
    and must not be -- the content has landed by then and the root file
    has been removed, so nobody knows what the repository holds. That is
    the quarantine's whole purpose.
    """
    sAbsPath = _fsContextAbsolutePath(dictWorkflow)

    def fnImportTheContent():
        sExisting = _fsFetchContextOrNone(
            dictCtx, sContainerId, sAbsPath,
        )
        if sExisting and dictBody.get("bOverwrite") is not True:
            raise HTTPException(
                409, "A project context file already exists; pass "
                "bOverwrite to replace it.",
            )
        sContent = _fsResolveImportContent(
            dictCtx, sContainerId, dictWorkflow, dictBody,
        )
        _fnRequireContentWithinCap(sContent)
        _fnWriteContextFile(dictCtx, sContainerId, sAbsPath, sContent)
        _fnReplaceRootWithSymlink(
            dictCtx, sContainerId, dictWorkflow, dictBody,
        )

    def fdictRunTheImport(supervisor=None):
        del supervisor
        return fdictCarryARefusalBackInsteadOfRaising(fnImportTheContent)

    await fgenericRunWorkerUnderTheDrain(
        sContainerId, fdictRunTheImport, "project-context-import",
        requestHttp,
    )


def _fdictPromptRecordOf(dictWorkflow):
    """Return the workflow's mutable Prompt Record config block."""
    dictProvenance = _fdictProvenanceOf(dictWorkflow)
    dictRecord = dict(dictProvenance.get("dictPromptRecord") or {})
    dictProvenance["dictPromptRecord"] = dictRecord
    return dictRecord


def _flistGatherSessionSecrets(dictCtx, sContainerId):
    """Collect every vaibify session secret for exact-value redaction.

    The hub session token plus every value in the container's session
    env file (which carries the per-container agent token). The file is
    the container user's, mode 600, so it is read as that user: the
    read-only identity typed reads default to cannot open it, and a
    capture that went on without it once redacted nothing but the hub
    token. Only a MISSING file (no session pushed yet) yields just the
    hub token; any other failure to read it ends the capture, because
    a capture that cannot learn the secrets cannot redact them. A host
    project has no container, so no env file, and its own leg would
    refuse the container path.
    """
    listSecrets = [str(dictCtx.get("sSessionToken") or "")]
    from vaibify.config.registryManager import fbIsHostProject
    if fbIsHostProject(sContainerId):
        return [sSecret for sSecret in listSecrets if sSecret]
    from ..actionCatalog import S_SESSION_ENV_PATH
    try:
        baEnv = dictCtx["docker"].fbaFetchFile(
            sContainerId, S_SESSION_ENV_PATH,
            sLane=S_EXEC_LANE_HUB_INTERNAL,
        )
    except FileNotFoundError:
        return [sSecret for sSecret in listSecrets if sSecret]
    for sLine in baEnv.decode("utf-8", errors="replace").splitlines():
        if "=" in sLine:
            listSecrets.append(sLine.split("=", 1)[1].strip())
    return [sSecret for sSecret in listSecrets if sSecret]


def _fnRequireSupervisionOffBeforeDisabling(dictWorkflow, bEnabled):
    """Refuse to switch the Prompt Record off while supervision is on.

    Supervised is the rung above Recorded, so disabling the record
    while the watchdog is enabled would leave the Replay axis claiming
    a state its evidence no longer supports. The researcher must stand
    supervision down first — deliberately, in the place that says so.
    """
    if bEnabled:
        return
    dictSupervision = (
        (dictWorkflow.get(S_AI_PROVENANCE_KEY) or {})
        .get("dictSupervision") or {}
    )
    if dictSupervision.get("bEnabled") is True:
        raise HTTPException(
            409, "Supervised mode is on and rests on the Prompt "
            "Record. Turn supervision off first, then disable the "
            "record.",
        )


def _fnRegisterPromptRecordConfigure(app, dictCtx):
    """Register POST .../prompt-record/configure."""

    @ffnAgentAction("configure-prompt-record")
    @app.post("/api/workflow/{sContainerId}/prompt-record/configure")
    @ffnDeclareCarrierMode(S_CARRIER_MODE_A_SYNCHRONOUS)
    async def fdictConfigurePromptRecord(
        sContainerId: str, dictBody: dict, requestHttp: Request,
    ):
        # Late-bound so an install of vaibify[replay] (or a test
        # patch) takes effect without restarting the hub.
        from .. import transcriptSanitizer
        dictCtx["require"](sContainerId)
        dictWorkflow = fdictRequireWorkflow(
            dictCtx["workflows"], sContainerId,
        )
        bEnabled = dictBody.get("bEnabled") is True
        _fnRequireSupervisionOffBeforeDisabling(dictWorkflow, bEnabled)
        if bEnabled and not transcriptSanitizer.fbSanitizerAvailable():
            raise HTTPException(
                409, "Transcript capture needs the detect-secrets "
                "scanner: install vaibify[replay] on the host, then "
                "enable again.",
            )
        dictRecord = _fdictPromptRecordOf(dictWorkflow)
        dictRecord["bEnabled"] = bEnabled
        if bEnabled and not dictRecord.get("sEnabledAtUtc"):
            dictRecord["sEnabledAtUtc"] = datetime.now(
                timezone.utc,
            ).isoformat()
        dictRecord.setdefault("bFirstCaptureReviewed", False)
        fdictCommitWorkflowSave(
            dictCtx, sContainerId, dictWorkflow, requestHttp,
            "The Prompt Record setting",
        )
        return {"dictPromptRecord": dictRecord}


F_CAPTURE_ANSWER_SECONDS = 45.0


def _fnRegisterPromptRecordCapture(app, dictCtx):
    """Register POST .../prompt-record/capture (one capture pass).

    A pass runs as a task of its own, one per container, and a request
    waits for it at most ``F_CAPTURE_ANSWER_SECONDS``. A first pass over
    a long history takes minutes; an agent's client gives up after 60 s
    and used to report that as "host unreachable" while the pass was
    still working. Now the request answers ``bStillRunning`` with the
    time the pass started, and the pass carries on.

    A request that finds a pass already in flight attaches to it rather
    than queuing a second one: the in-flight pass captures everything up
    to its own listing, and the next poll picks up what came after.
    ``bAutomatic=true`` marks the dashboard's own 30-second poll, which
    stands down (``bPaused``) instead of attaching. It does NOT stand
    down for other work on the drain the way an automatic repository
    read does: its drain phases are seconds long, and pausing it for the
    length of a step run would open a coverage gap that reads as "the
    hub was down" when it was not.
    """

    @ffnAgentAction("capture-prompt-record")
    @app.post("/api/workflow/{sContainerId}/prompt-record/capture")
    @ffnDeclareCarrierMode(S_CARRIER_MODE_B_LOCK_HELD)
    async def fdictCapturePromptRecord(
        sContainerId: str, requestHttp: Request, bAutomatic: bool = False,
    ):
        dictCtx["require"](sContainerId)
        dictWorkflow = fdictRequireWorkflow(
            dictCtx["workflows"], sContainerId,
        )
        dictRecord = _fdictPromptRecordOf(dictWorkflow)
        if dictRecord.get("bEnabled") is not True:
            raise HTTPException(409, "The Prompt Record is not enabled.")
        _fsContextAbsolutePath(dictWorkflow)
        dictRegistry = _fdictCaptureRegistry(requestHttp.app.state)
        sName = fsContainerNameForId(dictCtx["docker"], sContainerId)
        dictInFlight = _fdictCaptureInFlightOrNone(dictRegistry, sName)
        if dictInFlight is not None and bAutomatic:
            return _fdictPausedCapture("another Prompt Record capture")
        if dictInFlight is None:
            dictInFlight = _fdictStartCapture(
                dictRegistry, sName,
                asyncio.get_running_loop().create_task(
                    _fdictRunTheCapturePhases(
                        dictCtx, sContainerId, dictWorkflow, requestHttp,
                    ),
                ),
            )
        dictSummary = await _fdictAwaitCaptureOrReportRunning(dictInFlight)
        dictSummary["bPendingReview"] = (
            dictRecord.get("bFirstCaptureReviewed") is not True
        )
        return dictSummary


def _fdictPausedCapture(sPausedBy):
    """Return the typed answer of an automatic pass that stood down."""
    return {"bPaused": True, "sPausedBy": sPausedBy}


def _fdictCaptureRegistry(appState):
    """Return the hub's ``{sContainerName: in-flight capture}`` map.

    Keyed by container NAME, like every other container-scoped map on
    the hub, so a caller naming the container by id and one naming it
    by name cannot start two passes side by side.
    """
    dictRegistry = getattr(appState, "dictPromptRecordCaptures", None)
    if dictRegistry is None:
        dictRegistry = {}
        appState.dictPromptRecordCaptures = dictRegistry
    return dictRegistry


def _fdictCaptureInFlightOrNone(dictRegistry, sName):
    """Return the container's running capture, or ``None``."""
    dictInFlight = dictRegistry.get(sName)
    if dictInFlight is None or dictInFlight["taskCapture"].done():
        return None
    return dictInFlight


def _fdictStartCapture(dictRegistry, sName, taskCapture):
    """Register a started capture task; it settles itself when done.

    The registry holds the strong reference that keeps a pass nobody is
    waiting for from being garbage-collected, and the settlement reads
    the task's exception so a pass that fails after its requester has
    gone is logged rather than lost.
    """
    dictInFlight = {
        "taskCapture": taskCapture,
        "sStartedAtUtc": datetime.now(timezone.utc).isoformat(),
    }
    dictRegistry[sName] = dictInFlight

    def fnSettleTheCapture(taskDone):
        if dictRegistry.get(sName) is dictInFlight:
            del dictRegistry[sName]
        if not taskDone.cancelled() and taskDone.exception() is not None:
            logger.warning(
                "Prompt Record capture for %s failed: %s",
                sName, taskDone.exception(),
            )

    taskCapture.add_done_callback(fnSettleTheCapture)
    return dictInFlight


async def _fdictAwaitCaptureOrReportRunning(dictInFlight):
    """Return the pass's summary, or say it is still running.

    ``asyncio.wait`` never cancels the task it waits on, so a pass that
    outlives this request keeps going and lands its results.
    """
    taskCapture = dictInFlight["taskCapture"]
    setDone, _ = await asyncio.wait(
        {taskCapture}, timeout=F_CAPTURE_ANSWER_SECONDS,
    )
    if setDone:
        return dict(taskCapture.result())
    return {
        "bPaused": False,
        "bStillRunning": True,
        "sRunningSinceUtc": dictInFlight["sStartedAtUtc"],
        "sDetail": (
            "A Prompt Record capture is still running (started "
            + dictInFlight["sStartedAtUtc"] + "). The host is working, "
            "not unreachable: a first pass over a long history takes "
            "minutes, and it lands its results by itself. "
            "view-prompt-record-status shows when it has finished."
        ),
    }


async def _fdictRunTheCapturePhases(
    dictCtx, sContainerId, dictWorkflow, requestHttp,
):
    """List under the drain, sanitize outside it, land under it.

    Sanitizing is the expensive phase -- seconds per megabyte of
    transcript -- and it only reads, so it holds no lock. Holding the
    drain through it once kept every write route on the container
    waiting for as long as the agent kept talking, because each turn
    grew the transcript the next pass had to rescan.
    """
    from .. import promptRecordManager
    from ..routeContext import ffilesForWorkflow
    filesRepo = ffilesForWorkflow(dictCtx, sContainerId, dictWorkflow)
    connectionDocker = dictCtx["docker"]

    def fdictListTheTranscripts(supervisor=None):
        del supervisor
        return promptRecordManager.fdictListContainerTranscripts(
            connectionDocker, sContainerId,
        )

    def fdictSanitizeTheNewLines(dictListing):
        return promptRecordManager.fdictSanitizeNewTranscriptLines(
            connectionDocker, sContainerId, filesRepo, dictListing,
            dictWorkflow["sProjectRepoPath"],
            _flistGatherSessionSecrets(dictCtx, sContainerId),
        )

    dictListing = await _fgenericRunCapturePhaseUnderTheDrain(
        sContainerId, requestHttp, "prompt-record-list",
        fdictListTheTranscripts,
    )
    dictSanitized = await asyncio.to_thread(
        fdictSanitizeTheNewLines, dictListing,
    )

    def fdictLandTheSessions(supervisor=None):
        del supervisor
        return promptRecordManager.fdictLandSanitizedSessions(
            filesRepo, dictSanitized,
        )

    dictSummary = await _fgenericRunCapturePhaseUnderTheDrain(
        sContainerId, requestHttp, "prompt-record-capture",
        fdictLandTheSessions,
    )
    dictSummary["bPaused"] = False
    return dictSummary


async def _fgenericRunCapturePhaseUnderTheDrain(
    sContainerId, requestHttp, sTarget, fnWorker,
):
    """Run one short capture phase under the drain (mode b).

    Returns the worker's result. Nothing is carried back because
    neither phase raises an HTTPException -- the route's one refusal
    is decided in the handler, before any carrier exists. Anything
    escaping the landing phase leaves a partially written transcript
    set and poisons, which is correct.

    The journal target is the compile-time constant the caller passes,
    never a transcript path or any part of a captured prompt: this
    route's whole subject matter is text that may contain secrets, and
    the journal is an on-disk record with a different lifetime from the
    sanitized transcript.
    """
    from .. import commitCarrier
    dictLaneTuple = fdictRequireLaneTupleForCommit(
        requestHttp, sContainerId, "The Prompt Record capture",
    )
    dictOutcome = await commitCarrier.fdictRunLockHeldMutation(
        requestHttp.app.state, dictLaneTuple["sContainerName"],
        sContainerId, dictLaneTuple, "helper", sTarget, fnWorker,
    )
    return dictOutcome["result"]


def _fnRegisterPromptRecordApprove(app, dictCtx):
    """Register POST .../prompt-record/approve-first-capture.

    Excluded from the agent catalog: the review gate exists so a
    human confirms what the sanitizer produced before it is treated
    as publishable — the agent must never approve publication of its
    own transcript.
    """

    @app.post(
        "/api/workflow/{sContainerId}/prompt-record/"
        "approve-first-capture"
    )
    @ffnDeclareCarrierMode(S_CARRIER_MODE_A_SYNCHRONOUS)
    async def fdictApproveFirstCapture(
        sContainerId: str, requestHttp: Request,
    ):
        dictCtx["require"](sContainerId)
        dictWorkflow = fdictRequireWorkflow(
            dictCtx["workflows"], sContainerId,
        )
        dictRecord = _fdictPromptRecordOf(dictWorkflow)
        if dictRecord.get("bEnabled") is not True:
            raise HTTPException(409, "The Prompt Record is not enabled.")
        dictRecord["bFirstCaptureReviewed"] = True
        fdictCommitWorkflowSave(
            dictCtx, sContainerId, dictWorkflow, requestHttp,
            "The first-capture approval",
        )
        return {"dictPromptRecord": dictRecord}


def _fnRegisterPromptRecordStatus(app, dictCtx):
    """Register GET .../prompt-record/status."""
    from .. import promptRecordManager
    from ..routeContext import ffilesForWorkflow

    @ffnAgentAction("view-prompt-record-status")
    @app.get("/api/workflow/{sContainerId}/prompt-record/status")
    async def fdictPromptRecordStatus(sContainerId: str):
        dictCtx["require"](sContainerId)
        dictWorkflow = fdictRequireWorkflow(
            dictCtx["workflows"], sContainerId,
        )
        _fsContextAbsolutePath(dictWorkflow)
        filesRepo = ffilesForWorkflow(dictCtx, sContainerId, dictWorkflow)
        dictIndex = promptRecordManager.fdictLoadIndex(filesRepo)
        dictRecord = _fdictPromptRecordOf(dictWorkflow)
        from .. import attributionLog
        listFlags = attributionLog.flistLoadFlags(filesRepo)
        dictProvenance = _fdictProvenanceOf(dictWorkflow)
        return {
            "dictPromptRecord": dictRecord,
            "listCaptures": dictIndex["listCaptures"],
            "listCoverageIntervals": dictIndex["listCoverageIntervals"],
            "iSessionsOutsideProject": dictIndex["iSessionsOutsideProject"],
            "sCaptureRunningSinceUtc": _fsCaptureRunningSinceOrEmpty(
                app.state,
                fsContainerNameForId(dictCtx["docker"], sContainerId),
            ),
            "bChainIntact": promptRecordManager.fbVerifyCaptureChain(
                dictIndex,
            ),
            "listTamperedSessions":
                promptRecordManager.flistVerifyCapturedFiles(
                    filesRepo, dictIndex,
                ),
            "sReviewSample": _fsReviewSample(filesRepo, dictIndex),
            "dictSupervision": dict(
                dictProvenance.get("dictSupervision") or {},
            ),
            "listSupervisionFlags": listFlags,
            "bFlagChainIntact": attributionLog.fbVerifyFlagChain(
                listFlags,
            ),
        }


def _fsCaptureRunningSinceOrEmpty(appState, sName):
    """Return when the container's running capture started, or ``''``."""
    dictInFlight = _fdictCaptureInFlightOrNone(
        _fdictCaptureRegistry(appState), sName,
    )
    return "" if dictInFlight is None else dictInFlight["sStartedAtUtc"]


def _fsReviewSample(filesRepo, dictIndex):
    """Return the head of the most recent sanitized session, or ''."""
    from ..promptRecordManager import (
        S_PROMPT_RECORD_SESSIONS_DIRECTORY,
    )
    listCaptures = dictIndex.get("listCaptures") or []
    if not listCaptures:
        return ""
    sRelPath = posixpath.join(
        S_PROMPT_RECORD_SESSIONS_DIRECTORY,
        listCaptures[-1]["sSessionFileName"],
    )
    try:
        sText = filesRepo.fsReadText(sRelPath)
    except (OSError, FileNotFoundError):
        return ""
    return "\n".join(sText.split("\n")[:40])


def _fnRegisterSupervisionConfigure(app, dictCtx):
    """Register POST .../supervision/configure.

    Excluded from the agent catalog: the supervised party must never
    switch its own supervision on or off. Requires the Prompt Record
    to be enabled and reviewed first — Supervised is the rung above
    Recorded, not a parallel toggle.
    """

    @app.post("/api/workflow/{sContainerId}/supervision/configure")
    @ffnDeclareCarrierMode(S_CARRIER_MODE_A_SYNCHRONOUS)
    async def fdictConfigureSupervision(
        sContainerId: str, dictBody: dict, requestHttp: Request,
    ):
        dictCtx["require"](sContainerId)
        dictWorkflow = fdictRequireWorkflow(
            dictCtx["workflows"], sContainerId,
        )
        bEnabled = dictBody.get("bEnabled") is True
        _fnRefuseSupervisionOnHost(sContainerId, bEnabled)
        dictRecord = _fdictPromptRecordOf(dictWorkflow)
        if bEnabled and not (
            dictRecord.get("bEnabled") is True
            and dictRecord.get("bFirstCaptureReviewed") is True
        ):
            raise HTTPException(
                409, "Supervised mode requires the Prompt Record to "
                "be enabled and its first capture reviewed.",
            )
        dictProvenance = _fdictProvenanceOf(dictWorkflow)
        dictSupervision = dict(
            dictProvenance.get("dictSupervision") or {},
        )
        dictSupervision["bEnabled"] = bEnabled
        if bEnabled and not dictSupervision.get("sEnabledAtUtc"):
            dictSupervision["sEnabledAtUtc"] = datetime.now(
                timezone.utc,
            ).isoformat()
        dictProvenance["dictSupervision"] = dictSupervision
        fdictCommitWorkflowSave(
            dictCtx, sContainerId, dictWorkflow, requestHttp,
            "The Supervised-mode setting",
        )
        return {"dictSupervision": dictSupervision}


def _fnRefuseSupervisionOnHost(sContainerId, bEnabled):
    """Refuse to ENTER Supervised mode on a host project.

    The flag is permanent and the event log is hash-chained, so a
    workflow that entered Supervised mode wrongly cannot be cleaned up
    afterwards -- which is exactly why this refuses at the door rather
    than tidying later. Supervision claims every change has a recorded
    cause, and on the host the researcher's own editor, git and IDE
    change files without the hub ever seeing them.

    Turning supervision OFF is always allowed: an unsupervised project
    claims nothing, so there is nothing to protect.
    """
    from vaibify.config.registryManager import fbIsHostProject
    if not bEnabled or not fbIsHostProject(sContainerId):
        return
    raise HTTPException(
        409, "Supervised mode is unavailable for a project that runs "
        "on this machine. Its claim is that every change has a "
        "recorded cause, and vaibify can only make that claim where it "
        "mediates every path to the files. Create a containerized "
        "project to use Supervised mode.",
    )


def _fnRegisterEndSupervisionOnHost(app, dictCtx):
    """Register POST .../supervision/end-on-host.

    The ONE mutation a Supervised host workflow is permitted, and the
    reason ``routeScope`` refuses the others: it is the way out. The
    transition is recorded in the append-only attribution log BEFORE
    the flag is cleared, so the record survives even if the save that
    follows fails -- an event saying supervision ended is honest about
    a workflow whose flag is still set; a cleared flag with no event
    would be a supervised period that quietly stopped being recorded.

    Excluded from the agent catalog with its siblings: the supervised
    party must never end its own supervision.
    """
    from ..routeContext import ffilesForWorkflow

    @app.post("/api/workflow/{sContainerId}/supervision/end-on-host")
    @ffnDeclareCarrierMode(S_CARRIER_MODE_A_SYNCHRONOUS)
    async def fdictEndSupervisionOnHost(
        sContainerId: str, requestHttp: Request,
    ):
        from vaibify.config.registryManager import fbIsHostProject
        from .. import attributionLog
        dictWorkflow = fdictRequireWorkflow(
            dictCtx["workflows"], sContainerId,
        )
        if not fbIsHostProject(sContainerId):
            raise HTTPException(
                409, "This project runs in a container, where "
                "Supervised mode is honest. Use the ordinary "
                "supervision setting to turn it off.",
            )
        if not attributionLog.fbSupervisionEnabled(dictWorkflow):
            raise HTTPException(
                409, "Supervised mode is not on for this workflow.",
            )
        attributionLog.fnAppendAttributionEvent(
            ffilesForWorkflow(dictCtx, sContainerId, dictWorkflow),
            dictWorkflow, attributionLog.S_SUPERVISION_ENDED_CHANNEL,
            "hub",
            "Supervised mode ended: the workflow was opened as a host "
            "project, where vaibify cannot attribute every change.",
        )
        dictProvenance = _fdictProvenanceOf(dictWorkflow)
        dictSupervision = dict(
            dictProvenance.get("dictSupervision") or {},
        )
        dictSupervision["bEnabled"] = False
        dictSupervision["sEndedOnHostAtUtc"] = datetime.now(
            timezone.utc,
        ).isoformat()
        dictProvenance["dictSupervision"] = dictSupervision
        fdictCommitWorkflowSave(
            dictCtx, sContainerId, dictWorkflow, requestHttp,
            "Ending Supervised mode on the host",
        )
        return {"dictSupervision": dictSupervision}


def _fsValidatePersonalLayerStatus(dictBody):
    """Return the declared status string or raise HTTP 400."""
    if not isinstance(dictBody, dict):
        raise HTTPException(
            400, "Personal-layer declaration must be an object.",
        )
    sStatus = str(dictBody.get("sStatus") or "")
    if sStatus not in SET_PERSONAL_LAYER_STATUSES:
        raise HTTPException(
            400, "sStatus must be one of: "
            + ", ".join(sorted(SET_PERSONAL_LAYER_STATUSES)) + ".",
        )
    return sStatus


def _fnRegisterDeclarePersonalLayer(app, dictCtx):
    """Register POST /api/workflow/{sContainerId}/personal-layer/declare.

    Answering the question — with ANY of the three statuses — is what
    the Level 2 criterion requires; disclosure is never required, and
    ``declared-private`` with zero hash commitments is a fully valid
    answer. User-only in the catalog: like the other L2 consent
    moments, the statement about the researcher's private
    configuration must come from the researcher.
    """

    @ffnAgentAction("declare-personal-layer")
    @app.post("/api/workflow/{sContainerId}/personal-layer/declare")
    @ffnDeclareCarrierMode(S_CARRIER_MODE_A_SYNCHRONOUS)
    async def fdictDeclarePersonalLayer(
        sContainerId: str, dictBody: dict, requestHttp: Request,
    ):
        dictCtx["require"](sContainerId)
        dictWorkflow = fdictRequireWorkflow(
            dictCtx["workflows"], sContainerId,
        )
        sStatus = _fsValidatePersonalLayerStatus(dictBody)
        dictProvenance = _fdictProvenanceOf(dictWorkflow)
        dictLayer = dict(
            dictProvenance.get(S_PERSONAL_LAYER_KEY) or {},
        )
        dictLayer["sStatus"] = sStatus
        dictLayer["sDeclaredIso"] = datetime.now(
            timezone.utc,
        ).isoformat()
        if "dictHashCommitment" in dictBody:
            if sStatus != "declared-private":
                raise HTTPException(
                    400, "Hash commitments only accompany the "
                    "'declared-private' status.",
                )
            listCommitments = list(
                dictLayer.get("listHashCommitments") or [],
            )
            try:
                listCommitments.append(
                    fdictValidateHashCommitment(
                        dictBody["dictHashCommitment"],
                    ),
                )
            except ValueError as error:
                raise HTTPException(400, str(error))
            dictLayer["listHashCommitments"] = listCommitments
        if "listIncludedPaths" in dictBody:
            if sStatus != "included":
                raise HTTPException(
                    400, "listIncludedPaths only accompanies the "
                    "'included' status.",
                )
            try:
                dictLayer["listIncludedPaths"] = (
                    flistValidateIncludedPaths(
                        dictBody["listIncludedPaths"],
                    )
                )
            except ValueError as error:
                raise HTTPException(400, str(error))
        dictProvenance[S_PERSONAL_LAYER_KEY] = dictLayer
        fdictCommitWorkflowSave(
            dictCtx, sContainerId, dictWorkflow, requestHttp,
            "The personal-layer declaration",
        )
        return {"dictPersonalLayer": dictLayer}


def _fnRegisterHashPersonalLayerFile(app, dictCtx):
    """Register POST .../personal-layer/hash (researcher-only).

    Reads a HOST file at the researcher's dictBody and returns its
    SHA-256 commitment; nothing is persisted. Excluded from the
    agent-action catalog AND guarded against the agent token lane at
    the route itself: an agent-reachable variant would hand a
    compromised in-container agent a hash oracle over host files.
    """
    import asyncio

    # separate-authority, not typed-read. This route reaches the
    # container NOT AT ALL: it reads a file on the researcher's own
    # machine and returns a hash, persisting nothing. `typed-read`
    # would be doubly wrong -- it claims container reads through the
    # typed adapter, of which this makes none, and any reader takes it
    # to mean "the route is harmless", which is the opposite of the
    # concern here. What governs it is a separate authority: the
    # agent-lane rejection on the first line, without which a
    # compromised in-container agent would hold a hash oracle over the
    # researcher's home directory, plus fdictComputeHashCommitment's own
    # host-path handling. Ruling 2026-08-05, same reasoning as
    # fileRoutes' pull route.
    @app.post("/api/workflow/{sContainerId}/personal-layer/hash")
    @ffnDeclareCarrierMode(S_CARRIER_SEPARATE_AUTHORITY)
    async def fdictHashPersonalLayerFile(
        sContainerId: str, dictBody: dict, requestHttp: Request,
    ):
        fnRejectAgentTokenLane(requestHttp)
        dictCtx["require"](sContainerId)
        fdictRequireWorkflow(dictCtx["workflows"], sContainerId)
        sLabel = str(dictBody.get("sLabel") or "").strip()
        if not sLabel:
            raise HTTPException(
                400, "A hash commitment needs a non-empty sLabel.",
            )
        try:
            dictCommitment = await asyncio.to_thread(
                fdictComputeHashCommitment,
                str(dictBody.get("sHostPath") or ""), sLabel,
            )
        except ValueError as error:
            raise HTTPException(400, str(error))
        except OSError:
            # OSError text can embed the full path; a fixed message
            # keeps the path out of the response.
            raise HTTPException(400, "Could not read the file.")
        return {"dictHashCommitment": dictCommitment}


def fnRegisterAll(app, dictCtx):
    """Register all Replay-axis routes."""
    _fnRegisterDeclareAiModel(app, dictCtx)
    _fnRegisterRemoveAiModel(app, dictCtx)
    _fnRegisterUpdateAiModel(app, dictCtx)
    _fnRegisterDeclarePersonalLayer(app, dictCtx)
    _fnRegisterHashPersonalLayerFile(app, dictCtx)
    _fnRegisterReadProjectContext(app, dictCtx)
    _fnRegisterUpdateProjectContext(app, dictCtx)
    _fnRegisterContextTemplate(app, dictCtx)
    _fnRegisterContextImport(app, dictCtx)
    _fnRegisterPromptRecordConfigure(app, dictCtx)
    _fnRegisterPromptRecordCapture(app, dictCtx)
    _fnRegisterPromptRecordApprove(app, dictCtx)
    _fnRegisterPromptRecordStatus(app, dictCtx)
    _fnRegisterSupervisionConfigure(app, dictCtx)
    _fnRegisterEndSupervisionOnHost(app, dictCtx)
