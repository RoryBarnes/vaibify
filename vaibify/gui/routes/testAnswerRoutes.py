"""Routes by which a test category is answered without generating tests.

Every test category of a step that must be tested is answered: by
tests that pass, or by a stated reason it does not apply
(``stepPredicates.fsTestCategoryAnswer``). The test generator states a
reason when it finds nothing to check. These routes are the
researcher's own: stating a reason, and withdrawing one.

Who may give a reason is the point of the module. Both actions are
user-only in the action catalog, which the server enforces for the
agent lane, and ``update-step`` keeps the stored reason whatever a
client sends (``testCategoryAnswers.fdictCarryStatedReasons``). Through
the hub, a reason is therefore a statement the researcher made or the
generator derived, never one an agent wrote to excuse its own step.

A reason is saved in the Project file and published with it. That is
also the limit of the guarantee: the Project file lives in the
container, where an agent with a shell can edit it directly, and the
hub adopts the file as it finds it. Nothing held outside the container
records who stated a reason (``docs/knownDebt.md``).

Each route takes the fingerprint of the workflow the caller read
(``sBaseFingerprint``), as ``update-step`` does. The routes name a step
by position, and without it a step inserted after the page was drawn
moved the researcher's reason onto the step that took its place.

A third route moves a test command the step already holds outside the
categories into the category its test file is named for. It is
agent-safe, because it writes no command text and excuses nothing: the
moved test must still run and pass. An agent could already make the
same declaration through ``update-step``.
"""

__all__ = ["fnRegisterAll"]

import posixpath
from datetime import datetime, timezone

from fastapi import HTTPException, Request
from typing import Optional

from pydantic import BaseModel

from vaibify.reproducibility import stepPredicates

from .. import testCategoryAnswers
from .. import testCommandCoverage
from ..actionCatalog import ffnAgentAction
from ..pipelineServer import fdictRequireWorkflow
from ..pipelineUtils import fdictStepWithLabel
from ..routeContext import (
    fdictCommitWorkflowSave,
    fdictFingerprintsAsSaved,
    fnRequireFingerprintMatch,
)
from ..routeScope import S_CARRIER_MODE_A_SYNCHRONOUS, ffnDeclareCarrierMode

I_REASON_LENGTH_MAX = 500


class NotApplicableRequest(BaseModel):
    """The category the researcher answers, and why it does not apply."""

    sCategory: str
    sReason: str
    sBaseFingerprint: Optional[str] = None


class WithdrawReasonRequest(BaseModel):
    """The category whose stated reason the researcher withdraws."""

    sCategory: str
    sBaseFingerprint: Optional[str] = None


class MoveTestCommandRequest(BaseModel):
    """A test command the step already holds, and the category it joins."""

    sCategory: str
    sCommand: str
    sBaseFingerprint: Optional[str] = None


def _fdictRequireStep(dictWorkflow, iStepIndex, sBaseFingerprint):
    """Return the step the caller read at this position, or refuse.

    409 when the workflow moved since the caller read it, so the step
    at the position may be another one; 404 by index.
    """
    fnRequireFingerprintMatch(dictWorkflow, sBaseFingerprint)
    listSteps = dictWorkflow.get("listSteps", []) or []
    if iStepIndex < 0 or iStepIndex >= len(listSteps):
        raise HTTPException(404, f"Step index {iStepIndex} out of range")
    return listSteps[iStepIndex]


def _ftRequireCategoryKeys(sCategory):
    """Return ``(sTestsKey, sAxisKey)`` for a category name, or 400.

    The name is matched against the closed list of three and never
    placed in a path or a command.
    """
    for sName, sTestsKey, sAxisKey in stepPredicates.T_TEST_CATEGORIES:
        if sCategory == sName:
            return (sTestsKey, sAxisKey)
    raise HTTPException(
        400, "Unknown test category. Expected one of: " + ", ".join(
            sName for sName, _sTestsKey, _sAxisKey
            in stepPredicates.T_TEST_CATEGORIES) + ".")


def _fsRequireReason(sReason):
    """Return the reason, trimmed, or 400 when it is not one paragraph."""
    sTrimmed = (sReason or "").strip()
    if not sTrimmed:
        raise HTTPException(
            400, "State the reason this test category does not apply.")
    if len(sTrimmed) > I_REASON_LENGTH_MAX:
        raise HTTPException(
            400, f"The reason is {len(sTrimmed)} characters; the limit "
            f"is {I_REASON_LENGTH_MAX}.")
    if any(ord(sCharacter) < 32 or ord(sCharacter) == 127
           for sCharacter in sTrimmed):
        raise HTTPException(
            400, "The reason is one paragraph of plain text: no line "
            "breaks or control characters.")
    return sTrimmed


def _fnRefuseACategoryThatCannotTakeAReason(dictStep, sCategory, sTestsKey):
    """Refuse (409) a step that owes no answer, or a category with tests."""
    if not stepPredicates.fbStepMustAnswerTestCategories(dictStep):
        raise HTTPException(
            409, "This step need not answer its test categories, so "
            "there is no reason to state: it is interactive, or it "
            "declares no output data file.")
    if stepPredicates.fsTestCategoryAnswer(
            dictStep, sTestsKey) == stepPredicates.S_ANSWER_TESTED:
        raise HTTPException(
            409, f"The {sCategory} category has tests, and tests are the "
            "stronger answer. Remove the step's tests first "
            "(delete-generated-tests) if the category truly does not "
            "apply.")


def _fsUtcNow():
    """Return the hub's clock as ``YYYY-MM-DD HH:MM:SS UTC``."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _fdictAnswerSaved(dictWorkflow, iStepIndex):
    """Return the step as the hub saved it, with its answers, for the page.

    The page adopts the step, the hub's verdict on its tests and the
    fingerprints of what was written, and derives none of them.
    """
    return {
        "dictStep": fdictStepWithLabel(dictWorkflow, iStepIndex),
        "dictTestAnswers": testCategoryAnswers.fdictDescribeStepAnswers(
            dictWorkflow["listSteps"][iStepIndex]),
        **fdictFingerprintsAsSaved(dictWorkflow),
    }


def _fnRegisterNotApplicable(app, dictCtx):
    """Register the researcher's stated reason, and its withdrawal."""

    @ffnAgentAction("declare-test-category-not-applicable")
    @app.post(
        "/api/steps/{sContainerId}/{iStepIndex}/test-category-not-applicable")
    @ffnDeclareCarrierMode(S_CARRIER_MODE_A_SYNCHRONOUS)
    async def fdictDeclareNotApplicable(
        sContainerId: str, iStepIndex: int,
        request: NotApplicableRequest, requestHttp: Request,
    ):
        """Record the researcher's reason a test category does not apply."""
        dictCtx["require"](sContainerId)
        dictWorkflow = fdictRequireWorkflow(
            dictCtx["workflows"], sContainerId)
        dictStep = _fdictRequireStep(
            dictWorkflow, iStepIndex, request.sBaseFingerprint)
        sTestsKey, sAxisKey = _ftRequireCategoryKeys(request.sCategory)
        _fnRefuseACategoryThatCannotTakeAReason(
            dictStep, request.sCategory, sTestsKey)
        dictStep.setdefault("dictTests", {})[sTestsKey] = (
            testCategoryAnswers.fdictBuildReasonedCategory(
                _fsRequireReason(request.sReason),
                testCategoryAnswers.S_REASON_BY_RESEARCHER, _fsUtcNow()))
        dictStep.setdefault("dictVerification", {})[sAxisKey] = "unnecessary"
        fdictCommitWorkflowSave(
            dictCtx, sContainerId, dictWorkflow, requestHttp,
            "The test category's stated reason",
        )
        return _fdictAnswerSaved(dictWorkflow, iStepIndex)

    @ffnAgentAction("withdraw-test-category-not-applicable")
    @app.post(
        "/api/steps/{sContainerId}/{iStepIndex}"
        "/test-category-not-applicable/withdraw")
    @ffnDeclareCarrierMode(S_CARRIER_MODE_A_SYNCHRONOUS)
    async def fdictWithdrawNotApplicable(
        sContainerId: str, iStepIndex: int,
        request: WithdrawReasonRequest, requestHttp: Request,
    ):
        """Withdraw a category's stated reason; it then has no answer."""
        dictCtx["require"](sContainerId)
        dictWorkflow = fdictRequireWorkflow(
            dictCtx["workflows"], sContainerId)
        dictStep = _fdictRequireStep(
            dictWorkflow, iStepIndex, request.sBaseFingerprint)
        sTestsKey, _sAxisKey = _ftRequireCategoryKeys(request.sCategory)
        if stepPredicates.fsTestCategoryAnswer(
                dictStep, sTestsKey) != stepPredicates.S_ANSWER_NOT_APPLICABLE:
            raise HTTPException(
                409, f"The {request.sCategory} category states no reason "
                "to withdraw.")
        dictStep["dictTests"][sTestsKey] = (
            testCategoryAnswers.fdictBuildEmptyCategory())
        fdictCommitWorkflowSave(
            dictCtx, sContainerId, dictWorkflow, requestHttp,
            "Withdrawing the test category's stated reason",
        )
        return _fdictAnswerSaved(dictWorkflow, iStepIndex)


def _fsRequireMovableFile(dictStep, sCategory, sCommand):
    """Return the test file of the command the hub offers, or refuse (409).

    The route takes no new command text: test commands are stored and
    run later, so it accepts only the command the step already holds
    outside the categories and the hub itself offers for this category.
    """
    sOffered, sFilePath = testCommandCoverage.ftMovableCommandOfCategory(
        dictStep, sCategory)
    if not sOffered or sCommand != sOffered:
        raise HTTPException(
            409, f"That is not a test command this step holds outside "
            f"the test categories and named for {sCategory}. Only such "
            "a command can be moved; nothing was changed.")
    return sFilePath


def _fnRegisterMoveTestCommand(app, dictCtx):
    """Register the move of a test command into its own category."""

    @ffnAgentAction("move-test-command-into-category")
    @app.post("/api/steps/{sContainerId}/{iStepIndex}/move-test-command")
    @ffnDeclareCarrierMode(S_CARRIER_MODE_A_SYNCHRONOUS)
    async def fdictMoveTestCommand(
        sContainerId: str, iStepIndex: int,
        request: MoveTestCommandRequest, requestHttp: Request,
    ):
        """Declare a test the step already runs as its category's test."""
        dictCtx["require"](sContainerId)
        dictWorkflow = fdictRequireWorkflow(
            dictCtx["workflows"], sContainerId)
        dictStep = _fdictRequireStep(
            dictWorkflow, iStepIndex, request.sBaseFingerprint)
        sTestsKey, sAxisKey = _ftRequireCategoryKeys(request.sCategory)
        sFilePath = _fsRequireMovableFile(
            dictStep, request.sCategory, request.sCommand)
        dictStep.setdefault("dictTests", {})[sTestsKey] = {
            "saCommands": [request.sCommand],
            "sFilePath": posixpath.join(
                dictStep.get("sDirectory", ""), sFilePath),
        }
        # Not run as this category's test yet; the poll reads its marker.
        dictStep.setdefault("dictVerification", {})[sAxisKey] = "untested"
        fdictCommitWorkflowSave(
            dictCtx, sContainerId, dictWorkflow, requestHttp,
            "Moving a test command into its category",
        )
        return _fdictAnswerSaved(dictWorkflow, iStepIndex)


def fnRegisterAll(app, dictCtx):
    """Register the test-category answer routes."""
    _fnRegisterNotApplicable(app, dictCtx)
    _fnRegisterMoveTestCommand(app, dictCtx)
