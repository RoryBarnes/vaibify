"""Agent Council HTTP routes: campaign lifecycle, persistence, event polling.

Phase 3 of the Agent Council (design/agentCouncil.md sections 7, 10, 11,
16, 21). These routes convene, observe, answer, stop, accept and delete
planning councils. They own no execution: the paid runner turn is driven
by the council registry (a separate authority, section 9.3), and the
campaign record is persisted to host application-data OUTSIDE the
repository (section 7.3). Every route here is therefore governed by those
app-owned authorities, never the commit carrier — which is exactly what
the ``separate-authority`` carrier declaration records.

THREE THINGS THIS MODULE ENFORCES, each an invariant named in section 21:

- **Container-only.** A council needs a container to build a runner from,
  so every route refuses a host project through
  ``fnRefuseContainerOnlyForHostProject`` (409 with the ``host-mode``
  marker), keyed on ``fbIsHostProject`` and NEVER ``fbIsProject`` — a
  promoted host Project has no container. The ordering is the contract:
  the container lease is enforced first by ``ContainerAwareRoute`` before
  the handler runs, then the handler branches on the mode, then requires
  the daemon. ``terminalRoutes.py`` is the worked example.
- **Browser-only.** Starting paid work, answering a council, stopping,
  accepting a plan and deleting a campaign are human decisions, and the
  reads expose researcher prompts and private deliberation, so every
  route rejects the in-container agent token lane explicitly. The
  mutating routes are additionally listed in
  ``SET_INTENTIONALLY_EXCLUDED_PATHS`` so the fail-closed agent gate
  refuses them by catalog too.
- **Server-minted identity.** Campaign ids, participant ids, event
  sequence numbers and storage paths are minted by the server; the
  request models carry only the researcher's question, participants and
  answers, with explicit length and enumeration limits.
"""

__all__ = ["fnRegisterAll"]

import asyncio
import posixpath

from fastapi import HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field, field_validator

from vaibify.docker import dockerConnection

from .. import agentCouncilCampaign
from .. import agentCouncilController
from .. import agentCouncilDockerGateway
from .. import agentCouncilRegistry
from .. import agentCouncilResolution
from .. import agentCouncilStore
from ..councilRouteGuards import (
    I_MAX_RESPONSE_LENGTH,
    S_COUNCIL_CAPABILITY,
    fdictCampaignStore,
    flistTrackedDirectoryNames,
    fsResolveDominantRepositoryPath,
    fdictControllerState,
    fdictCouncilRegistry,
    fdictBuildCredentialStagers,
    ffnBuildCredentialStager,
    ffnBuildImageResolver,
    fgenericSubmitMapped,
    fdictReadProjectLoginState,
    fjsonRequireCampaign,
    fnRefuseRunnerBackendUnlessEnabled,
    fnRefuseStartWithoutAProjectLogin,
    ftResolveCouncilPrincipal,
)
from ..pipelineServer import (
    WORKSPACE_ROOT,
    fdictRequireWorkflow,
    fsContainerNameForId,
)
from ..routeContext import (
    fnRefuseContainerOnlyForHostProject,
    fnRejectAgentTokenLane,
    S_UNAVAILABLE_IN_HOST_MODE,
    S_UNAVAILABLE_UNTIL_CREDENTIAL_EVIDENCE,
    S_UNAVAILABLE_SNAPSHOT_TOO_LARGE,
    S_UNAVAILABLE_NO_DOMINANT_DIRECTORY,
)
from ..routeScope import (
    ffnDeclareCarrierMode,
    S_CARRIER_MODE_B_LOCK_HELD,
    S_CARRIER_SEPARATE_AUTHORITY,
)

# The provider vocabulary a start request may name. Claude ONLY
# (remediation R7/R9): Codex has no reviewed adapter — its feasibility
# work is a separate follow-up — and advertising an adapter-less
# provider convenes a campaign that can never run. An unrecognised
# provider is refused at validation.
from .. import agentCouncilProviderRegistry
from .. import agentCouncilReadiness
from .. import agentCouncilSnapshotScope

SET_ALLOWED_PROVIDERS = agentCouncilProviderRegistry.SET_COUNCIL_PROVIDERS

I_MAX_QUESTION_LENGTH = 20000
I_MAX_MODEL_LENGTH = 200
I_MAX_ROLE_LENGTH = 2000
I_MAX_PARTICIPANTS = 8
I_MIN_PARTICIPANTS = 2


class CouncilParticipantRequest(BaseModel):
    """One participant's provider, requested model and optional role."""

    sProvider: str = Field(min_length=1, max_length=64)
    sRequestedModel: str = Field(min_length=1, max_length=I_MAX_MODEL_LENGTH)
    sRole: str = Field(default="", max_length=I_MAX_ROLE_LENGTH)

    @field_validator("sProvider")
    @classmethod
    def fsValidateProvider(cls, sProvider):
        """Refuse a provider outside the reviewed capability vocabulary."""
        if sProvider not in SET_ALLOWED_PROVIDERS:
            raise ValueError(
                f"provider '{sProvider}' has no reviewed council adapter")
        return sProvider

    @field_validator("sRequestedModel")
    @classmethod
    def fsValidateRequestedModel(cls, sModel):
        """Refuse a model id that is not a plain id."""
        return agentCouncilProviderRegistry.fsValidateModelId(sModel)


class CouncilStartRequest(BaseModel):
    """Body for convening a planning council (section 6.3).

    ``dictSettings`` carries the convene form's council settings; the
    campaign module's bounded settings validator is the authority (an
    unknown key or an out-of-range value answers 400), so the route
    adds no second vocabulary.
    """

    sQuestion: str = Field(min_length=1, max_length=I_MAX_QUESTION_LENGTH)
    # The researcher's own name for this council. Blank derives one
    # from the question; a collision with an existing name gains a
    # numeric suffix as best-effort disambiguation (the store does not
    # enforce uniqueness — sCampaignId stays the only identity).
    sCampaignName: str = Field(
        default="",
        max_length=agentCouncilCampaign.I_MAX_CAMPAIGN_NAME_LENGTH)
    listParticipants: list[CouncilParticipantRequest] = Field(
        min_length=I_MIN_PARTICIPANTS, max_length=I_MAX_PARTICIPANTS)
    iChairbotIndex: int = Field(default=0, ge=0, lt=I_MAX_PARTICIPANTS)
    dictSettings: dict = Field(default_factory=dict)
    # Which tracked directory this council is about, when the project
    # tracks several and no workflow pins one. A BASENAME, validated
    # against the tracked set server-side; never a path from a client.
    sProjectDirectory: str = Field(default="", max_length=255)
    # Oversized files the researcher reviewed and chose to leave out of
    # the snapshot. Bounded by the number the pre-flight can name, and
    # honoured by the capture ONLY for a member that would otherwise
    # have refused, so this list can never quietly curate a repository.
    listExcludedPaths: list[str] = Field(
        default_factory=list,
        max_length=dockerConnection.I_REPOSITORY_WEIGHT_LARGEST_FILES)
    # Implementation councils only: which completed planning council
    # this one implements. The SEED — the accepted plan document — is
    # loaded server-side from that campaign's sealed artifact, never
    # from client text.
    sCampaignKind: str = Field(default="planning", max_length=32)
    sSourceCampaignId: str = Field(default="", max_length=128)
    # What the snapshot copies: "wholeDirectory" or "gitTracked". Empty
    # means this project's remembered choice, else the whole directory.
    sSnapshotScope: str = Field(default="", max_length=32)


class CouncilDecisionAnswer(BaseModel):
    """One answer to one decision point of a blocking-question gate."""

    sDecisionId: str = Field(min_length=1, max_length=128)
    listQuestionIds: list[str] = Field(default_factory=list, max_length=64)
    sAnswerText: str = Field(min_length=1, max_length=I_MAX_RESPONSE_LENGTH)


class CouncilRespondRequest(BaseModel):
    """Body for answering a council's blocking question (section 6.5).

    ``sResponseText`` remains the whole answer as prose and is what a
    flat gate sends. ``listDecisionAnswers`` is the per-decision form:
    when present the SERVER composes the prose from it, so the two can
    never disagree about what the researcher said.

    ``sResearcherComment`` is the researcher's own remark ABOUT the
    decisions, distinct from any answer to one. It needs its own field
    precisely because the composition above overwrites
    ``sResponseText`` whenever per-decision answers are present: a
    comment carried in that field would be silently discarded on every
    grouped gate, which is the shape of control this codebase treats as
    a defect. Optional, because a comment is not an answer and the gate
    must not start demanding one.
    """

    sResponseText: str = Field(min_length=1, max_length=I_MAX_RESPONSE_LENGTH)
    listDecisionAnswers: list[CouncilDecisionAnswer] = Field(
        default_factory=list, max_length=128)
    sResearcherComment: str = Field(
        default="", max_length=I_MAX_RESPONSE_LENGTH)


class CouncilGrantRoundRequest(BaseModel):
    """Body for the exhausted-round exit that grants a fresh budget."""

    iGrantedRounds: int = Field(default=1, ge=1, le=10)


class CouncilObjectionDisposition(BaseModel):
    """One objection's researcher disposition: resolve or override."""

    sAction: str = Field(pattern="^(resolve|override)$")
    sText: str = Field(default="", max_length=I_MAX_RESPONSE_LENGTH)


class CouncilResolveObjectionsRequest(BaseModel):
    """Body for the exhausted-round exit that disposes every objection."""

    dictDispositionByObjectionId: dict[str, CouncilObjectionDisposition] = (
        Field(default_factory=dict))


class CouncilRejectRequest(BaseModel):
    """Body for rejecting/archiving the candidate."""

    sReasonText: str = Field(default="", max_length=I_MAX_RESPONSE_LENGTH)


class CouncilRetryRequest(BaseModel):
    """Body for retrying a failed phase.

    ``bClearStopRequest`` mirrors resume's: a stop requested before
    the failure would archive the retried campaign the moment its
    drive starts, so the clear must be the researcher's explicit,
    recorded choice.

    ``iMaximumOutputBytesPerTurn`` raises THIS campaign's output budget
    before the phase re-runs. Retry is otherwise a promise the product
    cannot keep for the failure it is most often offered against: a
    turn killed at the output cap will be killed again at the same cap,
    so an unchanged retry spends paid work to reproduce a known
    outcome. Zero leaves the campaign's budget alone.
    """

    bClearStopRequest: bool = False
    iMaximumOutputBytesPerTurn: int = 0


class CouncilResumeRequest(BaseModel):
    """Body for resuming a crashed deliberation.

    ``bClearStopRequest`` is the researcher's explicit answer to the
    one choice resume surfaces (continuation plan 4.2.5): a stop
    requested before the crash was a decision about THAT run, and a
    resumed record that kept the flag would archive itself instantly.
    The clear is recorded as a researcher decision, never silent.
    """

    bClearStopRequest: bool = False


# Acceptance takes NO body (remediation R3): what lands in plan.md is
# the council's own server-held candidate, accepted through the
# engine's planReady gate — caller-supplied plan text was the accept
# bypass the review flagged, and the review gate is the researcher
# READING the candidate, not retyping it.


def _fdictBuildEvent(sEventKind, sTurnId="", sDetail=""):
    """Build a display event; the store stamps its sequence number.

    ``sEventKind`` because the ENGINE'S shape is the authority
    (remediation R6): the ring holds engine events and route events in
    one stream, and the frontend reads a single field name.
    """
    return {"sEventKind": sEventKind, "sTurnId": sTurnId,
            "sDetail": sDetail}


def _fbCampaignHasLiveWork(dictRegistry, sCampaignId):
    """Report whether a campaign has any live turn, reservation or request.

    Reads the registry dict directly, the same way the idle watchdog
    reads ``dictContainerOwners`` — the registry is a plain dict, and a
    per-campaign view of it is a read, not a second authority.
    """
    if any(sCid == sCampaignId
           for sCid, _ in dictRegistry["setTurnsInFlight"]):
        return True
    if any(dictReservation["sCampaignId"] == sCampaignId
           and dictReservation["sStatus"]
           in agentCouncilRegistry.SET_LIVE_RESERVATION_STATUSES
           for dictReservation
           in dictRegistry["dictReservationsById"].values()):
        return True
    return any(
        dictRequest["sCampaignId"] == sCampaignId
        and dictRequest["sStatus"] == agentCouncilRegistry.S_API_REQUEST_ACTIVE
        for dictRequest in dictRegistry["dictApiRequestsById"].values())


def _fnRefuseLaunchWhileCampaignBusy(dictControllerState, dictRegistry,
                                     sCampaignId):
    """Refuse a deliberation launch while the campaign has live work."""
    if agentCouncilController.fbCampaignDriveIsLive(
            dictControllerState, sCampaignId) or _fbCampaignHasLiveWork(
            dictRegistry, sCampaignId):
        raise HTTPException(
            409, "a turn is already in flight for this council")


def _ffnBuildSnapshotCapture(dictCtx, requestHttp, sContainerId,
                             sProjectRepoPath, sCampaignId, sName,
                             listExcludedPaths=None, dictSnapshotScope=None,
                             bReserveWorkingSpace=True):
    """Build the closure that captures the snapshot under the project lock.

    The bounded project lock (design section 9.2) is the commit
    carrier's mode-(b) drain: the capture window holds the container's
    mutation lock, so the snapshot never races a run or a sync the
    researcher just launched — and the capture's git identity reads run
    ADMITTED in the worker thread rather than tripping the enforced
    lane's refusal (the live controller lane caught exactly that). A
    coherence refusal is an EXPECTED answer decided before anything
    was half-written, so it is carried back as a value and re-raised
    outside the carrier — never through the failed-worker settlement
    that would quarantine a working container.
    """
    from .. import agentCouncilCapacity
    from .. import agentCouncilContext
    from .. import commitCarrier

    # Resolved ONCE, here, so the capture enforces exactly the bounds
    # the pre-flight advertised. Resolving it again inside the worker
    # would let a daemon restart between the two make the button's
    # promise and the capture's refusal disagree.
    dictBounds = agentCouncilCapacity.fdictResolveCouncilCapacity(
        dictCtx.get("docker"), bReserveWorkingSpace=bReserveWorkingSpace)

    async def _fdictCaptureUnderProjectLock():
        dictLaneTuple = commitCarrier.fdictBuildLaneTupleFromRequest(
            requestHttp.app.state, sContainerId, requestHttp)
        if dictLaneTuple is None:
            raise HTTPException(
                403, "the snapshot capture could not be bound to the "
                "container's owner record")

        def _fdictCaptureWorker(supervisor):
            try:
                return {
                    "bRefused": False,
                    "dictManifest":
                        agentCouncilContext.fdictCaptureProjectContextSnapshot(
                            dictCtx["docker"], sContainerId,
                            sProjectRepoPath, sCampaignId,
                            fdictCampaignStore(requestHttp)[
                                "sDurableStoreRoot"],
                            dictBounds=dictBounds,
                            listExcludedPaths=listExcludedPaths,
                            dictSnapshotScope=dictSnapshotScope),
                }
            except agentCouncilContext.SnapshotRefusedError as error:
                return {"bRefused": True, "sRefusalReason": str(error)}

        dictOutcome = await commitCarrier.fdictRunLockHeldMutation(
            requestHttp.app.state, sName, sContainerId, dictLaneTuple,
            "helper", "council-snapshot-capture", _fdictCaptureWorker)
        dictCaptured = dictOutcome["result"]
        if dictCaptured["bRefused"]:
            raise HTTPException(409, dictCaptured["sRefusalReason"])
        return dictCaptured["dictManifest"]

    return _fdictCaptureUnderProjectLock


def _fnDrainCampaignWork(dictRegistry, sCampaignId):
    """Retire every live turn and interrupt every active request for a campaign.

    The human-pause guarantee (section 15.3): a stop leaves no live turn
    or active API request behind. Runner reservations are destroyed
    through the registry's shutdown drain and the integration stop path;
    Phase 3 creates no runner, so retiring the turn-in-flight record is
    what a stop must undo here.
    """
    for tTurnKey in list(dictRegistry["setTurnsInFlight"]):
        if tTurnKey[0] == sCampaignId:
            agentCouncilRegistry.fnRetireTurnInFlight(
                dictRegistry, sCampaignId, tTurnKey[1])
    for dictRequest in dictRegistry["dictApiRequestsById"].values():
        if (dictRequest["sCampaignId"] == sCampaignId
                and dictRequest["sStatus"]
                == agentCouncilRegistry.S_API_REQUEST_ACTIVE):
            agentCouncilRegistry.fnSettleApiRequest(
                dictRegistry, dictRequest["sRequestId"],
                agentCouncilRegistry.S_API_REQUEST_INTERRUPTED)


def _fsResolveChairbotId(listParticipants, iChairbotIndex):
    """Return the chosen chairbot's minted id, or refuse an out-of-range index."""
    if iChairbotIndex >= len(listParticipants):
        raise HTTPException(
            400, "the chairbot index is outside the participant list")
    return listParticipants[iChairbotIndex]["sParticipantId"]


def _fsetCampaignProviders(dictCampaign):
    """Return the reviewed providers selected by one campaign."""
    return {
        dictParticipant["sProvider"]
        for dictParticipant in dictCampaign.get("listParticipants", [])
    }


def _fdictCreateCampaignFromRequest(request, dictProjectIdentity,
                                    saExistingNames=None,
                                    sSeedPlanDocument=""):
    """Build a draft campaign record from a validated start request.

    ``saExistingNames`` are the names already taken in this project, so
    the composer can guarantee the listing shows no two rows a person
    cannot tell apart. Passed in rather than read here: the store is the
    route's to reach, and this stays a pure record builder.
    """
    listParticipants = [
        agentCouncilCampaign.fdictCreateParticipant(
            requestParticipant.sProvider,
            requestParticipant.sRequestedModel,
            requestParticipant.sRole,
        )
        for requestParticipant in request.listParticipants
    ]
    sChairbotId = _fsResolveChairbotId(
        listParticipants, request.iChairbotIndex)
    try:
        return agentCouncilCampaign.fdictCreateCampaign(
            request.sQuestion, listParticipants,
            dictSettings=request.dictSettings or None,
            sChairbotParticipantId=sChairbotId,
            dictProjectIdentity=dictProjectIdentity,
            sCampaignName=agentCouncilCampaign.fsComposeUniqueCampaignName(
                request.sCampaignName, request.sQuestion, saExistingNames),
            sCampaignKind=request.sCampaignKind,
            sSeedPlanDocument=sSeedPlanDocument,
            sSourceCampaignId=request.sSourceCampaignId,
        )
    except agentCouncilCampaign.CouncilConfigurationError as error:
        raise HTTPException(400, str(error))


def _fdictResolveRequestedScope(sRequestedScope, sName, sProjectRepoPath):
    """Return the convene's scope: the request's, remembered, or whole.

    Re-validated at every start by the capture itself, which observes
    the tree in this scope before copying anything.
    """
    try:
        if sRequestedScope:
            return agentCouncilSnapshotScope.fdictComposeSnapshotScope(
                sRequestedScope)
    except agentCouncilSnapshotScope.SnapshotScopeError as error:
        raise HTTPException(400, str(error))
    return (agentCouncilSnapshotScope.fdictReadRememberedScope(
        sName, sProjectRepoPath)
        or agentCouncilSnapshotScope.fdictComposeSnapshotScope(
            agentCouncilSnapshotScope.S_SCOPE_WHOLE_DIRECTORY))


def _fnRegisterCapabilities(app, dictCtx):
    """Register GET /api/agent-councils/{sContainerId}/capabilities."""

    @app.get("/api/agent-councils/{sContainerId}/capabilities")
    @ffnDeclareCarrierMode(S_CARRIER_SEPARATE_AUTHORITY)
    async def fdictReportCapabilities(
        sContainerId: str, requestHttp: Request,
        bWeighTrackedScope: bool = False,
    ):
        """Report what the council button can do, off the event loop.

        Asked on every open, so the git-tracked weighing, whose cost
        grows with the project, runs only when a click asks for it.
        """
        fnRejectAgentTokenLane(requestHttp)
        sName = fsContainerNameForId(dictCtx.get("docker"), sContainerId)
        from vaibify.config.registryManager import fbIsHostProject
        if fbIsHostProject(sName):
            return _fdictHostModeCapabilities()
        dictCtx["require"](sContainerId)
        dictCapabilities = await _fdictContainerCapabilities(
            dictCtx, sContainerId)
        # The snapshot pre-flight no longer waits for credentials: size
        # is the free question and is asked first (plan section D), so
        # a researcher who has not yet consented still learns whether
        # the repository fits before spending anything on a test.
        bCredentialAuthorized = dictCapabilities["bAvailable"]
        if dictCapabilities["sUnavailableIn"] != "image-unresolvable":
            await asyncio.to_thread(
                _fnApplySnapshotFeasibility, dictCtx, requestHttp,
                sContainerId, dictCapabilities, bWeighTrackedScope)
        agentCouncilReadiness.fnApplyCouncilReadiness(
            dictCapabilities, bCredentialAuthorized)
        return dictCapabilities


def _fnApplySnapshotFeasibility(dictCtx, requestHttp, sContainerId,
                                dictCapabilities, bWeighTrackedScope=True):
    """Downgrade capabilities when the repo could never be snapshotted.

    Reported through the SAME bAvailable/sReason pair every other
    refusal uses, so the toolbar explains it with the machinery it
    already has rather than growing a second unavailable-shaped
    concept. A probe failure is NOT a refusal — the authoritative
    bounds still run at capture — so an unreadable repo leaves the
    capability as it was rather than blocking a council over a probe.
    """
    from .. import agentCouncilContext
    # Resolving WHICH repository is not part of the probe, so its
    # refusals are not swallowed with the probe's. "I cannot tell which
    # directory this project is about" must reach the toolbar — caught
    # here, it left the button enabled and the researcher discovered it
    # at convene, which is the failure this whole pre-flight exists to
    # prevent.
    sProjectRepoPath = (dictCtx.get("workflows") or {}).get(
        sContainerId, {}).get("sProjectRepoPath", "")
    if not sProjectRepoPath:
        # Several tracked directories is a QUESTION, not a refusal: the
        # candidates are published so the convene form can ask. The
        # pre-flight is skipped in that case because there is no single
        # repository to weigh yet.
        listCandidates = sorted(
            flistTrackedDirectoryNames(dictCtx, sContainerId))
        if len(listCandidates) > 1:
            dictCapabilities["listCandidateDirectories"] = listCandidates
            return
        try:
            sProjectRepoPath = fsResolveDominantRepositoryPath(
                dictCtx, sContainerId)
        except HTTPException as errorRefusal:
            dictCapabilities["bAvailable"] = False
            dictCapabilities["sUnavailableIn"] = (
                S_UNAVAILABLE_NO_DOMINANT_DIRECTORY)
            dictCapabilities["sReason"] = str(errorRefusal.detail)
            return
    try:
        dictFeasibility = agentCouncilContext.fdictAssessSnapshotFeasibility(
            dictCtx["docker"], sContainerId, sProjectRepoPath)
    except agentCouncilSnapshotScope.T_UNREADABLE_PROBE_ERRORS:
        return
    dictCapabilities["dictSnapshotFeasibility"] = dictFeasibility
    # A repository whose ONLY problem is named oversized files is not
    # unavailable — it is a choice the researcher has not made yet, and
    # blocking the button would hide the modal that offers the choice.
    # The count and total bounds stay hard for the whole directory; the
    # git-tracked scope is weighed next and may turn the wall into a
    # choice (agentCouncilSnapshotScope.fnApplyTrackedScopeOffer).
    if not dictFeasibility["bFits"] and not dictFeasibility[
            "bResolvableByExcludingFiles"]:
        dictCapabilities["bAvailable"] = False
        dictCapabilities["sUnavailableIn"] = S_UNAVAILABLE_SNAPSHOT_TOO_LARGE
        dictCapabilities["sReason"] = dictFeasibility["sReason"]
    agentCouncilSnapshotScope.fnApplyTrackedScopeOffer(
        dictCtx["docker"], sContainerId,
        fsContainerNameForId(dictCtx.get("docker"), sContainerId),
        sProjectRepoPath, dictCapabilities,
        bWeighTrackedScope=bWeighTrackedScope)


def _fnRegisterSnapshotFeasibility(app, dictCtx):
    """Register GET /api/agent-councils/{sContainerId}/snapshot-feasibility."""

    @app.get("/api/agent-councils/{sContainerId}/snapshot-feasibility")
    @ffnDeclareCarrierMode(S_CARRIER_SEPARATE_AUTHORITY)
    async def fdictReportSnapshotFeasibility(
        sContainerId: str, requestHttp: Request, sProjectDirectory: str = "",
    ):
        """Weigh ONE candidate directory, on demand.

        Separate from the capabilities poll on purpose. A toolkit
        container tracks many repositories — one live project tracks
        nine — and weighing all of them on every poll would spend a
        metadata walk per repository per few seconds to answer a
        question nobody asked. The convene form asks this once per
        candidate when it opens, so the cost is paid where the
        researcher is actually choosing.
        """
        fnRejectAgentTokenLane(requestHttp)
        sName = fsContainerNameForId(dictCtx.get("docker"), sContainerId)
        from vaibify.config.registryManager import fbIsHostProject
        if fbIsHostProject(sName):
            raise HTTPException(
                409, "host projects have no container to snapshot")
        dictCtx["require"](sContainerId)
        from .. import agentCouncilContext

        def fdictWeighTheDirectory():
            sProjectRepoPath = fsResolveDominantRepositoryPath(
                dictCtx, sContainerId, sProjectDirectory)
            return agentCouncilContext.fdictAssessSnapshotFeasibility(
                dictCtx["docker"], sContainerId, sProjectRepoPath)

        try:
            return await asyncio.to_thread(fdictWeighTheDirectory)
        except (OSError, ValueError, KeyError) as errorProbe:
            # A probe failure is NOT a refusal — the authoritative
            # bounds still run at capture — so it answers "unknown"
            # rather than blocking a council over an unreadable walk.
            raise HTTPException(
                503, "this directory could not be weighed "
                f"({errorProbe.__class__.__name__}); the snapshot bounds "
                "are still enforced when you convene") from errorProbe


def _fdictHostModeCapabilities():
    """Report the council as unavailable in host mode, with the marker.

    Reports rather than refuses (section 10.1) so the toolbar can explain
    itself instead of failing on click; the machine-readable marker is
    the same one the container-only refusal carries.
    """
    return {
        "bAvailable": False,
        "sUnavailableIn": S_UNAVAILABLE_IN_HOST_MODE,
        "sReason": (
            f"{S_COUNCIL_CAPABILITY} applies only to containerized "
            "projects. This project runs directly on this machine and "
            "has no container to build a runner from."
        ),
        "sCouncilReadiness": agentCouncilReadiness.S_BLOCKED,
        "listProviders": [],
    }


async def _fdictContainerCapabilities(dictCtx, sContainerId):
    """Report the real runner-backend availability (remediation R7/R10).

    ``bAvailable`` is the credential-enablement evaluation AGAINST the
    project's resolved immutable image identity — the same comparison
    start makes — never an unconditional True and never an image-blind
    optimism that start would immediately contradict. A project whose
    image cannot be resolved reports disabled with that reason. The
    reason travels with the answer so the toolbar can explain itself
    instead of failing on click. Each provider in SET_ALLOWED_PROVIDERS is
    reported with its own enablement; no adapter-less provider appears.
    """
    from .. import agentCouncilCredentialGate
    try:
        sImageIdentity = await ffnBuildImageResolver(
            dictCtx, sContainerId)()
        sImageFailure = ""
    except HTTPException as error:
        sImageIdentity = ""
        sImageFailure = str(error.detail)
    listProviders = []
    dictLoginExpiries = {}
    for sProvider in sorted(SET_ALLOWED_PROVIDERS):
        dictEnablement = (
            {"bEnabled": False, "sReason": sImageFailure,
             "dictRecord": None}
            if sImageFailure else
            agentCouncilCredentialGate.fdictEvaluateCredentialEnablement(
                sProvider, sImageIdentity))
        dictContract = (
            agentCouncilProviderRegistry.fdictBuildProviderCapability(
                sProvider, dictEnablement.get("dictRecord"),
                dictEnablement["bEnabled"]))
        dictLogin = await asyncio.to_thread(
            fdictReadProjectLoginState, dictCtx, sContainerId, sProvider)
        dictLoginExpiries[sProvider] = dictLogin["iExpiresAtEpochMilliseconds"]
        listProviders.append({
            "sProvider": sProvider,
            "sBackend": dictContract["sBackend"],
            "bAvailable": dictEnablement["bEnabled"],
            "sReason": dictEnablement["sReason"],
            "sCredentialState": dictEnablement.get("sState", ""),
            "bHasProjectLogin": dictLogin["bHasLogin"],
            "sLoginProblem": dictLogin["sLoginProblem"],
            "dictModelDiscovery": dictContract["dictModelDiscovery"],
        })
    listEnabled = [dictProvider for dictProvider in listProviders
                   if dictProvider["bAvailable"]]
    sReason = "" if listEnabled else "; ".join(
        f"{dictProvider['sProvider']}: {dictProvider['sReason']}"
        for dictProvider in listProviders)
    return {
        "bAvailable": bool(listEnabled),
        # A shut gate the researcher can OPEN, marked as such. The two
        # mode markers mean "never here"; this one means "here is the
        # thing to go and do", and only that third case earns
        # instructions in the toolbar's explanation.
        "sUnavailableIn": (
            "" if listEnabled else "image-unresolvable" if sImageFailure
            else S_UNAVAILABLE_UNTIL_CREDENTIAL_EVIDENCE),
        "sReason": sReason,
        "listProviders": listProviders,
        "dictLoginExpiresAtEpochMilliseconds": dictLoginExpiries,
        "iLoginExpiresAtEpochMilliseconds": dictLoginExpiries.get(
            "claude", 0),
    }


def _fnRegisterListCouncils(app, dictCtx):
    """Register GET /api/agent-councils/{sContainerId}."""

    @app.get("/api/agent-councils/{sContainerId}")
    @ffnDeclareCarrierMode(S_CARRIER_SEPARATE_AUTHORITY)
    async def fdictListCouncils(sContainerId: str, requestHttp: Request,
                                sProjectDirectory: str = ""):
        sName, sProjectRepoPath = ftResolveCouncilPrincipal(
            dictCtx, requestHttp, sContainerId, sProjectDirectory)
        return {
            "listCampaigns": agentCouncilStore.flistSummariseCampaigns(
                fdictCampaignStore(requestHttp),
                fbSelectCampaign=lambda dictCampaign:
                    agentCouncilCampaign.fbCampaignMatchesPrincipal(
                        dictCampaign, sName, sProjectRepoPath)),
        }


def _fnRegisterGetCouncil(app, dictCtx):
    """Register GET /api/agent-councils/{sContainerId}/{sCampaignId}."""

    @app.get("/api/agent-councils/{sContainerId}/{sCampaignId}")
    @ffnDeclareCarrierMode(S_CARRIER_SEPARATE_AUTHORITY)
    async def fdictGetCouncil(
        sContainerId: str, sCampaignId: str, requestHttp: Request,
        sProjectDirectory: str = "",
    ):
        sName, sProjectRepoPath = ftResolveCouncilPrincipal(
            dictCtx, requestHttp, sContainerId, sProjectDirectory, sCampaignId)
        dictStore = fdictCampaignStore(requestHttp)
        jsonCampaign = fjsonRequireCampaign(
            dictStore, sCampaignId, sName, sProjectRepoPath)
        jsonCampaign.update(await asyncio.to_thread(
            _fdictComputeBaselineStaleness, dictCtx, dictStore,
            sContainerId, sProjectRepoPath, sCampaignId))
        # The "runner may exist" surface (remediation R4): quarantined
        # reservations are read through the gateway's registry-only
        # view — no daemon is consulted on this read path.
        dictGatewayView = (
            agentCouncilDockerGateway.fdictCreateCouncilDockerGateway(
                None, fdictCouncilRegistry(requestHttp)))
        listQuarantined = (
            agentCouncilDockerGateway.flistDescribeQuarantinedReservations(
                dictGatewayView, sCampaignId))
        jsonCampaign["listQuarantinedRunners"] = listQuarantined
        # Derived on READ, never stored on the gate. The grouping is a
        # pure function of the questions, the plan and the roster, so
        # recomputing it cannot go stale — and it applies to a campaign
        # already sitting at a gate, which a value written at gate-open
        # would have missed.
        jsonCampaign["listGateDecisions"] = (
            agentCouncilResolution.flistGroupGateQuestionsIntoDecisions(
                jsonCampaign))
        jsonCampaign["listHeldQuestions"] = (
            agentCouncilResolution.flistDescribeHeldQuestions(jsonCampaign))
        # Charter clause 6's notes channel, derived on read for the
        # same reason the decision grouping is: the notes are already
        # in the turn records, and a campaign sitting at a gate right
        # now must gain them without a re-run.
        jsonCampaign["listGateNotes"] = (
            agentCouncilResolution.flistDescribeNotedFindings(jsonCampaign))
        # What the record supports (the stopping point) and what is
        # actually live in this process — the pair the panel needs to
        # tell "deliberating" from "crashed and resumable" without
        # guessing. The listing shows the first; only the hub knows
        # the second.
        # The STORE-AWARE derivation, same as the listing: a lost
        # provenance sidecar is a store fact the pure record cannot
        # see, and the detail view must not offer an action the list
        # already called unusable.
        jsonCampaign["dictStoppingPoint"] = (
            agentCouncilStore.fdictDescribeStoredStoppingPoint(
                dictStore, sCampaignId))
        dictControllerState = fdictControllerState(requestHttp)
        jsonCampaign["bDeliberationLive"] = (
            sCampaignId in dictControllerState["dictCampaignRuntime"]
            or agentCouncilController.fbCampaignDriveIsLive(
                dictControllerState, sCampaignId))
        # Overwrites the engine's raw record deliberately: the stored key
        # says what the engine believed, this says what the reader is
        # entitled to believe, and only the second should reach a screen.
        jsonCampaign["dictPhaseInFlight"] = (
            agentCouncilResolution.fdictDescribeActivePhase(jsonCampaign))
        return {
            "dictCampaign": jsonCampaign,
            "listQuarantinedRunners": listQuarantined,
        }


def _fdictComputeBaselineStaleness(dictCtx, dictStore, sContainerId,
                                   sProjectRepoPath, sCampaignId):
    """Compare the project's CURRENT identity to the sealed snapshot's.

    The real stale-baseline producer (remediation R12): the snapshot
    manifest recorded the typed-read head sha and porcelain digest at
    capture (the SAME ``gitWorktreeIdentities`` observation the
    coherence check took), and this re-runs that declared read against
    the live repository. A typed read is the only container touch this
    poll-path comparison may make — every council route is a DECLARED
    carrier lane, so a general git exec here would (rightly) refuse at
    the mutation funnel. Three honest answers — fresh (False), stale
    (True, with what moved), and UNKNOWN (None) when there is no
    manifest, the manifest predates the baseline fields, or the
    repository cannot be read; unknown is never dressed up as fresh.
    """
    import json as moduleJson
    import os
    from .. import agentCouncilContext
    sManifestPath = os.path.join(
        dictStore["sDurableStoreRoot"], sCampaignId, "snapshot",
        "manifest.json")
    if not os.path.isfile(sManifestPath):
        return {"bPlanningBaselineStale": None,
                "sPlanningBaselineSummary": "no sealed snapshot manifest"}
    try:
        with open(sManifestPath, encoding="utf-8") as fileManifest:
            jsonManifest = moduleJson.load(fileManifest)
        if not jsonManifest.get("sBaselineHeadSha") and not (
                jsonManifest.get("sBaselinePorcelainDigest")):
            return {"bPlanningBaselineStale": None,
                    "sPlanningBaselineSummary":
                        "the sealed manifest predates the baseline "
                        "identity fields"}
        dictObservation = (
            agentCouncilSnapshotScope.fdictObserveForStaleness(
                dictCtx["docker"], sContainerId, sProjectRepoPath,
                jsonManifest.get("dictSnapshotScope"),
                agentCouncilContext.ftFindExcludedComponent))
        if not dictObservation.get("bSuccess"):
            raise RuntimeError(
                dictObservation.get("sReason") or "observation failed")
    except Exception as error:
        return {"bPlanningBaselineStale": None,
                "sPlanningBaselineSummary":
                    "the baseline comparison could not run "
                    f"({type(error).__name__})"}
    bCommitMoved = (dictObservation.get("sHeadSha", "")
                    != jsonManifest.get("sBaselineHeadSha"))
    bTreeMoved = (dictObservation.get("sPorcelainDigest", "")
                  != jsonManifest.get("sBaselinePorcelainDigest"))
    # The porcelain digest never hashes worktree bytes, so a dirty
    # file whose CONTENT changed again moves only the per-path
    # identity digest; compared whenever the manifest recorded one.
    sBaselineContentDigest = jsonManifest.get(
        "sBaselinePathIdentitiesDigest")
    bContentMoved = bool(sBaselineContentDigest) and (
        agentCouncilContext.fsComputePathIdentitiesDigest(
            dictObservation.get("dictPathIdentities") or {})
        != sBaselineContentDigest)
    if not bCommitMoved and not bTreeMoved and not bContentMoved:
        return {"bPlanningBaselineStale": False,
                "sPlanningBaselineSummary": ""}
    listMoved = []
    if bCommitMoved:
        listMoved.append(
            "the commit moved from "
            f"{jsonManifest.get('sBaselineHeadSha')} to "
            f"{dictObservation.get('sHeadSha') or '(none)'}")
    if bTreeMoved:
        listMoved.append("the working tree changed")
    if bContentMoved and not bTreeMoved:
        listMoved.append("file contents changed")
    return {"bPlanningBaselineStale": True,
            "sPlanningBaselineSummary": "; ".join(listMoved)}


def _fnRegisterPollEvents(app, dictCtx):
    """Register GET /api/agent-councils/{sContainerId}/{sCampaignId}/events."""

    @app.get("/api/agent-councils/{sContainerId}/{sCampaignId}/events")
    @ffnDeclareCarrierMode(S_CARRIER_SEPARATE_AUTHORITY)
    async def fdictPollEvents(
        sContainerId: str, sCampaignId: str, requestHttp: Request,
        iAfter: int = 0, sProjectDirectory: str = "",
    ):
        sName, sProjectRepoPath = ftResolveCouncilPrincipal(
            dictCtx, requestHttp, sContainerId, sProjectDirectory, sCampaignId)
        if iAfter < 0:
            raise HTTPException(400, "iAfter must not be negative")
        fjsonRequireCampaign(
            fdictCampaignStore(requestHttp), sCampaignId, sName,
            sProjectRepoPath)
        dictEvents = agentCouncilStore.fdictCollectCampaignEvents(
            fdictCampaignStore(requestHttp), sCampaignId, iAfter)
        if dictEvents is None:
            raise HTTPException(404, f"no council campaign '{sCampaignId}'")
        return dictEvents


def _fnRegisterEarlierEvents(app, dictCtx):
    """Register GET .../{sCampaignId}/events/earlier: page back on disk.

    The poll's window holds the newest 500 events; the campaign's
    durable event log holds all of them. Each page is a bounded read
    backwards from a byte cursor the previous page returned
    (``agentCouncilEventLog``), so an old page costs what a new one does.
    """

    @app.get("/api/agent-councils/{sContainerId}/{sCampaignId}/events/earlier")
    @ffnDeclareCarrierMode(S_CARRIER_SEPARATE_AUTHORITY)
    async def fdictPageEarlierEvents(
        sContainerId: str, sCampaignId: str, requestHttp: Request,
        iBeforeOffset: int = -1, iMaximum: int = 200,
        sProjectDirectory: str = "",
    ):
        sName, sProjectRepoPath = ftResolveCouncilPrincipal(
            dictCtx, requestHttp, sContainerId, sProjectDirectory, sCampaignId)
        fjsonRequireCampaign(
            fdictCampaignStore(requestHttp), sCampaignId, sName,
            sProjectRepoPath)
        dictPage = await asyncio.to_thread(
            agentCouncilStore.fdictCollectEarlierCampaignEvents,
            fdictCampaignStore(requestHttp), sCampaignId, iBeforeOffset,
            iMaximum)
        if dictPage is None:
            raise HTTPException(404, f"no council campaign '{sCampaignId}'")
        return dictPage


def _fsLoadAcceptedPlanSeed(dictStore, sSourceCampaignId, sName,
                            sProjectRepoPath):
    """Load the sealed accepted plan an implementation council implements.

    Server-side only, from the source campaign's own artifact: the
    source must belong to the SAME principal (a foreign campaign's
    plan is not this project's to implement) and must be ACCEPTED —
    the seed is the reviewed deliverable, so a draft, gate, or failed
    campaign has nothing to implement yet.
    """
    if not sSourceCampaignId:
        raise HTTPException(
            400, "an implementation council names the completed "
            "planning council it implements")
    jsonSource = agentCouncilStore.fjsonGetCampaignRecord(
        dictStore, sSourceCampaignId)
    if jsonSource is None:
        raise HTTPException(
            404, f"no planning council '{sSourceCampaignId}' to implement")
    if not agentCouncilCampaign.fbCampaignMatchesPrincipal(
            jsonSource, sName, sProjectRepoPath):
        raise HTTPException(
            409, "the source council belongs to a different project or "
            "repository")
    # ACCEPTED, or accepted-and-already-handed-to-an-implementation
    # council. Requiring planAccepted alone made the FIRST implementation
    # council a one-way door: convening one moves the source to
    # awaitingImplementation, so a researcher whose implementation
    # council then failed could never implement that plan again and the
    # refusal told them to "accept the plan first" about a plan they had
    # already accepted (reported live 2026-08-30). The artifact the seed
    # reads is the same sealed plan in both states; what differs is only
    # whether an implementation has been attempted before.
    if jsonSource.get("sState") not in (
            agentCouncilCampaign.S_STATE_PLAN_ACCEPTED,
            agentCouncilCampaign.S_STATE_AWAITING_IMPLEMENTATION):
        raise HTTPException(
            409, "only an accepted plan can be implemented; review and "
            "accept the plan first")
    sSealedPlan = agentCouncilStore.fsReadAcceptedPlanText(
        dictStore, sSourceCampaignId)
    if sSealedPlan.strip() and sSealedPlan.strip() != (
            agentCouncilStore.S_CREDENTIAL_REDACTION_MARKER):
        return sSealedPlan
    # An accepted campaign whose artifact file is gone (host app-data
    # cleaned by hand), or holds nothing but the redaction marker (an
    # artifact written before redaction worked by span): recompose from
    # the record — the same composer acceptance used, over the same
    # durable record. A council is never seeded with the marker alone.
    return agentCouncilController.fsComposePlanMarkdown(
        jsonSource, jsonSource.get("dictCandidatePlan") or {})


def _fnRegisterStartCouncil(app, dictCtx):
    """Register POST /api/agent-councils/{sContainerId}/start."""

    @app.post("/api/agent-councils/{sContainerId}/start")
    @ffnDeclareCarrierMode(S_CARRIER_SEPARATE_AUTHORITY,
                           S_CARRIER_MODE_B_LOCK_HELD)
    async def fdictStartCouncil(
        sContainerId: str, request: CouncilStartRequest,
        requestHttp: Request,
    ):
        # The ONLY route that passes a chosen directory: convening is
        # where the campaign's repo is decided. Every other council
        # route resolves the same principal to MATCH an existing
        # campaign, and must not be able to re-point one.
        sName, sProjectRepoPath = ftResolveCouncilPrincipal(
            dictCtx, requestHttp, sContainerId, request.sProjectDirectory)
        dictStore = fdictCampaignStore(requestHttp)
        dictRegistry = fdictCouncilRegistry(requestHttp)
        sSeedPlanDocument = ""
        if request.sCampaignKind == (
                agentCouncilCampaign.S_CAMPAIGN_KIND_IMPLEMENTATION):
            sSeedPlanDocument = _fsLoadAcceptedPlanSeed(
                dictStore, request.sSourceCampaignId, sName,
                sProjectRepoPath)
        dictCampaign = _fdictCreateCampaignFromRequest(
            request,
            {
                **agentCouncilCampaign.DICT_EMPTY_PROJECT_IDENTITY,
                "sResourceName": sName,
                "sProjectRepoPath": sProjectRepoPath,
            },
            saExistingNames=[
                dictSummary.get("sCampaignName", "")
                for dictSummary
                in agentCouncilStore.flistSummariseCampaigns(
                    dictStore,
                    fbSelectCampaign=lambda dictOther:
                        agentCouncilCampaign.fbCampaignMatchesPrincipal(
                            dictOther, sName, sProjectRepoPath))],
            sSeedPlanDocument=sSeedPlanDocument)
        dictCampaign["dictSnapshotScope"] = _fdictResolveRequestedScope(
            request.sSnapshotScope, sName, sProjectRepoPath)

        dictControllerState = fdictControllerState(requestHttp)
        sCampaignId = dictCampaign["sCampaignId"]

        async def _fdictExecuteStart():
            # The image resolves BEFORE the credential gate so the
            # evidence record's image pin is always compared, and both
            # run before the campaign registers — a refusal here leaves
            # no record at all (the launch itself is transactional
            # about the record it registers below).
            sImageReference = await ffnBuildImageResolver(
                dictCtx, sContainerId)()
            setProviders = _fsetCampaignProviders(dictCampaign)
            fnRefuseRunnerBackendUnlessEnabled(
                sImageReference, setProviders)
            await asyncio.to_thread(
                fnRefuseStartWithoutAProjectLogin, dictCtx, sContainerId,
                setProviders)
            _fnRefuseLaunchWhileCampaignBusy(
                dictControllerState, dictRegistry, sCampaignId)
            agentCouncilCampaign.fnTransitionCampaignState(
                dictCampaign, agentCouncilCampaign.S_STATE_PLANNING,
                "researcher convened the council")
            agentCouncilStore.fdictRegisterStartedCampaign(
                dictStore, dictCampaign)
            dictLaunched = (
                await agentCouncilController.fdictLaunchCampaignDeliberation(
                    dictControllerState, dictStore, dictRegistry,
                    sCampaignId,
                    _ffnBuildSnapshotCapture(
                        dictCtx, requestHttp, sContainerId,
                        sProjectRepoPath, sCampaignId, sName,
                        request.listExcludedPaths,
                        dictCampaign["dictSnapshotScope"],
                        bReserveWorkingSpace=(
                            dictCampaign["dictSettings"]["sExecutionPermission"]
                            != agentCouncilCampaign.S_EXECUTION_READ_ONLY)),
                    sImageReference,
                    ftStageRunnerCredential=fdictBuildCredentialStagers(
                        dictCtx, sContainerId, setProviders,
                        sImageReference)))
            agentCouncilSnapshotScope.fnRememberScope(
                sName, sProjectRepoPath, dictCampaign["dictSnapshotScope"])
            agentCouncilStore.fdictAppendCampaignEvent(
                dictStore, sCampaignId,
                _fdictBuildEvent("campaignStarted", dictLaunched["sTurnId"]))
            return {
                "sCampaignId": sCampaignId,
                "sTurnId": dictLaunched["sTurnId"],
                "dictCampaign": agentCouncilStore.fjsonGetCampaignRecord(
                    dictStore, sCampaignId),
            }

        return await fgenericSubmitMapped(
            dictControllerState, sCampaignId,
            agentCouncilController.S_COMMAND_START, _fdictExecuteStart)


async def _fdictBuildRebuildMaterials(dictCtx, dictControllerState,
                                      sContainerId, sCampaignId,
                                      dictStore=None):
    """Build runtime-rebuild materials when the hub restarted, else None.

    While a runtime is live the common case pays nothing. When it died
    with the hub, continuing IS paid provider work relaunching, so the
    rebuild passes the SAME gates start passes, in the same order: the
    immutable image resolves first so the evidence record's pin is
    always compared, then the credential gate, then the login-presence
    probe. The check is advisory — commands serialize per campaign, so
    a runtime appearing between this check and execution just means the
    materials go unused.
    """
    if dictControllerState["dictCampaignRuntime"].get(
            sCampaignId) is not None:
        return None
    jsonCampaign = agentCouncilStore.fjsonGetCampaignRecord(
        dictStore, sCampaignId) if dictStore is not None else None
    setProviders = _fsetCampaignProviders(jsonCampaign or {})
    sImageReference = await ffnBuildImageResolver(dictCtx, sContainerId)()
    fnRefuseRunnerBackendUnlessEnabled(sImageReference, setProviders)
    await asyncio.to_thread(
        fnRefuseStartWithoutAProjectLogin, dictCtx, sContainerId,
        setProviders)
    return {"sImageReference": sImageReference,
            "ftStageRunnerCredential": fdictBuildCredentialStagers(
                dictCtx, sContainerId, setProviders, sImageReference)}


def _fnRegisterResume(app, dictCtx):
    """Register POST /api/agent-councils/{sContainerId}/{sCampaignId}/resume.

    The explicit researcher resume (continuation plan section 4; spec
    amendment 2026-08-26): never unattended, always from a boundary the
    durable attempt record proves coherent. The listing's
    dictStoppingPoint advertised only what the record supports; this
    route re-derives that answer and adds the dynamic refusals the
    listing cannot promise — unsettled reservations, a changed image, a
    corrupt archive, a live peer hub.
    """

    @app.post("/api/agent-councils/{sContainerId}/{sCampaignId}/resume")
    @ffnDeclareCarrierMode(S_CARRIER_SEPARATE_AUTHORITY)
    async def fdictResumeCouncil(
        sContainerId: str, sCampaignId: str,
        request: CouncilResumeRequest, requestHttp: Request,
        sProjectDirectory: str = "",
    ):
        sName, sProjectRepoPath = ftResolveCouncilPrincipal(
            dictCtx, requestHttp, sContainerId, sProjectDirectory, sCampaignId)
        dictStore = fdictCampaignStore(requestHttp)
        dictRegistry = fdictCouncilRegistry(requestHttp)
        dictControllerState = fdictControllerState(requestHttp)

        async def _fdictExecuteResume():
            # Required for its REFUSAL, and its result is deliberately
            # unbound: this rejects a campaign that is not this
            # principal's before anything downstream acts on the name.
            # It used to also supply the campaign's turn budget to the
            # login pre-flight — reading it off a free name raised
            # NameError before the guard could run, so every resume
            # answered 500 and the expired-login refusal this path
            # exists to deliver never reached a researcher
            # (2026-08-29). The budget argument is gone; the guard is
            # not, and dropping the call with it would hand the
            # NameError's blast radius to authorization instead.
            jsonCampaign = fjsonRequireCampaign(
                dictStore, sCampaignId, sName, sProjectRepoPath)
            setProviders = _fsetCampaignProviders(jsonCampaign)
            sImageReference = await ffnBuildImageResolver(
                dictCtx, sContainerId)()
            fnRefuseRunnerBackendUnlessEnabled(
                sImageReference, setProviders)
            await asyncio.to_thread(
                fnRefuseStartWithoutAProjectLogin, dictCtx, sContainerId,
                setProviders)
            dictResumed = (
                await agentCouncilController.fdictResumeCampaignDeliberation(
                    dictControllerState, dictStore, dictRegistry,
                    sCampaignId, sImageReference,
                    ftStageRunnerCredential=fdictBuildCredentialStagers(
                        dictCtx, sContainerId, setProviders,
                        sImageReference),
                    bClearStopRequest=request.bClearStopRequest))
            agentCouncilStore.fdictAppendCampaignEvent(
                dictStore, sCampaignId,
                _fdictBuildEvent("campaignResumed",
                                 dictResumed.get("sTurnId", "")))
            return dictResumed

        return await fgenericSubmitMapped(
            dictControllerState, sCampaignId,
            agentCouncilController.S_COMMAND_RESUME, _fdictExecuteResume)


def _fnRaiseOutputBudgetForRetry(dictStore, sCampaignId, jsonCampaign,
                                 iRequestedBytes):
    """Raise this campaign's per-turn output budget, never lower it.

    RAISE only, deliberately: retry exists to change the condition that
    caused the failure, and quietly shrinking a budget mid-campaign
    would make a later turn fail for a reason the researcher never
    chose. The value is clamped to the same bounds the convene form
    offers, so the retry lane cannot be used to set a budget the
    convene lane refuses.
    """
    if not iRequestedBytes:
        return
    iClamped = agentCouncilCampaign.fiClampTurnOutputCapBytes(
        iRequestedBytes)
    dictSettings = jsonCampaign.setdefault("dictSettings", {})
    iCurrent = agentCouncilCampaign.fiClampTurnOutputCapBytes(
        dictSettings.get("iMaximumOutputBytesPerTurn"))
    if iClamped <= iCurrent:
        return
    dictSettings["iMaximumOutputBytesPerTurn"] = iClamped
    agentCouncilStore.fnCheckpointStoredCampaign(
        dictStore, sCampaignId, jsonCampaign)


def _fnRegisterRetry(app, dictCtx):
    """Register POST /api/agent-councils/{sContainerId}/{sCampaignId}/retry.

    The failed-phase re-run (continuation plan 2.5): the terminating
    attempt is retired into the record — never erased — and the walk
    re-runs its phase. Paid work relaunching, so the same gates as
    start and resume, in the same order.
    """

    @app.post("/api/agent-councils/{sContainerId}/{sCampaignId}/retry")
    @ffnDeclareCarrierMode(S_CARRIER_SEPARATE_AUTHORITY)
    async def fdictRetryCouncil(
        sContainerId: str, sCampaignId: str,
        request: CouncilRetryRequest, requestHttp: Request,
        sProjectDirectory: str = "",
    ):
        sName, sProjectRepoPath = ftResolveCouncilPrincipal(
            dictCtx, requestHttp, sContainerId, sProjectDirectory, sCampaignId)
        dictStore = fdictCampaignStore(requestHttp)
        dictRegistry = fdictCouncilRegistry(requestHttp)
        dictControllerState = fdictControllerState(requestHttp)

        async def _fdictExecuteRetry():
            # Bound for the same reason resume binds it: the budget the
            # login pre-flight compares against is this campaign's.
            jsonCampaign = fjsonRequireCampaign(
                dictStore, sCampaignId, sName, sProjectRepoPath)
            setProviders = _fsetCampaignProviders(jsonCampaign)
            _fnRaiseOutputBudgetForRetry(
                dictStore, sCampaignId, jsonCampaign,
                request.iMaximumOutputBytesPerTurn)
            sImageReference = await ffnBuildImageResolver(
                dictCtx, sContainerId)()
            fnRefuseRunnerBackendUnlessEnabled(
                sImageReference, setProviders)
            await asyncio.to_thread(
                fnRefuseStartWithoutAProjectLogin, dictCtx, sContainerId,
                setProviders)
            dictRetried = (
                await agentCouncilController.fdictRetryCampaignFailedPhase(
                    dictControllerState, dictStore, dictRegistry,
                    sCampaignId, sImageReference,
                    ftStageRunnerCredential=fdictBuildCredentialStagers(
                        dictCtx, sContainerId, setProviders,
                        sImageReference),
                    bClearStopRequest=request.bClearStopRequest))
            agentCouncilStore.fdictAppendCampaignEvent(
                dictStore, sCampaignId,
                _fdictBuildEvent("campaignPhaseRetried",
                                 dictRetried.get("sTurnId", "")))
            return dictRetried

        return await fgenericSubmitMapped(
            dictControllerState, sCampaignId,
            agentCouncilController.S_COMMAND_RETRY, _fdictExecuteRetry)


def _fnRegisterRespond(app, dictCtx):
    """Register POST /api/agent-councils/{sContainerId}/{sCampaignId}/respond."""

    @app.post("/api/agent-councils/{sContainerId}/{sCampaignId}/respond")
    @ffnDeclareCarrierMode(S_CARRIER_SEPARATE_AUTHORITY)
    async def fdictRespond(
        sContainerId: str, sCampaignId: str,
        request: CouncilRespondRequest, requestHttp: Request,
        sProjectDirectory: str = "",
    ):
        sName, sProjectRepoPath = ftResolveCouncilPrincipal(
            dictCtx, requestHttp, sContainerId, sProjectDirectory, sCampaignId)
        dictStore = fdictCampaignStore(requestHttp)
        dictRegistry = fdictCouncilRegistry(requestHttp)

        dictControllerState = fdictControllerState(requestHttp)

        async def _fdictExecuteRespond():
            fjsonRequireCampaign(
                dictStore, sCampaignId, sName, sProjectRepoPath)
            dictContinued = (
                await agentCouncilController
                .fdictContinueCampaignAfterResponse(
                    dictControllerState, dictStore, dictRegistry,
                    sCampaignId, request.sResponseText,
                    [dictAnswer.model_dump()
                     for dictAnswer in request.listDecisionAnswers],
                    sResearcherComment=request.sResearcherComment,
                    dictRebuildMaterials=await _fdictBuildRebuildMaterials(
                        dictCtx, dictControllerState, sContainerId,
                        sCampaignId, dictStore)))
            agentCouncilStore.fdictAppendCampaignEvent(
                dictStore, sCampaignId,
                _fdictBuildEvent("researcherResponded",
                                 dictContinued["sTurnId"]))
            return {"sTurnId": dictContinued["sTurnId"],
                    "dictCampaign": agentCouncilStore.fjsonGetCampaignRecord(
                        dictStore, sCampaignId)}

        return await fgenericSubmitMapped(
            dictControllerState, sCampaignId,
            agentCouncilController.S_COMMAND_RESPOND, _fdictExecuteRespond)


def _fnRegisterRequestPause(app, dictCtx):
    """Register POST .../{sCampaignId}/pause.

    Its own route rather than a flag on request-stop, because the two
    have opposite consequences — a stop ends the campaign, a pause
    leaves it resumable — and a boolean in a shared body is exactly how
    a researcher (or an agent reading the catalog) ends up destroying
    one they meant to keep. No paid work starts here, so none of the
    launch gates apply; the resume that follows pays them all.
    """

    @app.post("/api/agent-councils/{sContainerId}/{sCampaignId}/pause")
    @ffnDeclareCarrierMode(S_CARRIER_SEPARATE_AUTHORITY)
    async def fdictRequestPause(
        sContainerId: str, sCampaignId: str, requestHttp: Request,
        sProjectDirectory: str = "",
    ):
        sName, sProjectRepoPath = ftResolveCouncilPrincipal(
            dictCtx, requestHttp, sContainerId, sProjectDirectory,
            sCampaignId)
        dictStore = fdictCampaignStore(requestHttp)
        dictControllerState = fdictControllerState(requestHttp)

        async def _fdictExecuteRequestPause():
            fjsonRequireCampaign(
                dictStore, sCampaignId, sName, sProjectRepoPath)
            dictPaused = (
                await agentCouncilController.fdictRequestCampaignPause(
                    dictControllerState, dictStore, sCampaignId))
            agentCouncilStore.fdictAppendCampaignEvent(
                dictStore, sCampaignId, _fdictBuildEvent("pauseRequested"))
            return dictPaused

        return await fgenericSubmitMapped(
            dictControllerState, sCampaignId,
            agentCouncilController.S_COMMAND_REQUEST_PAUSE,
            _fdictExecuteRequestPause)


def _fnRegisterRequestStop(app, dictCtx):
    """Register POST .../{sCampaignId}/request-stop."""

    @app.post(
        "/api/agent-councils/{sContainerId}/{sCampaignId}/request-stop")
    @ffnDeclareCarrierMode(S_CARRIER_SEPARATE_AUTHORITY)
    async def fdictRequestStop(
        sContainerId: str, sCampaignId: str, requestHttp: Request,
        sProjectDirectory: str = "",
    ):
        sName, sProjectRepoPath = ftResolveCouncilPrincipal(
            dictCtx, requestHttp, sContainerId, sProjectDirectory, sCampaignId)
        dictStore = fdictCampaignStore(requestHttp)
        dictRegistry = fdictCouncilRegistry(requestHttp)

        dictControllerState = fdictControllerState(requestHttp)

        async def _fdictExecuteRequestStop():
            fjsonRequireCampaign(
                dictStore, sCampaignId, sName, sProjectRepoPath)
            dictStopped = await agentCouncilController.fdictRequestCampaignStop(
                dictControllerState, dictStore, dictRegistry, sCampaignId,
                lambda: _fnDrainCampaignWork(dictRegistry, sCampaignId))
            agentCouncilStore.fdictAppendCampaignEvent(
                dictStore, sCampaignId, _fdictBuildEvent("stopRequested"))
            return dictStopped

        return await fgenericSubmitMapped(
            dictControllerState, sCampaignId,
            agentCouncilController.S_COMMAND_REQUEST_STOP,
            _fdictExecuteRequestStop)


def _fnRegisterExhaustedRoundExits(app, dictCtx):
    """Register the three exhausted-round exit routes (section 5.1).

    Each posts one of the ENGINE'S exit transitions (remediation R6):
    a granted resolution round, a full objection disposition followed
    by one final veto, or rejection. The reject route also serves the
    planReady rejection — the engine's own guard decides which states
    may take it.
    """

    @app.post(
        "/api/agent-councils/{sContainerId}/{sCampaignId}"
        "/grant-resolution-round")
    @ffnDeclareCarrierMode(S_CARRIER_SEPARATE_AUTHORITY)
    async def fdictGrantResolutionRound(
        sContainerId: str, sCampaignId: str,
        request: CouncilGrantRoundRequest, requestHttp: Request,
        sProjectDirectory: str = "",
    ):
        sName, sProjectRepoPath = ftResolveCouncilPrincipal(
            dictCtx, requestHttp, sContainerId, sProjectDirectory, sCampaignId)
        dictStore = fdictCampaignStore(requestHttp)
        dictRegistry = fdictCouncilRegistry(requestHttp)
        dictControllerState = fdictControllerState(requestHttp)

        async def _fdictExecuteGrant():
            fjsonRequireCampaign(
                dictStore, sCampaignId, sName, sProjectRepoPath)
            return await (
                agentCouncilController.fdictGrantCampaignResolutionRound(
                    dictControllerState, dictStore, dictRegistry,
                    sCampaignId, request.iGrantedRounds,
                    dictRebuildMaterials=await _fdictBuildRebuildMaterials(
                        dictCtx, dictControllerState, sContainerId,
                        sCampaignId, dictStore)))

        return await fgenericSubmitMapped(
            dictControllerState, sCampaignId,
            agentCouncilController.S_COMMAND_GRANT_RESOLUTION_ROUND,
            _fdictExecuteGrant)

    @app.post(
        "/api/agent-councils/{sContainerId}/{sCampaignId}"
        "/resolve-objections")
    @ffnDeclareCarrierMode(S_CARRIER_SEPARATE_AUTHORITY)
    async def fdictResolveObjections(
        sContainerId: str, sCampaignId: str,
        request: CouncilResolveObjectionsRequest, requestHttp: Request,
        sProjectDirectory: str = "",
    ):
        sName, sProjectRepoPath = ftResolveCouncilPrincipal(
            dictCtx, requestHttp, sContainerId, sProjectDirectory, sCampaignId)
        dictStore = fdictCampaignStore(requestHttp)
        dictRegistry = fdictCouncilRegistry(requestHttp)
        dictControllerState = fdictControllerState(requestHttp)

        async def _fdictExecuteResolve():
            fjsonRequireCampaign(
                dictStore, sCampaignId, sName, sProjectRepoPath)
            return await (
                agentCouncilController.fdictResolveCampaignObjections(
                    dictControllerState, dictStore, dictRegistry,
                    sCampaignId,
                    {sObjectionId: dictDisposition.model_dump()
                     for sObjectionId, dictDisposition
                     in request.dictDispositionByObjectionId.items()},
                    dictRebuildMaterials=await _fdictBuildRebuildMaterials(
                        dictCtx, dictControllerState, sContainerId,
                        sCampaignId, dictStore)))

        return await fgenericSubmitMapped(
            dictControllerState, sCampaignId,
            agentCouncilController.S_COMMAND_RESOLVE_OBJECTIONS,
            _fdictExecuteResolve)

    @app.post(
        "/api/agent-councils/{sContainerId}/{sCampaignId}"
        "/reject-candidate")
    @ffnDeclareCarrierMode(S_CARRIER_SEPARATE_AUTHORITY)
    async def fdictRejectCandidate(
        sContainerId: str, sCampaignId: str,
        request: CouncilRejectRequest, requestHttp: Request,
        sProjectDirectory: str = "",
    ):
        sName, sProjectRepoPath = ftResolveCouncilPrincipal(
            dictCtx, requestHttp, sContainerId, sProjectDirectory, sCampaignId)
        dictStore = fdictCampaignStore(requestHttp)
        dictRegistry = fdictCouncilRegistry(requestHttp)
        dictControllerState = fdictControllerState(requestHttp)

        async def _fdictExecuteReject():
            fjsonRequireCampaign(
                dictStore, sCampaignId, sName, sProjectRepoPath)
            dictRejected = (
                await agentCouncilController.fdictRejectCampaignCandidate(
                    dictControllerState, dictStore, dictRegistry,
                    sCampaignId, request.sReasonText))
            agentCouncilStore.fdictAppendCampaignEvent(
                dictStore, sCampaignId,
                _fdictBuildEvent("candidateRejected"))
            return dictRejected

        return await fgenericSubmitMapped(
            dictControllerState, sCampaignId,
            agentCouncilController.S_COMMAND_REJECT_CANDIDATE,
            _fdictExecuteReject)


def _fnRegisterAcceptPlan(app, dictCtx):
    """Register POST .../{sCampaignId}/accept-plan."""

    @app.post(
        "/api/agent-councils/{sContainerId}/{sCampaignId}/accept-plan")
    @ffnDeclareCarrierMode(S_CARRIER_SEPARATE_AUTHORITY)
    async def fdictAcceptPlan(
        sContainerId: str, sCampaignId: str, requestHttp: Request,
        sProjectDirectory: str = "",
    ):
        sName, sProjectRepoPath = ftResolveCouncilPrincipal(
            dictCtx, requestHttp, sContainerId, sProjectDirectory, sCampaignId)
        dictStore = fdictCampaignStore(requestHttp)
        dictRegistry = fdictCouncilRegistry(requestHttp)
        dictControllerState = fdictControllerState(requestHttp)

        async def _fdictExecuteAcceptPlan():
            fjsonRequireCampaign(
                dictStore, sCampaignId, sName, sProjectRepoPath)
            dictAccepted = (
                await agentCouncilController.fdictAcceptCampaignPlan(
                    dictControllerState, dictStore, dictRegistry,
                    sCampaignId))
            agentCouncilStore.fdictAppendCampaignEvent(
                dictStore, sCampaignId, _fdictBuildEvent("planAccepted"))
            return dictAccepted

        return await fgenericSubmitMapped(
            dictControllerState, sCampaignId,
            agentCouncilController.S_COMMAND_ACCEPT_PLAN,
            _fdictExecuteAcceptPlan)


def _fsDescribeBaselineStaleness(dictStaleness):
    """Turn the staleness producer's verdict into one document sentence."""
    bStale = dictStaleness.get("bPlanningBaselineStale")
    sSummary = dictStaleness.get("sPlanningBaselineSummary", "")
    if bStale is True:
        return ("the repository has CHANGED since this council's sealed "
                f"baseline ({sSummary}); the plan speaks about the "
                "baseline, not the tree as it stands now")
    if bStale is None:
        return ("the baseline comparison could not run "
                f"({sSummary or 'no verdict'}); treat the repository as "
                "possibly changed since capture")
    return ""


def _fnRegisterPlanMarkdown(app, dictCtx):
    """Register GET /api/agent-councils/{sContainerId}/{sCampaignId}/plan.md.

    The deliverable, always available (continuation plan section 5): a
    council that died at a gate still yields its candidate. The bytes
    come from the ONE composer acceptance uses — for an ACCEPTED
    campaign they are exactly the sealed artifact's bytes, so the
    planArtifactSealed sha256 still identifies what this route serves,
    which is why no staleness sentence may be appended there; an
    unaccepted candidate instead carries the DRAFT watermark and the
    staleness statement in its own text. No candidate answers 404,
    never an empty document.
    """

    @app.get("/api/agent-councils/{sContainerId}/{sCampaignId}/plan.md")
    @ffnDeclareCarrierMode(S_CARRIER_SEPARATE_AUTHORITY)
    async def fresponseReadCouncilPlanMarkdown(
        sContainerId: str, sCampaignId: str, requestHttp: Request,
        sProjectDirectory: str = "",
    ):
        sName, sProjectRepoPath = ftResolveCouncilPrincipal(
            dictCtx, requestHttp, sContainerId, sProjectDirectory, sCampaignId)
        dictStore = fdictCampaignStore(requestHttp)
        jsonCampaign = fjsonRequireCampaign(
            dictStore, sCampaignId, sName, sProjectRepoPath)
        if not jsonCampaign.get("dictCandidatePlan"):
            raise HTTPException(
                404, "this council holds no candidate plan; there is "
                "nothing to render yet")
        bAccepted = jsonCampaign.get("sState") in (
            "planAccepted", "awaitingImplementation")
        sStalenessStatement = ""
        if not bAccepted:
            sStalenessStatement = _fsDescribeBaselineStaleness(
                await asyncio.to_thread(
                    _fdictComputeBaselineStaleness, dictCtx, dictStore,
                    sContainerId, sProjectRepoPath, sCampaignId))
        return PlainTextResponse(
            agentCouncilController.fsComposePlanMarkdown(
                jsonCampaign, jsonCampaign["dictCandidatePlan"],
                sStalenessStatement=sStalenessStatement),
            media_type="text/markdown; charset=utf-8")


def _fnRegisterDeleteCouncil(app, dictCtx):
    """Register DELETE /api/agent-councils/{sContainerId}/{sCampaignId}."""

    @app.delete("/api/agent-councils/{sContainerId}/{sCampaignId}")
    @ffnDeclareCarrierMode(S_CARRIER_SEPARATE_AUTHORITY)
    async def fdictDeleteCouncil(
        sContainerId: str, sCampaignId: str, requestHttp: Request,
        sProjectDirectory: str = "",
    ):
        sName, sProjectRepoPath = ftResolveCouncilPrincipal(
            dictCtx, requestHttp, sContainerId, sProjectDirectory, sCampaignId)
        dictStore = fdictCampaignStore(requestHttp)
        dictRegistry = fdictCouncilRegistry(requestHttp)

        async def _fdictExecuteDelete():
            # Identity resolves BEFORE the live-work refusal: a foreign
            # caller must see the same 404 as an unknown id, never a 409
            # that leaks that the campaign exists and is running.
            fjsonRequireCampaign(dictStore, sCampaignId, sName,
                                  sProjectRepoPath)
            if _fbCampaignHasLiveWork(dictRegistry, sCampaignId):
                raise HTTPException(
                    409, "stop the council before deleting its campaign")
            # The controller half first: refuse a live/launching drive
            # the registry cannot see, release the campaign's egress
            # boundary, and drop the runtime — durable deletion must
            # not strand either.
            await agentCouncilController.fdictDisposeCampaignRuntime(
                fdictControllerState(requestHttp), sCampaignId)
            agentCouncilStore.fbDeleteStoredCampaign(dictStore, sCampaignId)
            return {"bDeleted": True, "sCampaignId": sCampaignId}

        return await fgenericSubmitMapped(
            fdictControllerState(requestHttp), sCampaignId,
            agentCouncilController.S_COMMAND_DELETE, _fdictExecuteDelete)


def fnRegisterAll(app, dictCtx):
    """Register every agent-council route.

    Capabilities and the reads are registered before the parameterized
    ``{sCampaignId}`` routes so ``/capabilities`` is never captured as a
    campaign id.
    """
    _fnRegisterCapabilities(app, dictCtx)
    _fnRegisterSnapshotFeasibility(app, dictCtx)
    _fnRegisterListCouncils(app, dictCtx)
    _fnRegisterStartCouncil(app, dictCtx)
    _fnRegisterPollEvents(app, dictCtx)
    _fnRegisterEarlierEvents(app, dictCtx)
    _fnRegisterRespond(app, dictCtx)
    _fnRegisterResume(app, dictCtx)
    _fnRegisterRetry(app, dictCtx)
    _fnRegisterRequestPause(app, dictCtx)
    _fnRegisterRequestStop(app, dictCtx)
    _fnRegisterExhaustedRoundExits(app, dictCtx)
    _fnRegisterAcceptPlan(app, dictCtx)
    _fnRegisterPlanMarkdown(app, dictCtx)
    _fnRegisterDeleteCouncil(app, dictCtx)
    _fnRegisterGetCouncil(app, dictCtx)
