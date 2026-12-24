"""Independent decisions and real owned boundaries for the campaign core.

Fixture identities and expected outcomes are literals, independent of core
constants. Native execution and mutation kills are required before claiming
these source-authored cases demonstrate correctness.
"""

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from tools.campaignCoordinator import fdictCheckDecision
from tools import campaignJournalWriter
from tools import campaignCoordinatorBridge


def _ftBuildDecisionFixture(sAction="persist-intent", sKind="task"):
    dictSubject = {
        "iEpoch": 3, "sPlanSha256": "1" * 64, "sGuideSha256": "2" * 64,
        "sSourceSha256": "3" * 64, "sMembershipSha256": "4" * 64,
        "sPhase": "implementation", "iRound": 2,
        "sInstallationId": "installation-alpha", "sContextSha256": "5" * 64,
        "sRuntimeScopeSha256": "6" * 64,
    }
    dictRequest = {
        "sEffectId": "effect-alpha", "sRequestSha256": "7" * 64,
        "sKind": sKind, "sIdentity": "task-beta", "sWorkerId": "worker-gamma",
        "iLeaseGeneration": 4, "sTaskClass": "application",
    }
    if sKind == "instruction":
        dictRequest.update(sIdentity="instruction-beta", sWorkerId="chair",
                           iLeaseGeneration=0, sTaskClass="")
    dictState = {
        "iSchemaVersion": 3, "dictSubject": dictSubject,
        "iChairUid": 501, "dictActivationPermit": None,
        "iRevision": 12, "sSnapshotSha256": "8" * 64, "iNow": 100,
        "sIntegrity": "VALID", "saMembers": ["chair", "member-beta"],
        "dictLease": {"sWorkerId": "worker-gamma", "iGeneration": 4,
                      "iExpiresAt": 200},
        "iLeaseGeneration": 4, "dictEffects": {}, "dictEvidence": {},
        "saAdmissionRequestSha256": [],
        "dictBarrierSubjects": {"runtime-accepted": deepcopy(dictSubject)},
        "listSubjectTransitions": [],
        "listBarrierFacts": [{
            "sAuthorityKind": "chair-technical", "sBarrier": "runtime-accepted",
            "dictSubject": deepcopy(dictSubject),
            "dictSigner": {"sRole": "chair", "iUid": 501},
            "sResult": "SATISFIED", "sDecisionSha256": "d" * 64,
            "sEvidenceManifestSha256": "e" * 64,
        }],
    }
    dictProposal = {
        "sAction": sAction, "dictSubject": deepcopy(dictSubject),
        "iExpectedRevision": 12, "sExpectedSnapshotSha256": "8" * 64,
        "dictRequest": dictRequest,
    }
    return dictState, dictProposal


def _fdictBuildFixtureBarrier(dictState, sBarrier):
    dictSubject = deepcopy(dictState["dictSubject"])
    if sBarrier in ("source-preparation-complete", "controls-complete", "runtime-accepted", "implementation-complete", "settlement-complete"):
        return {"sAuthorityKind": "chair-technical", "sBarrier": sBarrier,
                "dictSubject": dictSubject,
                "dictSigner": {"sRole": "chair", "iUid": dictState["iChairUid"]},
                "sResult": "SATISFIED", "sDecisionSha256": "d" * 64,
                "sEvidenceManifestSha256": "e" * 64}
    return {"sAuthorityKind": "council-review", "sSubjectAdoptionSha256": "", "sBarrier": sBarrier,
            "dictSubject": dictSubject, "saMembers": list(dictState["saMembers"]),
            "sVerdict": "ACCEPT", "dictReports": {
                sMember: {"sIndependentSha256": hashlib.sha256(("independent:" + sMember).encode()).hexdigest(),
                          "sCrossReviewSha256": hashlib.sha256(("cross:" + sMember).encode()).hexdigest()}
                for sMember in dictState["saMembers"]},
            "sReceiptSha256": "d" * 64, "sAgreementSha256": "e" * 64}


def _fnSelectFixtureBarrier(dictState, sBarrier):
    dictState["listBarrierFacts"] = [_fdictBuildFixtureBarrier(dictState, sBarrier)]
    dictState["dictBarrierSubjects"] = {sBarrier: deepcopy(dictState["dictSubject"])}
    dictExit = {"source-preparation": "source-preparation-complete", "guide-review": "guide-accepted",
        "admission-controls": "controls-complete", "runtime-review": "runtime-accepted",
        "implementation": "implementation-complete", "quality-review": "quality-accepted",
        "settlement": "settlement-complete", "strategy-review": "strategy-accepted"}
    dictEntry = {"source-preparation": "strategy-accepted", "guide-review": "strategy-accepted",
        "admission-controls": "guide-accepted", "runtime-review": "guide-accepted",
        "implementation": "runtime-accepted", "quality-review": "runtime-accepted",
        "settlement": "quality-accepted", "strategy-review": "settlement-complete"}
    sPhase = dictState["dictSubject"]["sPhase"]
    if sBarrier == dictExit[sPhase]:
        sEntry = dictEntry[sPhase]
        dictState["listBarrierFacts"].append(_fdictBuildFixtureBarrier(dictState, sEntry))
        dictState["dictBarrierSubjects"][sEntry] = deepcopy(dictState["dictSubject"])


def _fnRecordFixtureEffect(dictState, dictProposal, sStage="PUBLISHED",
                           sOutcome="present", bReceipt=True, bAcknowledged=True):
    dictRequest = deepcopy(dictProposal["dictRequest"])
    dictState["dictEffects"]["effect-alpha"] = {
        "dictRequest": dictRequest, "sStage": sStage,
    }
    dictState["dictEvidence"]["effect-alpha"] = {
        "sRequestSha256": "7" * 64, "sOutcome": sOutcome,
        "sReceiptSha256": "f" * 64 if bReceipt else "",
        "sReceiptRequestSha256": "7" * 64 if bReceipt else "",
        "sAcknowledgementSha256": "0" * 64 if bAcknowledged else "",
        "sAcknowledgementRequestSha256": "7" * 64 if bAcknowledged else "",
    }


def testDecisionProposesExactIntentWithoutMutatingEitherInput():
    dictState, dictProposal = _ftBuildDecisionFixture()
    dictOriginalState = deepcopy(dictState)
    dictOriginalProposal = deepcopy(dictProposal)
    dictResult = fdictCheckDecision(dictState, dictProposal)
    assert dictResult["sDecision"] == "ALLOW"
    assert dictResult["sReason"] == "PERSIST_INTENT"
    assert dictResult["listIntents"] == [dictOriginalProposal]
    assert dictResult["dictNextState"]["dictEffects"] == {
        "effect-alpha": {"dictRequest": dictOriginalProposal["dictRequest"],
                         "sStage": "INTENT"}}
    assert dictResult["dictNextState"]["iRevision"] == 13
    dictResult["dictNextState"]["dictSubject"]["iEpoch"] = 99
    dictResult["listIntents"][0]["dictRequest"]["sIdentity"] = "changed"
    assert dictState == dictOriginalState
    assert dictProposal == dictOriginalProposal


@pytest.mark.parametrize("sKey,jsonValue", [
    ("iEpoch", 2), ("iRound", 1), ("sSourceSha256", "a" * 64),
    ("sGuideSha256", "b" * 64), ("sPlanSha256", "c" * 64),
    ("sMembershipSha256", "d" * 64), ("sInstallationId", "installation-other"),
    ("sContextSha256", "e" * 64), ("sRuntimeScopeSha256", "f" * 64),
    ("sPhase", "quality-review"),
])
def testEverySubjectAxisMustMatch(sKey, jsonValue):
    dictState, dictProposal = _ftBuildDecisionFixture()
    dictProposal["dictSubject"][sKey] = jsonValue
    dictResult = fdictCheckDecision(dictState, dictProposal)
    assert (dictResult["sDecision"], dictResult["sReason"]) == (
        "REFUSE", "SUBJECT_MISMATCH")
    assert dictResult["listIntents"] == []


@pytest.mark.parametrize("sKey,jsonValue", [
    ("iExpectedRevision", 11), ("sExpectedSnapshotSha256", "a" * 64),
])
def testBothRevisionAndSnapshotAreCompared(sKey, jsonValue):
    dictState, dictProposal = _ftBuildDecisionFixture()
    dictProposal[sKey] = jsonValue
    assert fdictCheckDecision(dictState, dictProposal)["sReason"] == "STALE_SNAPSHOT"


@pytest.mark.parametrize("sDamage", [
    "unknown-state-key", "boolean-version", "unknown-proposal-key",
    "list-action", "list-stage", "list-barrier", "null-subject", "boolean-clock",
])
def testMalformedClosedDataIsRefusedWithoutRaising(sDamage):
    dictState, dictProposal = _ftBuildDecisionFixture()
    if sDamage == "unknown-state-key":
        dictState["bAccepted"] = True
    elif sDamage == "boolean-version":
        dictState["iSchemaVersion"] = True
    elif sDamage == "unknown-proposal-key":
        dictProposal["bConsensus"] = True
    elif sDamage == "list-action":
        dictProposal["sAction"] = []
    elif sDamage == "list-stage":
        _fnRecordFixtureEffect(dictState, dictProposal)
        dictState["dictEffects"]["effect-alpha"]["sStage"] = []
    elif sDamage == "list-barrier":
        dictState["listBarrierFacts"][0]["sBarrier"] = []
    elif sDamage == "null-subject":
        dictProposal["dictSubject"] = None
    else:
        dictState["iNow"] = True
    assert fdictCheckDecision(dictState, dictProposal)["sReason"] == "MALFORMED_INPUT"


@pytest.mark.parametrize("sIdentity", ["../outside", "nested/entry", "\\outside", ".hidden"])
def testIdentifierCannotBecomeAnEffectOrRequestPath(sIdentity):
    dictState, dictProposal = _ftBuildDecisionFixture()
    dictProposal["dictRequest"]["sEffectId"] = sIdentity
    assert fdictCheckDecision(dictState, dictProposal)["sReason"] == "MALFORMED_INPUT"


@pytest.mark.parametrize("sIntegrity", ["MALFORMED", "SUPERSEDED"])
def testUnrepairedHistoryCannotPublishOrResurrect(sIntegrity):
    dictState, dictProposal = _ftBuildDecisionFixture()
    dictState["sIntegrity"] = sIntegrity
    dictResult = fdictCheckDecision(dictState, dictProposal)
    assert dictResult["sDecision"] == "HOLD"
    assert dictResult["sReason"] == "JOURNAL_" + sIntegrity


@pytest.mark.parametrize("sDamage,sReason", [
    ("missing", "BARRIER_MISSING"), ("wrong-source", "BARRIER_SUBJECT_MISMATCH"),
    ("wrong-round", "BARRIER_SUBJECT_MISMATCH"),
    ("wrong-member", "BARRIER_MEMBERS_MISMATCH"),
    ("missing-report", "BARRIER_MEMBERS_MISMATCH"),
    ("no-consensus", "NO_CONSENSUS"), ("duplicate", "BARRIER_AMBIGUOUS"),
])
def testBarrierFactsCannotBeSubstituted(sDamage, sReason):
    dictState, dictProposal = _ftBuildDecisionFixture()
    dictState["dictSubject"]["sPhase"] = "admission-controls"
    dictProposal["dictSubject"] = deepcopy(dictState["dictSubject"])
    dictProposal["dictRequest"]["sTaskClass"] = "admission"
    dictState["saAdmissionRequestSha256"] = [dictProposal["dictRequest"]["sRequestSha256"]]
    _fnSelectFixtureBarrier(dictState, "guide-accepted")
    dictFact = dictState["listBarrierFacts"][0]
    if sDamage == "missing":
        dictState["listBarrierFacts"] = []
    elif sDamage == "wrong-source":
        dictFact["dictSubject"]["sSourceSha256"] = "a" * 64
    elif sDamage == "wrong-round":
        dictFact["dictSubject"]["iRound"] = 1
    elif sDamage == "wrong-member":
        dictFact["saMembers"][1] = "outsider"
    elif sDamage == "missing-report":
        del dictFact["dictReports"]["member-beta"]
    elif sDamage == "no-consensus":
        dictFact["sVerdict"] = "NO_CONSENSUS"
    else:
        dictState["listBarrierFacts"].append(deepcopy(dictFact))
    dictResult = fdictCheckDecision(dictState, dictProposal)
    assert dictResult["sReason"] == sReason
    assert dictResult["sDecision"] in ("REFUSE", "HOLD")


@pytest.mark.falsification
@pytest.mark.parametrize("sStage", [
    "PUBLISHED", "OBSERVED", "RECEIPT", "ACKNOWLEDGED", "RECONCILED", "INDETERMINATE",
])
@pytest.mark.parametrize("sOutcome", ["present", "absent", "unknown"])
def testPublishedOrUncertainRequestNeverAuthorizesReplay(sStage, sOutcome):
    """Kills: removing the combined persisted-intent/positive-absence predicate."""
    dictState, dictProposal = _ftBuildDecisionFixture("publish")
    _fnRecordFixtureEffect(dictState, dictProposal, sStage, sOutcome)
    dictResult = fdictCheckDecision(dictState, dictProposal)
    assert (dictResult["sDecision"], dictResult["sReason"]) == ("HOLD", "NO_BLIND_REPLAY")
    assert dictResult["listIntents"] == []


@pytest.mark.falsification
def testPublicationRequiresDurableIntentAndPositiveAbsence():
    """Kills: bypassing the INTENT_MISSING refusal."""
    dictState, dictProposal = _ftBuildDecisionFixture("publish")
    assert fdictCheckDecision(dictState, dictProposal)["sReason"] == "INTENT_MISSING"
    _fnRecordFixtureEffect(dictState, dictProposal, "INTENT", "unknown", False, False)
    assert fdictCheckDecision(dictState, dictProposal)["sReason"] == "NO_BLIND_REPLAY"
    dictState["dictEvidence"]["effect-alpha"]["sOutcome"] = "absent"
    dictResult = fdictCheckDecision(dictState, dictProposal)
    assert dictResult["sReason"] == "PUBLISH_ONCE"
    assert dictResult["dictNextState"]["dictEffects"]["effect-alpha"]["sStage"] == "PUBLISHED"


def testSameIdentifierDifferentBytesAndOtherIdentifierSameTaskAreRefused():
    dictState, dictProposal = _ftBuildDecisionFixture("publish")
    _fnRecordFixtureEffect(dictState, dictProposal, "INTENT", "absent", False, False)
    dictProposal["dictRequest"]["sRequestSha256"] = "a" * 64
    assert fdictCheckDecision(dictState, dictProposal)["sReason"] == "EFFECT_ID_REUSED"
    dictProposal["dictRequest"]["sRequestSha256"] = "7" * 64
    dictProposal["dictRequest"]["sEffectId"] = "effect-other"
    assert fdictCheckDecision(dictState, dictProposal)["sReason"] == "IDENTITY_REUSED"


@pytest.mark.parametrize("sAction", ["persist-intent", "publish"])
@pytest.mark.parametrize("sDamage,sReason", [
    ("expired", "LEASE_EXPIRED"), ("generation", "LEASE_IDENTITY_MISMATCH"),
    ("worker", "LEASE_IDENTITY_MISMATCH"),
])
def testNewTaskEffectsNeedCurrentUnexpiredLease(sAction, sDamage, sReason):
    dictState, dictProposal = _ftBuildDecisionFixture(sAction)
    if sDamage == "expired":
        dictState["iNow"] = 200
    elif sDamage == "generation":
        dictProposal["dictRequest"]["iLeaseGeneration"] = 3
    else:
        dictProposal["dictRequest"]["sWorkerId"] = "worker-other"
    assert fdictCheckDecision(dictState, dictProposal)["sReason"] == sReason


def testExpiredLeaseCanReconcileExactEffectWithoutPublishingAgain():
    dictState, dictProposal = _ftBuildDecisionFixture("reconcile")
    _fnRecordFixtureEffect(dictState, dictProposal)
    dictState["iNow"] = 201
    dictState["dictLease"] = None
    dictState["iLeaseGeneration"] = 5
    dictResult = fdictCheckDecision(dictState, dictProposal)
    assert dictResult["sReason"] == "RECONCILE_EXISTING"
    assert dictResult["sNextAction"] == "reconcile"
    assert dictResult["dictNextState"]["dictEffects"]["effect-alpha"]["sStage"] == "RECONCILED"
    dictProposal["sAction"] = "publish"
    assert fdictCheckDecision(dictState, dictProposal)["sDecision"] == "REFUSE"


def testLostWorkerOrAcknowledgementNeverBecomesRetryAuthority():
    dictState, dictProposal = _ftBuildDecisionFixture("reconcile")
    _fnRecordFixtureEffect(dictState, dictProposal, "INDETERMINATE", "unknown", False, False)
    assert fdictCheckDecision(dictState, dictProposal)["sReason"] == "EFFECT_UNSETTLED"
    dictState["dictEvidence"]["effect-alpha"].update(
        sOutcome="present", sReceiptSha256="f" * 64, sReceiptRequestSha256="7" * 64)
    assert fdictCheckDecision(dictState, dictProposal)["sReason"] == "ACK_MISSING"
    dictState["dictEvidence"]["effect-alpha"].update(
        sAcknowledgementSha256="0" * 64, sAcknowledgementRequestSha256="a" * 64)
    assert fdictCheckDecision(dictState, dictProposal)["sReason"] == "EVIDENCE_REQUEST_MISMATCH"


@pytest.mark.parametrize("sAction", ["observe", "record-receipt", "acknowledge"])
def testRecordedSettlementNeverRegressesOnDuplicateObservations(sAction):
    dictState, dictProposal = _ftBuildDecisionFixture(sAction)
    _fnRecordFixtureEffect(dictState, dictProposal, "RECONCILED")
    dictResult = fdictCheckDecision(dictState, dictProposal)
    assert dictResult["sReason"] == "ALREADY_RECORDED"
    assert dictResult["dictNextState"] is None


@pytest.mark.falsification
def testLeaseExclusionAndUnsettledEffectBlockNextGeneration():
    """Kills: dropping the unexpired lease exclusion branch."""
    dictState, dictProposal = _ftBuildDecisionFixture("acquire-lease")
    dictProposal.update(iExpiresAt=300)
    dictProposal["dictRequest"]["iLeaseGeneration"] = 5
    assert fdictCheckDecision(dictState, dictProposal)["sReason"] == "LEASE_OCCUPIED"
    dictState["iNow"] = 200
    _fnRecordFixtureEffect(dictState, dictProposal, "INDETERMINATE", "unknown", False, False)
    assert fdictCheckDecision(dictState, dictProposal)["sReason"] == "UNRESOLVED_EFFECT"
    dictState["dictEffects"].clear()
    dictState["dictEvidence"].clear()
    dictResult = fdictCheckDecision(dictState, dictProposal)
    assert dictResult["sReason"] == "ACQUIRE_LEASE"
    assert dictResult["dictNextState"]["dictLease"] == {
        "sWorkerId": "worker-gamma", "iGeneration": 5, "iExpiresAt": 300}


@pytest.mark.parametrize("sPhase,sGate,sNextPhase,sExitGate", [
    ("guide-review", "strategy-accepted", "admission-controls", "guide-accepted"),
    ("runtime-review", "guide-accepted", "implementation", "runtime-accepted"),
    ("quality-review", "runtime-accepted", "settlement", "quality-accepted"),
])
def testReviewInstructionsPrecedeTheirOwnAcceptance(sPhase, sGate, sNextPhase, sExitGate):
    dictState, dictProposal = _ftBuildDecisionFixture(sKind="instruction")
    dictState["dictSubject"]["sPhase"] = sPhase
    dictProposal["dictSubject"]["sPhase"] = sPhase
    dictState["dictLease"] = None
    _fnSelectFixtureBarrier(dictState, sGate)
    assert fdictCheckDecision(dictState, dictProposal)["sReason"] == "PERSIST_INTENT"
    dictProposal.pop("dictRequest")
    dictProposal.update(sAction="advance-phase", sNextPhase=sNextPhase)
    assert fdictCheckDecision(dictState, dictProposal)["sReason"] == "BARRIER_MISSING"
    _fnSelectFixtureBarrier(dictState, sExitGate)
    assert fdictCheckDecision(dictState, dictProposal)["sReason"] == "ADVANCE_PHASE"


def testAdmissionControlsNeedExactGuidePayloadButNoRuntimeAcceptance():
    dictState, dictProposal = _ftBuildDecisionFixture()
    dictProposal["dictRequest"]["sTaskClass"] = "admission"
    dictState["dictSubject"].update(sPhase="admission-controls", sRuntimeScopeSha256=None)
    dictProposal["dictSubject"] = deepcopy(dictState["dictSubject"])
    _fnSelectFixtureBarrier(dictState, "guide-accepted")
    assert fdictCheckDecision(dictState, dictProposal)["sReason"] == "CONTROL_PAYLOAD_NOT_ACCEPTED"
    dictState["saAdmissionRequestSha256"] = ["7" * 64]
    assert fdictCheckDecision(dictState, dictProposal)["sReason"] == "PERSIST_INTENT"
    dictState["dictSubject"]["sContextSha256"] = None
    dictProposal["dictSubject"]["sContextSha256"] = None
    dictState["listBarrierFacts"][0]["dictSubject"]["sContextSha256"] = None
    dictState["dictBarrierSubjects"]["guide-accepted"]["sContextSha256"] = None
    assert fdictCheckDecision(dictState, dictProposal)["sReason"] == "NATIVE_AUTHORITY_MISSING"


def testPreparationInstructionsHaveNoInventedNativeIdentity():
    dictState, dictProposal = _ftBuildDecisionFixture(sKind="instruction")
    dictState["dictSubject"].update(
        sPhase="source-preparation", sInstallationId=None,
        sContextSha256=None, sRuntimeScopeSha256=None)
    dictProposal["dictSubject"] = deepcopy(dictState["dictSubject"])
    dictState["dictLease"] = None
    _fnSelectFixtureBarrier(dictState, "strategy-accepted")
    assert fdictCheckDecision(dictState, dictProposal)["sReason"] == "PERSIST_INTENT"


def testAcceptedOriginalSubjectSurvivesPhaseProgressWithoutRelabeling():
    dictState, dictProposal = _ftBuildDecisionFixture(sKind="instruction")
    dictState["dictSubject"]["sPhase"] = "guide-review"
    dictProposal["dictSubject"]["sPhase"] = "guide-review"
    _fnSelectFixtureBarrier(dictState, "guide-accepted")
    dictOriginalFact = deepcopy(dictState["listBarrierFacts"][0])
    dictRequest = dictProposal.pop("dictRequest")
    dictProposal.update(sAction="advance-phase", sNextPhase="admission-controls")
    dictResult = fdictCheckDecision(dictState, dictProposal)
    assert dictResult["sReason"] == "ADVANCE_PHASE"
    dictProposedState = dictResult["dictNextState"]
    assert dictProposedState["listBarrierFacts"][0] == dictOriginalFact
    assert dictProposedState["dictSubject"]["sPhase"] == "admission-controls"
    dictProposal.pop("sNextPhase")
    dictProposal["dictRequest"] = dictRequest
    dictProposal.update(sAction="persist-intent", iExpectedRevision=13,
                        dictSubject=deepcopy(dictProposedState["dictSubject"]))
    assert fdictCheckDecision(dictProposedState, dictProposal)["sReason"] == "PERSIST_INTENT"
    assert dictProposedState["listBarrierFacts"][0]["dictSubject"]["sPhase"] == "guide-review"


def _fdictBuildJournalEvent(sIdentity):
    return {"sActorId": "chair", "sEventKind": "observation",
            "dictData": {"sIdentity": sIdentity}}


def _fpathCreateOwnedJournal(pathRoot):
    pathJournal = pathRoot / "journal.jsonl"
    pathJournal.touch(exist_ok=False)
    return pathJournal


def testOwnedWriterChecksStaleSnapshotOnTheHeldDescriptor(tmp_path):
    """The second append must leave the independently reopened file unchanged."""
    pathJournal = _fpathCreateOwnedJournal(tmp_path)
    with campaignJournalWriter.contextLockJournal(pathJournal) as tLocked:
        fileJournal, dictSnapshot = tLocked
        dictFirst = campaignJournalWriter.fdictAppendLockedEvent(
            fileJournal, dictSnapshot, _fdictBuildJournalEvent("first-observation"))
        baFirst = pathJournal.read_bytes()
        with pytest.raises(ValueError):
            campaignJournalWriter.fdictAppendLockedEvent(
                fileJournal, dictSnapshot, _fdictBuildJournalEvent("stale-observation"))
        assert pathJournal.read_bytes() == baFirst
        assert dictFirst["iSequence"] == 1
    listEvents = [json.loads(baLine) for baLine in pathJournal.read_bytes().splitlines()]
    assert len(listEvents) == 1
    assert listEvents[0]["iSequence"] == 1
    assert listEvents[0]["dictData"] == {"sIdentity": "first-observation"}


def testOrdinaryObservationInvalidatesAnOutsideDecisionSnapshot(tmp_path):
    pathJournal = _fpathCreateOwnedJournal(tmp_path)
    with campaignJournalWriter.contextLockJournal(pathJournal) as tLocked:
        _, dictOutsideSnapshot = tLocked
    with campaignJournalWriter.contextLockJournal(pathJournal) as tLocked:
        fileJournal, dictCurrentSnapshot = tLocked
        campaignJournalWriter.fdictAppendLockedEvent(
            fileJournal, dictCurrentSnapshot, _fdictBuildJournalEvent("intervening"))
    baBeforeAttempt = pathJournal.read_bytes()
    with campaignJournalWriter.contextLockJournal(pathJournal) as tLocked:
        fileJournal, _ = tLocked
        with pytest.raises(ValueError):
            campaignJournalWriter.fdictAppendLockedEvent(
                fileJournal, dictOutsideSnapshot, _fdictBuildJournalEvent("stale"))
    assert pathJournal.read_bytes() == baBeforeAttempt


def testOwnedWriterRefusesSymlinkJournalWithoutTouchingTarget(tmp_path):
    pathTarget = tmp_path / "target.bin"
    pathTarget.write_bytes(b"independent-original-bytes\n")
    pathJournal = tmp_path / "journal.jsonl"
    pathJournal.symlink_to(pathTarget)
    with pytest.raises((ValueError, OSError)):
        with campaignJournalWriter.contextLockJournal(pathJournal):
            pytest.fail("symlink journal was opened")
    assert pathTarget.read_bytes() == b"independent-original-bytes\n"


def testOwnedWriterRefusesPathReplacementOnItsLockedDescriptor(tmp_path):
    pathJournal = _fpathCreateOwnedJournal(tmp_path)
    pathOriginal = tmp_path / "original.jsonl"
    with campaignJournalWriter.contextLockJournal(pathJournal) as tLocked:
        fileJournal, dictSnapshot = tLocked
        pathJournal.rename(pathOriginal)
        pathJournal.write_bytes(b"replacement-preserved\n")
        with pytest.raises(ValueError):
            campaignJournalWriter.fdictAppendLockedEvent(
                fileJournal, dictSnapshot, _fdictBuildJournalEvent("must-refuse"))
    assert pathOriginal.read_bytes() == b""
    assert pathJournal.read_bytes() == b"replacement-preserved\n"


def testOwnedWriterRefusesNestedSameProcessLockBeforeDeadlocking(tmp_path):
    pathJournal = _fpathCreateOwnedJournal(tmp_path)
    with campaignJournalWriter.contextLockJournal(pathJournal):
        with pytest.raises(ValueError):
            with campaignJournalWriter.contextLockJournal(pathJournal, fLockTimeout=0.1):
                pytest.fail("same-process lock was acquired through another descriptor")
    assert pathJournal.read_bytes() == b""


def _fdictBuildCanonicalInstruction(sInstructionId, sSupersedes=""):
    dictInstruction = {
        "sInstructionId": sInstructionId, "sTaskId": "task-delta",
        "sInstructionType": "review", "sPhase": "quality-review",
        "sRound": "round-beta", "sScope": "source-and-evidence",
        "sInstruction": "Inspect the declared source and report observations.",
        "saTargetRoles": ["reviewer-beta"], "dictAssignments": {
            "reviewer-beta": {"sExpectedConversationId": "conversation-gamma",
                              "sPacketPath": "packets/input.json",
                              "sOutputPath": "reports/output.json",
                              "sPacketDigest": "9" * 64}},
    }
    if sSupersedes:
        dictInstruction["sSupersedesInstructionId"] = sSupersedes
    return dictInstruction


def _fbaBuildMalformedInstructionHistory():
    dictInstruction = _fdictBuildCanonicalInstruction("instruction-alpha")
    del dictInstruction["dictAssignments"]["reviewer-beta"]["sOutputPath"]
    dictInstruction["sInstructionDigest"] = "a" * 64
    dictEvent = {
        "iSequence": 1, "sTimestamp": "2000-01-01T00:00:00+00:00",
        "sActorId": "chair", "sEventKind": "council-instruction-published",
        "dictData": {}, "dictInstruction": dictInstruction,
    }
    return json.dumps(dictEvent, sort_keys=True).encode("utf-8") + b"\n"


def testOwnedMalformedInstructionNeedsExplicitValidSameTaskSupersession(tmp_path):
    pathJournal = _fpathCreateOwnedJournal(tmp_path)
    baOriginal = _fbaBuildMalformedInstructionHistory()
    pathJournal.write_bytes(baOriginal)
    with campaignJournalWriter.contextLockJournal(pathJournal) as tLocked:
        fileJournal, dictSnapshot = tLocked
        with pytest.raises(ValueError):
            campaignJournalWriter.flistProjectVisibleInstructions(dictSnapshot["listEvents"])
        dictSnapshot = campaignJournalWriter.fdictAppendLockedEvent(
            fileJournal, dictSnapshot, {
                "sActorId": "chair", "sEventKind": "council-instruction-published",
                "dictData": {}, "dictInstruction": _fdictBuildCanonicalInstruction(
                    "instruction-repair", "instruction-alpha")})
        listVisible = campaignJournalWriter.flistProjectVisibleInstructions(dictSnapshot["listEvents"])
    assert pathJournal.read_bytes().startswith(baOriginal)
    assert [dictInstruction["sInstructionId"] for dictInstruction in listVisible] == ["instruction-repair"]
    assert listVisible[0]["iSequence"] == 2


def testOwnedSupersededInstructionNeverResurrectsOrReusesItsIdentifier(tmp_path):
    pathJournal = _fpathCreateOwnedJournal(tmp_path)
    baOriginal = _fbaBuildMalformedInstructionHistory()
    pathJournal.write_bytes(baOriginal)
    with campaignJournalWriter.contextLockJournal(pathJournal) as tLocked:
        fileJournal, dictSnapshot = tLocked
        for sCurrent, sPrevious in (
                ("instruction-repair", "instruction-alpha"),
                ("instruction-successor", "instruction-repair")):
            dictSnapshot = campaignJournalWriter.fdictAppendLockedEvent(
                fileJournal, dictSnapshot, {
                    "sActorId": "chair", "sEventKind": "council-instruction-published",
                    "dictData": {}, "dictInstruction": _fdictBuildCanonicalInstruction(sCurrent, sPrevious)})
        baBeforeReuse = pathJournal.read_bytes()
        with pytest.raises(ValueError):
            campaignJournalWriter.fdictAppendLockedEvent(fileJournal, dictSnapshot, {
                "sActorId": "chair", "sEventKind": "council-instruction-published",
                "dictData": {}, "dictInstruction": _fdictBuildCanonicalInstruction("instruction-alpha")})
        listVisible = campaignJournalWriter.flistProjectVisibleInstructions(dictSnapshot["listEvents"])
    assert pathJournal.read_bytes() == baBeforeReuse
    assert pathJournal.read_bytes().startswith(baOriginal)
    assert [dictInstruction["sInstructionId"] for dictInstruction in listVisible] == ["instruction-successor"]


def testOwnedMalformedSiblingIsNotHiddenByUnrelatedValidInstruction(tmp_path):
    pathJournal = _fpathCreateOwnedJournal(tmp_path)
    baOriginal = _fbaBuildMalformedInstructionHistory()
    pathJournal.write_bytes(baOriginal)
    with campaignJournalWriter.contextLockJournal(pathJournal) as tLocked:
        fileJournal, dictSnapshot = tLocked
        dictSnapshot = campaignJournalWriter.fdictAppendLockedEvent(fileJournal, dictSnapshot, {
            "sActorId": "chair", "sEventKind": "council-instruction-published",
            "dictData": {}, "dictInstruction": _fdictBuildCanonicalInstruction("instruction-unrelated")})
        with pytest.raises(ValueError):
            campaignJournalWriter.flistProjectVisibleInstructions(dictSnapshot["listEvents"])
    assert pathJournal.read_bytes().startswith(baOriginal)


@pytest.mark.parametrize("sDamage", ["task", "targets"])
def testOwnedInvalidSupersessionCannotChangeCanonicalBytes(tmp_path, sDamage):
    pathJournal = _fpathCreateOwnedJournal(tmp_path)
    baOriginal = _fbaBuildMalformedInstructionHistory()
    pathJournal.write_bytes(baOriginal)
    dictReplacement = _fdictBuildCanonicalInstruction("instruction-repair", "instruction-alpha")
    if sDamage == "task":
        dictReplacement["sTaskId"] = "task-foreign"
    else:
        dictReplacement["saTargetRoles"] = ["reviewer-foreign"]
        dictReplacement["dictAssignments"] = {"reviewer-foreign":
            dictReplacement["dictAssignments"]["reviewer-beta"]}
    with campaignJournalWriter.contextLockJournal(pathJournal) as tLocked:
        fileJournal, dictSnapshot = tLocked
        with pytest.raises(ValueError):
            campaignJournalWriter.fdictAppendLockedEvent(fileJournal, dictSnapshot, {
                "sActorId": "chair", "sEventKind": "council-instruction-published",
                "dictData": {}, "dictInstruction": dictReplacement})
    assert pathJournal.read_bytes() == baOriginal


S_WRITER_CONTENDER = r'''
import importlib.util
import json
from pathlib import Path
import sys

specWriter = importlib.util.spec_from_file_location("ownedWriter", sys.argv[1])
moduleWriter = importlib.util.module_from_spec(specWriter)
specWriter.loader.exec_module(moduleWriter)
dictExpected = json.loads(Path(sys.argv[3]).read_text(encoding="utf-8"))
Path(sys.argv[4]).write_text("ready", encoding="ascii")
try:
    with moduleWriter.contextLockJournal(Path(sys.argv[2]), fLockTimeout=5.0) as tLocked:
        fileJournal, _ = tLocked
        moduleWriter.fdictAppendLockedEvent(fileJournal, dictExpected, {
            "sActorId": "chair", "sEventKind": "observation",
            "dictData": {"sIdentity": sys.argv[5]}})
except ValueError:
    print("REFUSED", flush=True)
else:
    print("COMMITTED", flush=True)
'''


def testTwoOwnedProcessesContendOnOneActualJournalLock(tmp_path):
    pathJournal = _fpathCreateOwnedJournal(tmp_path)
    pathExpected = tmp_path / "expected.json"
    listChildren = []
    try:
        with campaignJournalWriter.contextLockJournal(pathJournal) as tLocked:
            _, dictSnapshot = tLocked
            pathExpected.write_text(json.dumps(dictSnapshot), encoding="utf-8")
            for iContender in range(2):
                pathReady = tmp_path / ("ready-" + str(iContender))
                processChild = subprocess.Popen([
                    sys.executable, "-I", "-c", S_WRITER_CONTENDER,
                    str(Path(campaignJournalWriter.__file__).resolve()),
                    str(pathJournal), str(pathExpected), str(pathReady),
                    "contender-" + str(iContender),
                ], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                listChildren.append(processChild)
            fDeadline = time.monotonic() + 3.0
            while not all((tmp_path / ("ready-" + str(iContender))).exists()
                          for iContender in range(2)):
                if time.monotonic() >= fDeadline:
                    pytest.fail("owned contenders did not reach the held lock")
                time.sleep(0.01)
        listOutcomes = []
        for processChild in listChildren:
            sOutput, sError = processChild.communicate(timeout=8.0)
            assert processChild.returncode == 0, sError
            listOutcomes.append(sOutput.strip())
        assert sorted(listOutcomes) == ["COMMITTED", "REFUSED"]
        listEvents = [json.loads(baLine) for baLine in pathJournal.read_bytes().splitlines()]
        assert len(listEvents) == 1
        assert listEvents[0]["iSequence"] == 1
        assert listEvents[0]["dictData"]["sIdentity"] in ("contender-0", "contender-1")
    finally:
        for processChild in listChildren:
            if processChild.poll() is None:
                processChild.kill()
            processChild.communicate(timeout=3.0)


def _ftBuildOwnedBridgeFixture(pathRoot, iRequestGeneration=4):
    pathJournal = _fpathCreateOwnedJournal(pathRoot)
    pathRequests = pathRoot / "requests"
    pathEffects = pathRoot / "effects"
    pathRequests.mkdir()
    pathEffects.mkdir()
    dictState, dictProposal = _ftBuildDecisionFixture()
    dictState["iChairUid"] = os.getuid()
    dictState["iRevision"] = 0
    dictState["sSnapshotSha256"] = hashlib.sha256(pathJournal.read_bytes()).hexdigest()
    dictState["listBarrierFacts"][0]["dictSigner"]["iUid"] = os.getuid()
    dictState["iNow"] = int(time.time())
    dictState["dictLease"]["iExpiresAt"] = dictState["iNow"] + 120
    dictRequest = dictProposal["dictRequest"]
    dictRequest["iLeaseGeneration"] = iRequestGeneration
    dictPayload = {
        "sKind": "task", "sIdentity": "task-beta", "sWorkerId": "worker-gamma",
        "sTaskClass": "application", "iLeaseGeneration": iRequestGeneration,
        "dictPayload": {"sFixtureAction": "increment-counter"},
    }
    baRequest = json.dumps(dictPayload, sort_keys=True).encode("utf-8")
    dictRequest["sRequestSha256"] = hashlib.sha256(baRequest).hexdigest()
    (pathRequests / "effect-alpha.json").write_bytes(baRequest)
    pathInstallation = pathRoot / "installation.json"
    pathInstallation.write_text(json.dumps({"sState": "OWNED_FIXTURE_INSTALLATION_NOT_OPERATIONAL",
        "iLeaseDeadlineEpoch": int(time.time()) + 3600}), encoding="utf-8")
    pathInstallation.chmod(0o600)
    dictController = {
        "sMode": "owned-fixture", "sJournalPath": str(pathJournal),
        "sStatePath": str(pathRoot / "state.json"),
        "sInstallationPath": str(pathInstallation),
        "sEvidencePath": str(pathRoot / "authority.json"),
        "sRequestRoot": str(pathRequests), "sEffectRoot": str(pathEffects),
        "saAllowedReadRoots": [str(pathRoot)],
        "saAllowedWriteRoots": [str(pathRoot)],
    }
    _fnWriteOwnedAuthority(dictController, dictState)
    return dictController, dictProposal


def _fnWriteOwnedAuthority(dictController, dictState):
    Path(dictController["sStatePath"]).write_text(json.dumps(dictState), encoding="utf-8")
    dictCatalog = {sKey: deepcopy(dictState[sKey]) for sKey in (
        "listBarrierFacts", "dictBarrierSubjects", "saAdmissionRequestSha256", "dictActivationPermit")}
    Path(dictController["sEvidencePath"]).write_text(
        json.dumps(dictCatalog), encoding="utf-8")


def _fdictBuildCurrentProposal(dictController, dictTemplate, sAction):
    dictProposal = deepcopy(dictTemplate)
    dictProposal["sAction"] = sAction
    if sAction in ("advance-phase", "select-review-subject", "bind-execution-context"):
        dictProposal.pop("dictRequest", None)
    with campaignJournalWriter.contextLockJournal(
            Path(dictController["sJournalPath"])) as tLocked:
        _, dictSnapshot = tLocked
    dictProposal["iExpectedRevision"] = dictSnapshot["iSequence"]
    dictProposal["sExpectedSnapshotSha256"] = dictSnapshot["sJournalSha256"]
    return dictProposal


S_OWNED_EFFECT_CHILD = r'''
import hashlib
import json
import os
from pathlib import Path
import sys

pathEffects = Path(sys.argv[1])
pathCounter = pathEffects / "counter.txt"
iCounter = int(pathCounter.read_text(encoding="ascii")) if pathCounter.exists() else 0
for pathOutput, baOutput in (
    (pathCounter, str(iCounter + 1).encode("ascii")),
    (pathEffects / (sys.argv[2] + ".effect.json"), json.dumps({
        "sState": "OWNED_EFFECT", "sEffectId": sys.argv[2],
        "sRequestSha256": sys.argv[3]}, sort_keys=True).encode("utf-8")),
):
    with pathOutput.open("wb") as fileOutput:
        fileOutput.write(baOutput)
        fileOutput.flush()
        os.fsync(fileOutput.fileno())
if sys.argv[4] == "after-effect":
    raise SystemExit(23)
baEffect = (pathEffects / (sys.argv[2] + ".effect.json")).read_bytes()
with (pathEffects / (sys.argv[2] + ".receipt.json")).open("wb") as fileOutput:
    fileOutput.write(json.dumps({
        "sState": "OWNED_RECEIPT", "sEffectId": sys.argv[2],
        "sRequestSha256": sys.argv[3],
        "sEffectSha256": hashlib.sha256(baEffect).hexdigest()}, sort_keys=True).encode("utf-8"))
    fileOutput.flush()
    os.fsync(fileOutput.fileno())
'''

S_OWNED_CRASH_WINDOW = "none"


def _fnPublishOwnedEffect(dictController, dictRequest, fileJournal):
    recordDescriptor = os.fstat(fileJournal.fileno())
    recordJournal = Path(dictController["sJournalPath"]).stat()
    assert (recordDescriptor.st_dev, recordDescriptor.st_ino) == (
        recordJournal.st_dev, recordJournal.st_ino)
    baJournal = Path(dictController["sJournalPath"]).read_bytes()
    assert json.loads(baJournal.splitlines()[-1])["sEventKind"] == "coordinator-dispatch-intent"
    processChild = subprocess.run([
        sys.executable, "-I", "-c", S_OWNED_EFFECT_CHILD,
        dictController["sEffectRoot"], dictRequest["sEffectId"],
        dictRequest["sRequestSha256"], S_OWNED_CRASH_WINDOW,
    ], capture_output=True, timeout=8.0)
    if S_OWNED_CRASH_WINDOW == "after-effect":
        assert processChild.returncode == 23, processChild.stderr
        os._exit(23)
    assert processChild.returncode == 0, processChild.stderr


def _fdictObserveOwnedEffect(dictController, dictRequest):
    pathEffects = Path(dictController["sEffectRoot"])
    sEffectId = dictRequest["sEffectId"]
    pathEffect = pathEffects / (sEffectId + ".effect.json")
    dictEvidence = {
        "sRequestSha256": dictRequest["sRequestSha256"],
        "sOutcome": "present" if pathEffect.exists() else "absent",
        "sReceiptSha256": "", "sReceiptRequestSha256": "",
        "sAcknowledgementSha256": "", "sAcknowledgementRequestSha256": "",
    }
    if pathEffect.exists():
        dictEvidence["sRequestSha256"] = json.loads(pathEffect.read_bytes())["sRequestSha256"]
    for sSuffix, sDigestKey, sBindingKey in (
        ("receipt", "sReceiptSha256", "sReceiptRequestSha256"),
        ("ack", "sAcknowledgementSha256", "sAcknowledgementRequestSha256"),
    ):
        pathArtifact = pathEffects / (sEffectId + "." + sSuffix + ".json")
        if pathArtifact.exists():
            baArtifact = pathArtifact.read_bytes()
            dictEvidence[sDigestKey] = hashlib.sha256(baArtifact).hexdigest()
            dictEvidence[sBindingKey] = json.loads(baArtifact)["sRequestSha256"]
    return dictEvidence


def _fdictBuildOwnedAdapters():
    return {"fnPublishInstruction": _fnPublishOwnedEffect,
            "fnPublishTask": _fnPublishOwnedEffect,
            "fdictObserveEffect": _fdictObserveOwnedEffect}


def _fdictCommitOwnedAction(dictController, dictTemplate, sAction):
    dictProposal = _fdictBuildCurrentProposal(dictController, dictTemplate, sAction)
    return campaignCoordinatorBridge.fdictCheckAndCommit(
        dictController, dictProposal, _fdictBuildOwnedAdapters())


def _fnWriteOwnedAcknowledgement(dictController, dictRequest):
    pathEffects = Path(dictController["sEffectRoot"])
    sEffectId = dictRequest["sEffectId"]
    baReceipt = (pathEffects / (sEffectId + ".receipt.json")).read_bytes()
    (pathEffects / (sEffectId + ".ack.json")).write_text(json.dumps({
        "sState": "OWNED_ACK", "sEffectId": sEffectId,
        "sRequestSha256": dictRequest["sRequestSha256"],
        "sReceiptSha256": hashlib.sha256(baReceipt).hexdigest(),
    }, sort_keys=True), encoding="utf-8")


@pytest.mark.falsification
def testOwnedBridgeRefusesEffectWithoutPersistedPreparedIntent(tmp_path):
    """Kills: allowing publish with no PREPARED/core-INTENT transition.

    A later dispatch intent is still durable; this test claims the stricter
    required prepared-intent contract, not absence of every possible intent.
    """
    dictController, dictTemplate = _ftBuildOwnedBridgeFixture(tmp_path)
    dictResult = _fdictCommitOwnedAction(dictController, dictTemplate, "publish")
    assert not (tmp_path / "effects" / "counter.txt").exists()
    assert dictResult["sReason"] == "INTENT_MISSING"


@pytest.mark.falsification
def testOwnedBridgeLostAcknowledgementDoesNotRepeatActualChildEffect(tmp_path):
    """Kills: dropping the combined INTENT/positive-absence publication guard."""
    dictController, dictTemplate = _ftBuildOwnedBridgeFixture(tmp_path)
    assert _fdictCommitOwnedAction(dictController, dictTemplate, "persist-intent")["sDecision"] == "ALLOW"
    assert _fdictCommitOwnedAction(dictController, dictTemplate, "publish")["sDecision"] == "ALLOW"
    dictResult = _fdictCommitOwnedAction(dictController, dictTemplate, "publish")
    assert (tmp_path / "effects" / "counter.txt").read_text(encoding="ascii") == "1"
    assert dictResult["sReason"] == "NO_BLIND_REPLAY"
    dictResult = _fdictCommitOwnedAction(dictController, dictTemplate, "reconcile")
    assert dictResult["sReason"] == "ACK_MISSING"
    _fnWriteOwnedAcknowledgement(dictController, dictTemplate["dictRequest"])
    assert _fdictCommitOwnedAction(dictController, dictTemplate, "reconcile")["sReason"] == "RECONCILE_EXISTING"
    assert (tmp_path / "effects" / "counter.txt").read_text(encoding="ascii") == "1"


@pytest.mark.falsification
def testOwnedBridgeOccupiedLeaseCannotReachASecondWorkerEffect(tmp_path):
    """Kills: removing the existing unexpired lease exclusion branch."""
    dictController, dictTemplate = _ftBuildOwnedBridgeFixture(tmp_path, 5)
    dictAcquire = _fdictBuildCurrentProposal(dictController, dictTemplate, "acquire-lease")
    dictAcquire["iExpiresAt"] = int(time.time()) + 240
    dictResult = campaignCoordinatorBridge.fdictCheckAndCommit(
        dictController, dictAcquire, _fdictBuildOwnedAdapters())
    _fdictCommitOwnedAction(dictController, dictTemplate, "persist-intent")
    _fdictCommitOwnedAction(dictController, dictTemplate, "publish")
    assert not (tmp_path / "effects" / "counter.txt").exists()
    assert dictResult["sReason"] == "LEASE_OCCUPIED"


@pytest.mark.falsification
def testOwnedBridgeForeignAcceptedReportCannotReachActualEffect(tmp_path):
    """Kills: accepting an otherwise complete fact for a foreign exact subject."""
    dictController, dictTemplate = _ftBuildOwnedBridgeFixture(tmp_path)
    dictState = json.loads(Path(dictController["sStatePath"]).read_bytes())
    dictState["listBarrierFacts"][0]["dictSubject"]["sSourceSha256"] = "a" * 64
    _fnWriteOwnedAuthority(dictController, dictState)
    _fdictCommitOwnedAction(dictController, dictTemplate, "persist-intent")
    dictResult = _fdictCommitOwnedAction(dictController, dictTemplate, "publish")
    assert not (tmp_path / "effects" / "counter.txt").exists()
    assert dictResult["sReason"] == "BARRIER_SUBJECT_MISMATCH"


def testOwnedBridgeUnsatisfiedTechnicalFactCannotReachActualEffect(tmp_path):
    dictController, dictTemplate = _ftBuildOwnedBridgeFixture(tmp_path)
    dictState = json.loads(Path(dictController["sStatePath"]).read_bytes())
    dictState["listBarrierFacts"][0]["sResult"] = "UNSATISFIED"
    _fnWriteOwnedAuthority(dictController, dictState)
    _fdictCommitOwnedAction(dictController, dictTemplate, "persist-intent")
    dictResult = _fdictCommitOwnedAction(dictController, dictTemplate, "publish")
    assert not (tmp_path / "effects" / "counter.txt").exists()
    assert dictResult["sReason"] == "TECHNICAL_GATE_UNSATISFIED"


def testOwnedBridgeVisibleMalformedHistoryCannotReachActualEffect(tmp_path):
    dictController, dictTemplate = _ftBuildOwnedBridgeFixture(tmp_path)
    baOriginal = _fbaBuildMalformedInstructionHistory()
    Path(dictController["sJournalPath"]).write_bytes(baOriginal)
    listResults = []
    for sAction in ("persist-intent", "publish"):
        listResults.append(_fdictCommitOwnedAction(dictController, dictTemplate, sAction))
    assert not (tmp_path / "effects" / "counter.txt").exists()
    assert Path(dictController["sJournalPath"]).read_bytes() == baOriginal
    assert [(dictResult["sDecision"], dictResult["sReason"])
            for dictResult in listResults] == [
                ("HOLD", "JOURNAL_MALFORMED"), ("HOLD", "JOURNAL_MALFORMED")]


def testOwnedBridgeExplicitValidRepairRestoresProgressWithoutRewritingHistory(tmp_path):
    dictController, dictTemplate = _ftBuildOwnedBridgeFixture(tmp_path)
    baOriginal = _fbaBuildMalformedInstructionHistory()
    pathJournal = Path(dictController["sJournalPath"])
    pathJournal.write_bytes(baOriginal)
    with campaignJournalWriter.contextLockJournal(pathJournal) as tLocked:
        fileJournal, dictSnapshot = tLocked
        campaignJournalWriter.fdictAppendLockedEvent(fileJournal, dictSnapshot, {
            "sActorId": "chair", "sEventKind": "council-instruction-published",
            "dictData": {}, "dictInstruction": _fdictBuildCanonicalInstruction(
                "instruction-repair", "instruction-alpha")})
    assert _fdictCommitOwnedAction(dictController, dictTemplate, "persist-intent")["sDecision"] == "ALLOW"
    assert _fdictCommitOwnedAction(dictController, dictTemplate, "publish")["sDecision"] == "ALLOW"
    assert pathJournal.read_bytes().startswith(baOriginal)
    assert (tmp_path / "effects" / "counter.txt").read_text(encoding="ascii") == "1"


def testOwnedBridgeRechecksInterveningObservationBeforeActualEffect(tmp_path):
    dictController, dictTemplate = _ftBuildOwnedBridgeFixture(tmp_path)
    _fdictCommitOwnedAction(dictController, dictTemplate, "persist-intent")
    dictStaleProposal = _fdictBuildCurrentProposal(dictController, dictTemplate, "publish")
    with campaignJournalWriter.contextLockJournal(
            Path(dictController["sJournalPath"])) as tLocked:
        fileJournal, dictSnapshot = tLocked
        campaignJournalWriter.fdictAppendLockedEvent(
            fileJournal, dictSnapshot, _fdictBuildJournalEvent("intervening-observation"))
    baBeforeAttempt = Path(dictController["sJournalPath"]).read_bytes()
    dictResult = campaignCoordinatorBridge.fdictCheckAndCommit(
        dictController, dictStaleProposal, _fdictBuildOwnedAdapters())
    assert not (tmp_path / "effects" / "counter.txt").exists()
    assert Path(dictController["sJournalPath"]).read_bytes() == baBeforeAttempt
    assert dictResult["sReason"] == "STALE_SNAPSHOT"


def testOwnedBridgeReadsAndRefusesAnAcknowledgementForOtherRequestBytes(tmp_path):
    dictController, dictTemplate = _ftBuildOwnedBridgeFixture(tmp_path)
    _fdictCommitOwnedAction(dictController, dictTemplate, "persist-intent")
    _fdictCommitOwnedAction(dictController, dictTemplate, "publish")
    _fnWriteOwnedAcknowledgement(dictController, dictTemplate["dictRequest"])
    pathAcknowledgement = tmp_path / "effects" / "effect-alpha.ack.json"
    dictAcknowledgement = json.loads(pathAcknowledgement.read_bytes())
    dictAcknowledgement["sRequestSha256"] = "a" * 64
    pathAcknowledgement.write_text(json.dumps(dictAcknowledgement), encoding="utf-8")
    try:
        dictResult = _fdictCommitOwnedAction(dictController, dictTemplate, "reconcile")
    except ValueError:
        pass
    else:
        assert dictResult["sDecision"] == "REFUSE"
    assert (tmp_path / "effects" / "counter.txt").read_text(encoding="ascii") == "1"


S_OWNED_BRIDGE_DRIVER = r'''
import importlib.util
import sys
import types

moduleTools = types.ModuleType("tools")
moduleTools.__path__ = [sys.argv[1]]
sys.modules["tools"] = moduleTools
specTests = importlib.util.spec_from_file_location("ownedCoordinatorTests", sys.argv[2])
moduleTests = importlib.util.module_from_spec(specTests)
specTests.loader.exec_module(moduleTests)
moduleTests._fnRunOwnedBridgeDriver(sys.argv[3], sys.argv[4], sys.argv[5])
'''


def _fnRunOwnedBridgeDriver(sControllerPath, sProposalPath, sCrashWindow):
    global S_OWNED_CRASH_WINDOW
    S_OWNED_CRASH_WINDOW = sCrashWindow
    dictController = json.loads(Path(sControllerPath).read_bytes())
    dictProposal = json.loads(Path(sProposalPath).read_bytes())
    fdictOriginalAppend = campaignJournalWriter.fdictAppendLockedEvent

    def _fdictAppendWithOwnedCrash(fileJournal, dictSnapshot, dictEvent):
        bPrepared = (dictEvent["sEventKind"] == "coordinator-transition"
                     and dictEvent["dictData"]["dictProposal"]["sAction"] == "persist-intent")
        if bPrepared and sCrashWindow == "before-intent":
            os._exit(21)
        dictResult = fdictOriginalAppend(fileJournal, dictSnapshot, dictEvent)
        if bPrepared and sCrashWindow == "after-intent":
            os._exit(22)
        if (dictEvent["sEventKind"] == "coordinator-dispatch-intent"
                and sCrashWindow == "after-dispatch"):
            os._exit(24)
        return dictResult

    campaignJournalWriter.fdictAppendLockedEvent = _fdictAppendWithOwnedCrash
    dictResult = campaignCoordinatorBridge.fdictCheckAndCommit(
        dictController, dictProposal, _fdictBuildOwnedAdapters())
    print(json.dumps(dictResult), flush=True)


def _fprocessRunOwnedBridgeDriver(pathRoot, dictController, dictTemplate,
                                  sAction, sCrashWindow):
    pathController = pathRoot / "driver-controller.json"
    pathProposal = pathRoot / "driver-proposal.json"
    pathController.write_text(json.dumps(dictController), encoding="utf-8")
    dictProposal = _fdictBuildCurrentProposal(dictController, dictTemplate, sAction)
    pathProposal.write_text(json.dumps(dictProposal), encoding="utf-8")
    return subprocess.run([
        sys.executable, "-I", "-c", S_OWNED_BRIDGE_DRIVER,
        str(Path(campaignJournalWriter.__file__).resolve().parent),
        str(Path(__file__).resolve()), str(pathController), str(pathProposal), sCrashWindow,
    ], capture_output=True, timeout=12.0)


@pytest.mark.parametrize("sWindow,iExit", [("before-intent", 21), ("after-intent", 22)])
def testOwnedBridgeRestartAcrossPreparedIntentCrashWindows(tmp_path, sWindow, iExit):
    dictController, dictTemplate = _ftBuildOwnedBridgeFixture(tmp_path)
    processDriver = _fprocessRunOwnedBridgeDriver(
        tmp_path, dictController, dictTemplate, "persist-intent", sWindow)
    assert processDriver.returncode == iExit, processDriver.stderr
    assert not (tmp_path / "effects" / "counter.txt").exists()
    listEvents = [json.loads(baLine) for baLine in
                  Path(dictController["sJournalPath"]).read_bytes().splitlines()]
    if sWindow == "before-intent":
        assert listEvents == []
        assert _fdictCommitOwnedAction(dictController, dictTemplate, "persist-intent")["sDecision"] == "ALLOW"
    else:
        assert len(listEvents) == 1
        assert listEvents[0]["dictData"]["dictNextState"]["dictEffects"]["effect-alpha"]["sStage"] == "INTENT"
        assert _fdictCommitOwnedAction(dictController, dictTemplate, "persist-intent")["sReason"] == "INTENT_ALREADY_PERSISTED"
    assert _fdictCommitOwnedAction(dictController, dictTemplate, "publish")["sDecision"] == "ALLOW"
    assert (tmp_path / "effects" / "counter.txt").read_text(encoding="ascii") == "1"


@pytest.mark.parametrize("sWindow,iExit,bEffect", [
    ("after-dispatch", 24, False), ("after-effect", 23, True),
])
def testOwnedBridgeCrashAfterDispatchHoldsInsteadOfReplaying(tmp_path, sWindow, iExit, bEffect):
    dictController, dictTemplate = _ftBuildOwnedBridgeFixture(tmp_path)
    assert _fdictCommitOwnedAction(dictController, dictTemplate, "persist-intent")["sDecision"] == "ALLOW"
    processDriver = _fprocessRunOwnedBridgeDriver(
        tmp_path, dictController, dictTemplate, "publish", sWindow)
    assert processDriver.returncode == iExit, processDriver.stderr
    pathCounter = tmp_path / "effects" / "counter.txt"
    assert pathCounter.exists() == bEffect
    dictResult = _fdictCommitOwnedAction(dictController, dictTemplate, "publish")
    assert dictResult["sReason"] == "NO_BLIND_REPLAY"
    assert pathCounter.exists() == bEffect
    if bEffect:
        assert pathCounter.read_text(encoding="ascii") == "1"
    listEvents = [json.loads(baLine) for baLine in
                  Path(dictController["sJournalPath"]).read_bytes().splitlines()]
    assert sum(dictEvent["sEventKind"] == "coordinator-dispatch-intent"
               for dictEvent in listEvents) == 1


def testOwnedRestartReconstructsReconciliationWithoutAnotherChild(tmp_path):
    dictController, dictTemplate = _ftBuildOwnedBridgeFixture(tmp_path)
    _fdictCommitOwnedAction(dictController, dictTemplate, "persist-intent")
    _fdictCommitOwnedAction(dictController, dictTemplate, "publish")
    _fnWriteOwnedAcknowledgement(dictController, dictTemplate["dictRequest"])
    processFirst = _fprocessRunOwnedBridgeDriver(
        tmp_path, dictController, dictTemplate, "reconcile", "none")
    assert processFirst.returncode == 0, processFirst.stderr
    assert json.loads(processFirst.stdout)["sReason"] == "RECONCILE_EXISTING"
    processSecond = _fprocessRunOwnedBridgeDriver(
        tmp_path, dictController, dictTemplate, "reconcile", "none")
    assert processSecond.returncode == 0, processSecond.stderr
    assert json.loads(processSecond.stdout)["sReason"] == "ALREADY_RECONCILED"
    assert (tmp_path / "effects" / "counter.txt").read_text(encoding="ascii") == "1"


@pytest.mark.falsification
@pytest.mark.parametrize("sCounterField", ["iEpoch", "iRound"])
def testOwnedBridgeRejectsStaleAcceptedExitBeforeJournalOrEffect(tmp_path, sCounterField):
    """Kills: dropping exact current full-subject matching at a phase EXIT.

    Both the original fact and its expected-subject map name the same earlier
    round/epoch. Their internal agreement cannot authorize this later exit.
    """
    dictController, dictTemplate = _ftBuildOwnedBridgeFixture(tmp_path)
    dictState = json.loads(Path(dictController["sStatePath"]).read_bytes())
    dictState["dictSubject"]["sPhase"] = "runtime-review"
    _fnSelectFixtureBarrier(dictState, "runtime-accepted")
    dictState["listBarrierFacts"][0]["dictSubject"][sCounterField] -= 1
    dictState["dictBarrierSubjects"]["runtime-accepted"][sCounterField] -= 1
    dictTemplate["dictSubject"] = deepcopy(dictState["dictSubject"])
    dictTemplate["sNextPhase"] = "implementation"
    _fnWriteOwnedAuthority(dictController, dictState)
    pathCounter = Path(dictController["sEffectRoot"]) / "counter.txt"
    pathCounter.write_bytes(b"7")
    baJournalBefore = Path(dictController["sJournalPath"]).read_bytes()
    dictResult = _fdictCommitOwnedAction(dictController, dictTemplate, "advance-phase")
    assert dictResult["sDecision"] == "REFUSE"
    assert dictResult["sReason"] == "EXIT_BARRIER_CURRENT_SUBJECT_MISMATCH"
    assert Path(dictController["sJournalPath"]).read_bytes() == baJournalBefore
    assert pathCounter.read_bytes() == b"7"


@pytest.mark.falsification
@pytest.mark.parametrize("sCounterField", ["iEpoch", "iRound"])
def testOwnedBridgeCannotDispatchOnUncarriedEarlierGuideAcceptance(tmp_path, sCounterField):
    """Kills: removing the immutable ENTRY phase-authority requirement.

    The real request, lock, journal, bridge and child-effect counter are used.
    A genuine-shaped fixture acceptance remains original; it is never relabeled.
    """
    dictController, dictTemplate = _ftBuildOwnedBridgeFixture(tmp_path)
    dictState = json.loads(Path(dictController["sStatePath"]).read_bytes())
    dictState["dictSubject"]["sPhase"] = "admission-controls"
    _fnSelectFixtureBarrier(dictState, "guide-accepted")
    dictFact = dictState["listBarrierFacts"][0]
    dictFact["dictSubject"]["sPhase"] = "guide-review"
    dictFact["dictSubject"][sCounterField] -= 1
    dictState["dictBarrierSubjects"]["guide-accepted"] = deepcopy(dictFact["dictSubject"])
    pathRequest = Path(dictController["sRequestRoot"]) / "effect-alpha.json"
    dictPayload = json.loads(pathRequest.read_bytes())
    dictPayload["sTaskClass"] = "admission"
    baPayload = json.dumps(dictPayload, sort_keys=True).encode("utf-8")
    pathRequest.write_bytes(baPayload)
    dictTemplate["dictRequest"].update(
        sTaskClass="admission", sRequestSha256=hashlib.sha256(baPayload).hexdigest())
    dictState["saAdmissionRequestSha256"] = [dictTemplate["dictRequest"]["sRequestSha256"]]
    dictTemplate["dictSubject"] = deepcopy(dictState["dictSubject"])
    _fnWriteOwnedAuthority(dictController, dictState)
    pathCounter = Path(dictController["sEffectRoot"]) / "counter.txt"
    pathCounter.write_bytes(b"11")
    baJournalBefore = Path(dictController["sJournalPath"]).read_bytes()
    dictIntent = _fdictCommitOwnedAction(dictController, dictTemplate, "persist-intent")
    dictPublish = _fdictCommitOwnedAction(dictController, dictTemplate, "publish")
    assert pathCounter.read_bytes() == b"11"
    assert Path(dictController["sJournalPath"]).read_bytes() == baJournalBefore
    assert dictIntent["sReason"] == dictPublish["sReason"] == "ENTRY_PHASE_AUTHORITY_MISSING"


def testOwnedBridgeCarriesExactRuntimeExitThroughRealDispatchAndReload(tmp_path):
    dictController, dictTemplate = _ftBuildOwnedBridgeFixture(tmp_path)
    dictState = json.loads(Path(dictController["sStatePath"]).read_bytes())
    dictState["dictSubject"]["sPhase"] = "runtime-review"
    _fnSelectFixtureBarrier(dictState, "runtime-accepted")
    dictOriginalFact = deepcopy(dictState["listBarrierFacts"][0])
    listOriginalFacts = deepcopy(dictState["listBarrierFacts"])
    dictTemplate["dictSubject"] = deepcopy(dictState["dictSubject"])
    dictTemplate["sNextPhase"] = "implementation"
    _fnWriteOwnedAuthority(dictController, dictState)
    dictAdvance = _fdictCommitOwnedAction(dictController, dictTemplate, "advance-phase")
    assert dictAdvance["sDecision"] == "ALLOW"
    dictNextSubject = deepcopy(dictState["dictSubject"])
    dictNextSubject["sPhase"] = "implementation"
    dictExpectedEdge = {"sTransitionKind": "phase-advance", "dictFromSubject": dictState["dictSubject"],
                        "dictToSubject": dictNextSubject,
                        "dictExitBarrierFact": dictOriginalFact}
    dictReload = campaignCoordinatorBridge.fdictReadControllerState(dictController)
    assert dictReload["listSubjectTransitions"] == [dictExpectedEdge]
    assert dictReload["listBarrierFacts"] == listOriginalFacts
    dictTemplate.pop("sNextPhase")
    dictTemplate["dictSubject"] = dictNextSubject
    assert _fdictCommitOwnedAction(dictController, dictTemplate, "persist-intent")["sDecision"] == "ALLOW"
    assert _fdictCommitOwnedAction(dictController, dictTemplate, "publish")["sDecision"] == "ALLOW"
    assert (Path(dictController["sEffectRoot"]) / "counter.txt").read_bytes() == b"1"
    dictReload = campaignCoordinatorBridge.fdictReadControllerState(dictController)
    assert dictReload["listSubjectTransitions"] == [dictExpectedEdge]
    assert dictReload["listBarrierFacts"] == listOriginalFacts


@pytest.mark.falsification
def testOwnedBridgeRejectsWriterSerializedLineageRemovalOnReload(tmp_path):
    """Kills: adopting a committed next state without validating phase lineage."""
    dictController, dictTemplate = _ftBuildOwnedBridgeFixture(tmp_path)
    dictState = json.loads(Path(dictController["sStatePath"]).read_bytes())
    dictState["dictSubject"]["sPhase"] = "runtime-review"
    _fnSelectFixtureBarrier(dictState, "runtime-accepted")
    dictTemplate["dictSubject"] = deepcopy(dictState["dictSubject"])
    dictTemplate["sNextPhase"] = "implementation"
    _fnWriteOwnedAuthority(dictController, dictState)
    dictAdvance = _fdictCommitOwnedAction(dictController, dictTemplate, "advance-phase")
    assert dictAdvance["sDecision"] == "ALLOW"
    dictForged = deepcopy(dictAdvance["dictNextState"])
    dictForged["listSubjectTransitions"] = []
    dictProposal = deepcopy(dictTemplate)
    dictProposal.pop("sNextPhase")
    dictProposal.update(sAction="persist-intent", dictSubject=deepcopy(dictForged["dictSubject"]))
    with campaignJournalWriter.contextLockJournal(Path(dictController["sJournalPath"])) as tLocked:
        fileJournal, dictSnapshot = tLocked
        campaignJournalWriter.fdictAppendLockedEvent(fileJournal, dictSnapshot, {
            "sActorId": "chair", "sEventKind": "coordinator-transition", "dictData": {
                "dictProposal": dictProposal, "dictNextState": dictForged,
                "sDecision": "ALLOW", "sReason": "PERSIST_INTENT"}})
    with pytest.raises(ValueError, match="non-phase transition rewrote phase authority"):
        campaignCoordinatorBridge.fdictReadControllerState(dictController)
    assert not (Path(dictController["sEffectRoot"]) / "counter.txt").exists()
    assert len(Path(dictController["sJournalPath"]).read_bytes().splitlines()) == 2



def _fdictWriteProvenanceFixture(pathFile, jsonValue):
    baContent = (json.dumps(jsonValue, sort_keys=True, separators=(",", ":")) + "\n").encode()
    pathFile.write_bytes(baContent)
    pathFile.chmod(0o600)
    return {"sPath": str(pathFile), "iBytes": len(baContent),
            "sSha256": hashlib.sha256(baContent).hexdigest()}


def _fdictCreateOriginalFixtureReport(dictController, pathRoot, sName, dictFields, dictRecipient=None):
    """Build synthetic provenance files through the real canonical writer.

    These fixture reviewer identities and envelopes confer no live authority.
    The actual campaign parser is exercised without stubbed verifiers.
    """
    dictRecipient = dictRecipient or {"sRole": "fixture-reviewer", "sConversationId": "fixture-conversation"}
    sRole = dictRecipient["sRole"]
    sConversation = dictRecipient["sConversationId"]
    sInstructionType = dictRecipient.get("sInstructionType", "review")
    pathPacket = pathRoot / (sName + ".packet.json")
    pathReport = pathRoot / (sName + ".report.json")
    dictPacket = {"sScope": "owned-synthetic-provenance"}
    if "sMembershipDecisionSha256" in dictRecipient:
        dictPacket.update(sRole=sRole, sConversationId=sConversation, sInstructionId=sName,
                         sInstructionType=sInstructionType,
                         sMembershipDecisionSha256=dictRecipient["sMembershipDecisionSha256"])
    dictPacketPin = _fdictWriteProvenanceFixture(pathPacket, dictPacket)
    dictInstruction = {"sInstructionId": sName, "sTaskId": "owned-document-subject-fixture",
        "sInstructionType": sInstructionType, "sPhase": "historical-document-review",
        "sRound": "original-review-round", "sScope": "owned-synthetic-provenance",
        "sInstruction": "Synthetic test DATA; no external reviewer was contacted.",
        "saTargetRoles": [sRole], "dictAssignments": {sRole: {
            "sExpectedConversationId": sConversation, "sPacketPath": str(pathPacket),
            "sOutputPath": str(pathReport), "sPacketDigest": dictPacketPin["sSha256"]}}}
    if "sMembershipDecisionSha256" in dictRecipient:
        dictInstruction["sMembershipDecisionSha256"] = dictRecipient["sMembershipDecisionSha256"]
    with campaignJournalWriter.contextLockJournal(Path(dictController["sJournalPath"])) as tLocked:
        fileJournal, dictSnapshot = tLocked
        dictAfter = campaignJournalWriter.fdictAppendLockedEvent(fileJournal, dictSnapshot, {
            "sActorId": "chair", "sEventKind": "council-instruction-published",
            "dictData": {}, "dictInstruction": dictInstruction})
    dictEvent = dictAfter["listEvents"][-1]
    dictInstruction = dictEvent["dictInstruction"]
    dictInstructionPin = _fdictWriteProvenanceFixture(pathRoot / (sName + ".instruction.json"), dictInstruction)
    dictReport = {"sRole": sRole, "sConversationId": sConversation,
        "sInstructionId": sName, "sTaskId": "owned-document-subject-fixture",
        "iSequence": dictEvent["iSequence"], "sInstructionDigest": dictInstruction["sInstructionDigest"],
        "sPhase": "historical-document-review", "sRound": "original-review-round",
        "sPacketDigest": dictPacketPin["sSha256"], "sVerdict": "ACCEPT", **dictFields}
    if "sMembershipDecisionSha256" in dictRecipient:
        dictReport["sInstructionType"] = sInstructionType
        dictReport["sMembershipDecisionSha256"] = dictRecipient["sMembershipDecisionSha256"]
    dictReportPin = _fdictWriteProvenanceFixture(pathReport, dictReport)
    dictReceipt = {sKey: dictReport[sKey] for sKey in (
        "sRole", "sConversationId", "sInstructionId", "iSequence", "sInstructionDigest")}
    dictReceipt.update(sState="completed", sOutputDigest=dictReportPin["sSha256"], sOutputPath=str(pathReport))
    dictReceiptPin = _fdictWriteProvenanceFixture(pathRoot / (sName + ".receipt.json"), dictReceipt)
    dictLinePin = _fdictWriteProvenanceFixture(pathRoot / (sName + ".original-line.json"), dictReceipt)
    return {"dictReportPin": dictReportPin, "dictReceiptPin": dictReceiptPin,
            "dictOriginalLinePin": dictLinePin, "dictInstructionPin": dictInstructionPin,
            "dictPacketPin": dictPacketPin}


def _fdictWriteOwnedProvenancePromotion(dictController, pathRoot, dictMembershipPin,
                                       dictMembership, dictState, dictAdapters,
                                       dictActivationScopePin=None, sName="owned-promotion"):
    """Pin the actual owned parser/adapter sources without authorizing campaign use."""
    dictSources = {"campaignCoordinator.py": Path(campaignCoordinatorBridge.campaignCoordinator.__file__),
        "campaignCoordinatorBridge.py": Path(campaignCoordinatorBridge.__file__),
        "campaignJournalWriter.py": Path(campaignJournalWriter.__file__)}
    dictAdapterPin = {"sPath": str(Path(__file__)), "iBytes": Path(__file__).stat().st_size,
        "sSha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    dictBindings = {sKey: {"dictSourcePin": dictAdapterPin, "sFunction": fnAdapter.__code__.co_name}
        for sKey, fnAdapter in dictAdapters.items()}
    dictPromotion = {"sState": "OWNED_FIXTURE_COORDINATOR_PROMOTION_NOT_OPERATIONAL",
        "sOperationalRole": "owned-fixture", "iChairUid": os.getuid(),
        "sControllerSha256": hashlib.sha256(json.dumps(dictController, sort_keys=True,
            separators=(",", ":"), allow_nan=False).encode()).hexdigest(),
        "sInitialStateSha256": hashlib.sha256(Path(dictController["sStatePath"]).read_bytes()).hexdigest(),
        "sAuthoritySchema": "owned-fixture-authorities-v4",
        "sGuideSha256": dictState["dictSubject"]["sGuideSha256"],
        "sMembershipSha256": dictMembershipPin["sSha256"],
        "dictSources": {sKey: hashlib.sha256(pathFile.read_bytes()).hexdigest() for sKey, pathFile in dictSources.items()},
        "dictAdapterSources": dictBindings, "dictActivationScopePin": dictActivationScopePin,
        "dictOriginalReviews": {}}
    dictFields = {sKey: dictPromotion[sKey] for sKey in ("sControllerSha256", "sInitialStateSha256",
        "sAuthoritySchema", "sGuideSha256", "sMembershipSha256", "dictAdapterSources", "iChairUid")}
    dictFields.update(bAcceptCoordinatorPromotion=True, dictPromotedSources=dictPromotion["dictSources"],
        sOperationalRole="owned-fixture", sActivationScopeSha256=(
            "" if dictActivationScopePin is None else dictActivationScopePin["sSha256"]))
    dictReviewers = dictMembership.get("dictActiveReviewers")
    if dictReviewers is None:
        dictReviewer = dictMembership["dictActiveReviewer"]
        dictReviewers = {dictReviewer["sRole"]: dictReviewer}
    for sRole, dictReviewer in dictReviewers.items():
        dictRecipient = {**dictReviewer, "sMembershipDecisionSha256": dictMembershipPin["sSha256"]}
        dictIndependent = _fdictCreateOriginalFixtureReport(dictController, pathRoot,
            sName + "-" + sRole + "-independent", dictFields,
            {**dictRecipient, "sInstructionType": "independent-review"})
        dictCross = _fdictCreateOriginalFixtureReport(dictController, pathRoot,
            sName + "-" + sRole + "-cross", {**dictFields,
                "sOriginalIndependentReportSha256": dictIndependent["dictReportPin"]["sSha256"]},
            {**dictRecipient, "sInstructionType": "cross-review"})
        dictPromotion["dictOriginalReviews"][sRole] = {"dictIndependent": dictIndependent, "dictCrossReview": dictCross}
    return _fdictWriteProvenanceFixture(pathRoot / (sName + ".json"), dictPromotion)


def _ftBuildCampaignDocumentSubjectFixture(pathRoot, sBarrier, sCounterField):
    dictController, _ = _ftBuildOwnedBridgeFixture(pathRoot)
    dictSources = {"campaignCoordinator.py": Path(campaignCoordinatorBridge.campaignCoordinator.__file__),
                   "campaignCoordinatorBridge.py": Path(campaignCoordinatorBridge.__file__),
                   "campaignJournalWriter.py": Path(campaignJournalWriter.__file__)}
    dictController["saAllowedReadRoots"] = list(dict.fromkeys(
        [str(pathRoot), str(Path(__file__).parent)] + [str(pathFile.parent) for pathFile in dictSources.values()]))
    dictState = json.loads(Path(dictController["sStatePath"]).read_bytes())
    dictMembershipPin = _fdictWriteProvenanceFixture(pathRoot / "membership.json", {
        "saActiveMembers": ["chair", "fixture-reviewer"], "dictActiveReviewer": {
            "sRole": "fixture-reviewer", "sConversationId": "fixture-conversation"}})
    dictState["saMembers"] = ["chair", "fixture-reviewer"]
    dictState["dictSubject"].update(sMembershipSha256=dictMembershipPin["sSha256"],
        sPhase="guide-review" if sBarrier == "guide-accepted" else "strategy-review",
        sInstallationId=None, sContextSha256=None, sRuntimeScopeSha256=None)
    dictOriginalSubject = deepcopy(dictState["dictSubject"])
    dictOriginalSubject[sCounterField] -= 1
    dictChairPin = _fdictWriteProvenanceFixture(pathRoot / "chair.json", {"sVerdict": "ACCEPT", "sScope": "synthetic-owned-document"})
    dictReportFields = {"sCandidateDocumentSha256": "2" * 64,
        "sSourceManifestSha256": "9" * 64, "sGuideScopeSha256": "a" * 64}
    dictIndependent = _fdictCreateOriginalFixtureReport(dictController, pathRoot, "original-independent", dictReportFields)
    dictCross = _fdictCreateOriginalFixtureReport(dictController, pathRoot, "original-cross", dictReportFields)
    dictRawSubject = ({"sDocumentSha256": "2" * 64, "sSourceManifestSha256": "9" * 64, "sScopeSha256": "a" * 64}
                      if sBarrier == "guide-accepted" else {"sDocumentSha256": "1" * 64})
    dictAgreementPin = _fdictWriteProvenanceFixture(pathRoot / "agreement.json", {
        "sVerdict": "ACCEPT", "sResolution": "UNANIMOUS_SUPPORT",
        "sState": "WAYPOINT_IMPLEMENTATION_GUIDE_AGREED" if sBarrier == "guide-accepted" else "CAMPAIGN_STRATEGY_AGREED",
        "dictAuthority": {"sMembershipDecisionSha256": dictMembershipPin["sSha256"], "saParticipatingMembers": dictState["saMembers"]},
        "dictSubject": dictRawSubject})
    dictFact = {"sAuthorityKind": "council-review", "sSubjectAdoptionSha256": "", "sBarrier": sBarrier, "dictSubject": dictOriginalSubject,
        "saMembers": dictState["saMembers"], "sVerdict": "ACCEPT",
        "dictReports": {"fixture-reviewer": {"sIndependentSha256": dictIndependent["dictReportPin"]["sSha256"],
            "sCrossReviewSha256": dictCross["dictReportPin"]["sSha256"]},
            "chair": {"sIndependentSha256": dictChairPin["sSha256"], "sCrossReviewSha256": dictChairPin["sSha256"]}},
        "sReceiptSha256": dictIndependent["dictReceiptPin"]["sSha256"], "sAgreementSha256": dictAgreementPin["sSha256"]}
    dictRecord = {"dictFact": dictFact, "dictAgreementPin": dictAgreementPin,
        "dictOriginalReview": dictIndependent, "dictOriginalCrossReview": dictCross, "dictChairPin": dictChairPin}
    dictRecord["dictSubjectAdoptionPin"] = _fdictWriteProvenanceFixture(pathRoot / "subject-adoption.json", {
        "sState": "CHAIR_ADOPTS_EXISTING_DOCUMENT_FOR_EXACT_COORDINATOR_SUBJECT", "sBarrier": sBarrier,
        "dictCoordinatorSubject": dictOriginalSubject, "dictAgreementPin": dictAgreementPin,
        "dictIndependentReportPin": dictIndependent["dictReportPin"], "dictCrossReviewReportPin": dictCross["dictReportPin"],
        "dictOriginalInstructionPin": dictIndependent["dictInstructionPin"], "dictChairPin": dictChairPin,
        "bEpochRoundAndPhaseAreChairProjection": True, "bFreshReviewerAcceptanceOfCoordinatorSubjectClaimed": False})
    dictFact["sSubjectAdoptionSha256"] = dictRecord["dictSubjectAdoptionPin"]["sSha256"]
    dictState["listBarrierFacts"] = [dictFact]
    # The current phase is waiting for its exact normalized subject, not relabeling the old fact.
    dictState["dictBarrierSubjects"] = {sBarrier: deepcopy(dictState["dictSubject"])}
    _fdictWriteProvenanceFixture(Path(dictController["sStatePath"]), dictState)
    dictMembership = {"saActiveMembers": ["chair", "fixture-reviewer"], "dictActiveReviewer": {
        "sRole": "fixture-reviewer", "sConversationId": "fixture-conversation"}}
    dictAdapters = _fdictBuildOwnedAdapters()
    dictPromotionPin = _fdictWriteOwnedProvenancePromotion(dictController, pathRoot,
        dictMembershipPin, dictMembership, dictState, dictAdapters)
    dictCatalog = {"dictMembershipPin": dictMembershipPin, "dictPromotionPin": dictPromotionPin,
        "listBarriers": [dictRecord], "listHistoricalBarriers": [], "saAdmissionRequestPins": [],
        "dictContextPin": None, "dictRuntimePin": None, "dictActivationPermitPin": None, "dictInstallationPin": None,
        "bOwnedFixtureOnly": True}
    _fdictWriteProvenanceFixture(Path(dictController["sEvidencePath"]), dictCatalog)
    return dictController, dictCatalog, dictAdapters, dictState


@pytest.mark.falsification
@pytest.mark.parametrize("sBarrier", ["guide-accepted", "strategy-accepted"])
@pytest.mark.parametrize("sCounterField", ["iEpoch", "iRound"])
def testCampaignProvenanceRejectsProjectedDocumentAxesWithoutNewAdoption(tmp_path, sBarrier, sCounterField):
    """Kills: bypassing the exact pinned chair document-subject adoption join.

    Real parser paths read actual owned canonical instructions, original report,
    receipt, agreement, promotion and source files. All identities are explicit
    synthetic test DATA; this test neither contacts nor claims a real reviewer.
    Only projected epoch/round changes; the accepted original bytes stay fixed.
    """
    dictController, dictCatalog, dictAdapters, dictInitial = _ftBuildCampaignDocumentSubjectFixture(tmp_path, sBarrier, sCounterField)
    dictRecord = dictCatalog["listBarriers"][0]
    saPins = [dictRecord["dictAgreementPin"], dictRecord["dictChairPin"], dictRecord["dictSubjectAdoptionPin"]]
    saPins.extend(dictRecord[sKey][sPin] for sKey in ("dictOriginalReview", "dictOriginalCrossReview")
                  for sPin in ("dictReportPin", "dictReceiptPin", "dictOriginalLinePin", "dictInstructionPin", "dictPacketPin"))
    dictOriginalBytes = {dictPin["sPath"]: Path(dictPin["sPath"]).read_bytes() for dictPin in saPins}
    dictBefore = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    assert dictBefore["listBarrierFacts"][0]["dictSubject"][sCounterField] == dictInitial["dictSubject"][sCounterField] - 1
    assert dictBefore["dictSubject"][sCounterField] == dictInitial["dictSubject"][sCounterField]
    baJournal = Path(dictController["sJournalPath"]).read_bytes()
    dictRecord["dictFact"]["dictSubject"][sCounterField] += 1
    _fdictWriteProvenanceFixture(Path(dictController["sEvidencePath"]), dictCatalog)
    with pytest.raises(ValueError, match="document subject adoption differs"):
        campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    assert Path(dictController["sJournalPath"]).read_bytes() == baJournal
    assert all(Path(sPath).read_bytes() == baContent for sPath, baContent in dictOriginalBytes.items())
    assert not (Path(dictController["sEffectRoot"]) / "counter.txt").exists()



def _fdictCreateMemberBarrierFixture(dictController, pathRoot, dictMembershipPin, dictMembership,
                                     dictSubject, sName, sBarrier="guide-accepted", bAdoptDocument=True):
    """Create owned synthetic reports, instructions and receipts, never live votes."""
    dictReviewers = dictMembership.get("dictActiveReviewers")
    if dictReviewers is None:
        dictReviewer = dictMembership["dictActiveReviewer"]
        dictReviewers = {dictReviewer["sRole"]: dictReviewer}
    dictReviews = {}
    if sBarrier == "guide-accepted":
        dictFields = {"sCandidateDocumentSha256": dictSubject["sGuideSha256"],
            "sSourceManifestSha256": "9" * 64, "sGuideScopeSha256": "a" * 64}
        dictRawSubject = {"sDocumentSha256": dictSubject["sGuideSha256"],
            "sSourceManifestSha256": "9" * 64, "sScopeSha256": "a" * 64}
        sAgreementState = "WAYPOINT_IMPLEMENTATION_GUIDE_AGREED"
    elif sBarrier == "strategy-accepted":
        dictFields = {"sCandidateDocumentSha256": dictSubject["sPlanSha256"]}
        dictRawSubject = {"sDocumentSha256": dictSubject["sPlanSha256"]}
        sAgreementState = "CAMPAIGN_STRATEGY_AGREED"
    else:
        assert sBarrier == "quality-accepted"
        dictFields = {"dictSubject": deepcopy(dictSubject)}
        dictRawSubject = deepcopy(dictSubject)
        sAgreementState = "WAYPOINT_QUALITY_AGREED"
        bAdoptDocument = False
    if not bAdoptDocument:
        dictFields["dictSubject"] = deepcopy(dictSubject)
    dictIndependentReports = {}
    for sRole, dictReviewer in dictReviewers.items():
        dictRecipient = {**dictReviewer, "sMembershipDecisionSha256": dictMembershipPin["sSha256"]}
        dictIndependentReports[sRole] = _fdictCreateOriginalFixtureReport(dictController, pathRoot,
            sName + "-" + sRole + "-independent", dictFields,
            {**dictRecipient, "sInstructionType": "independent-review"})
    dictCiPin = _fdictCreateOwnedCiMatrixFixture(pathRoot, dictSubject, sName) if sBarrier == "quality-accepted" else None
    for sRole, dictReviewer in dictReviewers.items():
        dictRecipient = {**dictReviewer, "sMembershipDecisionSha256": dictMembershipPin["sSha256"]}
        dictIndependent = dictIndependentReports[sRole]
        dictCrossFields = {**dictFields, "sOriginalIndependentReportSha256": dictIndependent["dictReportPin"]["sSha256"]}
        if dictCiPin is not None:
            dictCrossFields.update(sCiMatrixSha256=dictCiPin["sSha256"],
                sAssessmentScope="POST_CI_ADVANCEMENT_REAFFIRMATION_OF_UNCHANGED_SOURCE")
        dictCross = _fdictCreateOriginalFixtureReport(dictController, pathRoot,
            sName + "-" + sRole + "-cross", dictCrossFields,
            {**dictRecipient, "sInstructionType": "cross-review"})
        dictReviews[sRole] = {"dictIndependent": dictIndependent, "dictCrossReview": dictCross}
    dictChair = {"sVerdict": "ACCEPT", "sScope": "owned-synthetic-three-member-provenance",
        "dictSubject": deepcopy(dictSubject)}
    if dictCiPin is not None:
        dictChair["sCiMatrixSha256"] = dictCiPin["sSha256"]
    dictChairPin = _fdictWriteProvenanceFixture(pathRoot / (sName + "-chair.json"), dictChair)
    dictAgreementPin = _fdictWriteProvenanceFixture(pathRoot / (sName + "-agreement.json"), {
        "sVerdict": "ACCEPT", "sResolution": "UNANIMOUS_SUPPORT", "sState": sAgreementState,
        "dictAuthority": {"sMembershipDecisionSha256": dictMembershipPin["sSha256"],
                          "saParticipatingMembers": dictMembership["saActiveMembers"]},
        "dictSubject": dictRawSubject,
        **({"dictCoordinatorSubject": deepcopy(dictSubject)} if not bAdoptDocument else {}),
        **({"sCiMatrixSha256": dictCiPin["sSha256"]} if dictCiPin is not None else {})})
    dictFact = {"sAuthorityKind": "council-review", "sSubjectAdoptionSha256": "", "sBarrier": sBarrier, "dictSubject": deepcopy(dictSubject),
        "saMembers": dictMembership["saActiveMembers"], "sVerdict": "ACCEPT",
        "dictReports": {}, "sAgreementSha256": dictAgreementPin["sSha256"], "sReceiptSha256": ""}
    dictRecord = {"dictFact": dictFact, "dictAgreementPin": dictAgreementPin,
        "dictChairPin": dictChairPin, "dictMembershipPin": dictMembershipPin,
        "dictOriginalReviews": dictReviews, "dictSubjectAdoptionPin": None}
    if sBarrier == "quality-accepted":
        dictRecord["dictCiMatrixPin"] = dictCiPin
    _fnRefreshMemberBarrierFixture(pathRoot, dictRecord, sName, bAdoptDocument)
    return dictRecord


def _fnRefreshMemberBarrierFixture(pathRoot, dictRecord, sName, bAdoptDocument=True):
    dictReviews = dictRecord["dictOriginalReviews"]
    dictRecord["dictFact"]["dictReports"] = {sRole: {
        "sIndependentSha256": dictSlots["dictIndependent"]["dictReportPin"]["sSha256"],
        "sCrossReviewSha256": dictSlots["dictCrossReview"]["dictReportPin"]["sSha256"]}
        for sRole, dictSlots in dictReviews.items()}
    dictRecord["dictFact"]["dictReports"]["chair"] = {
        "sIndependentSha256": dictRecord["dictChairPin"]["sSha256"],
        "sCrossReviewSha256": dictRecord["dictChairPin"]["sSha256"]}
    dictRecord["dictFact"]["sReceiptSha256"] = dictReviews[sorted(dictReviews)[0]]["dictIndependent"]["dictReceiptPin"]["sSha256"]
    if bAdoptDocument and dictRecord["dictFact"]["sBarrier"] in ("guide-accepted", "strategy-accepted"):
        dictRecord["dictSubjectAdoptionPin"] = _fdictWriteProvenanceFixture(pathRoot / (sName + "-adoption.json"), {
            "sState": "CHAIR_ADOPTS_EXISTING_DOCUMENT_FOR_EXACT_COORDINATOR_SUBJECT",
            "sBarrier": dictRecord["dictFact"]["sBarrier"], "dictCoordinatorSubject": dictRecord["dictFact"]["dictSubject"],
            "dictAgreementPin": dictRecord["dictAgreementPin"], "dictOriginalMembershipPin": dictRecord["dictMembershipPin"],
            "dictOriginalReviews": dictReviews, "dictChairPin": dictRecord["dictChairPin"],
            "bEpochRoundAndPhaseAreChairProjection": True, "bFreshReviewerAcceptanceOfCoordinatorSubjectClaimed": False})
        dictRecord["dictFact"]["sSubjectAdoptionSha256"] = dictRecord["dictSubjectAdoptionPin"]["sSha256"]

    else:
        dictRecord["dictSubjectAdoptionPin"] = None
        dictRecord["dictFact"]["sSubjectAdoptionSha256"] = ""


def _fdictCreateOwnedCiMatrixFixture(pathRoot, dictSubject, sName):
    """Use physically owned synthetic CI records; never claim a real provider run."""
    dictCheckPin = _fdictWriteProvenanceFixture(pathRoot / (sName + "-check.json"), {
        "name": "owned-required-check", "head_sha": "d" * 40, "conclusion": "success"})
    return _fdictWriteProvenanceFixture(pathRoot / (sName + "-ci.json"), {
        "sState": "ACTUAL_REQUIRED_CI_MATRIX_FOR_EXACT_PUBLIC_SUBJECT",
        "sSourceSha256": dictSubject["sSourceSha256"], "sGuideSha256": dictSubject["sGuideSha256"],
        "sPublicCommitSha": "d" * 40, "saRequiredCheckNames": ["owned-required-check"],
        "dictCheckPins": {"owned-required-check": dictCheckPin}})


def _fdictCreateTechnicalBarrierFixture(dictController, pathRoot, dictMembershipPin,
                                       dictSubject, sBarrier, sName, sResult="SATISFIED"):
    dictPinNames = {
        "source-preparation-complete": ("source", "strategy", "provenance"),
        "controls-complete": ("controls", "captures", "source", "guide"),
        "runtime-accepted": ("installation", "context", "runtime", "guide"),
        "implementation-complete": ("wave", "captures", "source", "guide"),
        "settlement-complete": ("activation", "captures", "writers", "ci", "source", "guide"),
    }
    dictConditionNames = {
        "source-preparation-complete": ("bRequiredSourcePrepared", "bAcceptedStrategyApplied"),
        "controls-complete": ("bRequiredControlsVerified",),
        "runtime-accepted": ("bInstallationAndContextVerified", "bNativeScopeVerified", "bWithinExistingGrant"),
        "implementation-complete": ("bRequiredWaveEvidenceRetained", "bAllEffectsKnownSettled", "bGuideOutcomeConditionsVerified"),
        "settlement-complete": ("bActivationVerified", "bAllNormalWritersRouted", "bAllEffectsKnownSettled",
                                "bLostAckReconciliationVerified", "bOwnedBridgeRestartVerified", "bRequiredCiMatrixPassed"),
    }
    dictPins = {}
    dictAxisPaths = {"source": pathRoot / "subject-source.json", "strategy": pathRoot / "subject-strategy.json",
        "guide": pathRoot / "subject-guide.json", "installation": Path(dictController["sInstallationPath"]),
        "context": pathRoot / "context.json", "runtime": pathRoot / "runtime.json"}
    for sKey in dictPinNames[sBarrier]:
        if sKey in dictAxisPaths:
            sAxis = {"source": "sSourceSha256", "strategy": "sPlanSha256", "guide": "sGuideSha256",
                "installation": "sInstallationId", "context": "sContextSha256", "runtime": "sRuntimeScopeSha256"}[sKey]
            listMatches = [pathFile for pathFile in pathRoot.glob("*.json")
                if hashlib.sha256(pathFile.read_bytes()).hexdigest() == dictSubject[sAxis]
                and (sKey != "installation" or str(pathFile) != dictController["sInstallationPath"])]
            assert listMatches
            pathFile = listMatches[0]
            baContent = pathFile.read_bytes()
            dictPins[sKey] = {"sPath": str(pathFile), "iBytes": len(baContent), "sSha256": hashlib.sha256(baContent).hexdigest()}
        elif sKey == "ci":
            dictPins[sKey] = _fdictCreateOwnedCiMatrixFixture(pathRoot, dictSubject, sName)
        elif sKey == "activation":
            dictAdapters = _fdictBuildOwnedAdapters()
            dictAdapterPin = {"sPath": str(Path(__file__)), "iBytes": Path(__file__).stat().st_size,
                "sSha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
            dictPins[sKey] = _fdictWriteProvenanceFixture(pathRoot / (sName + "-activation.json"), {
                "sState": "ACTUAL_CLOSING_ACTIVATION_AND_RESTART_EVIDENCE",
                "dictControllerSources": {"campaignCoordinator.py": hashlib.sha256(Path(campaignCoordinatorBridge.campaignCoordinator.__file__).read_bytes()).hexdigest(),
                    "campaignCoordinatorBridge.py": hashlib.sha256(Path(campaignCoordinatorBridge.__file__).read_bytes()).hexdigest(),
                    "campaignJournalWriter.py": hashlib.sha256(Path(campaignJournalWriter.__file__).read_bytes()).hexdigest()},
                "dictAdapterSources": {sName: {"dictSourcePin": dictAdapterPin, "sFunction": fnAdapter.__code__.co_name}
                    for sName, fnAdapter in dictAdapters.items()},
                "bActivationVerified": True, "bLostAckReconciliationVerified": True, "bOwnedBridgeRestartVerified": True})
        else:
            dictPins[sKey] = _fdictWriteProvenanceFixture(pathRoot / (sName + "-" + sKey + ".json"),
                {"sState": "OWNED_FIXTURE_EVIDENCE_NOT_OPERATIONAL", "sBarrier": sBarrier, "sStatus": "PASS"})
    dictObservationPin = _fdictWriteProvenanceFixture(pathRoot / (sName + "-observation.json"),
        {"sState": "OWNED_FIXTURE_LITERAL_OBSERVATION", "sStatus": "PASS"})
    dictManifest = {"sState": "ACTUAL_CHAIR_TECHNICAL_EVIDENCE", "sBarrier": sBarrier,
        "dictSubject": deepcopy(dictSubject), "dictEvidencePins": dictPins,
        "dictConditions": {sKey: True for sKey in dictConditionNames[sBarrier]},
        "listObservations": [{"sObservationId": "owned-literal-status", "sOutcome": "PASS",
            "sDisposition": "REPORTED_ONLY", "dictResultPin": dictObservationPin, "saOutcomePath": ["sStatus"]}],
        "dictFormalModelRequirement": {"bRequired": False, "dictResultPin": None, "saOutcomePath": []},
        "bFailureAcceptedAsSuccess": False}
    dictManifestPin = _fdictWriteProvenanceFixture(pathRoot / (sName + "-evidence.json"), dictManifest)
    dictSigner = {"sRole": "chair", "iUid": os.getuid()}
    dictDecision = {"sState": "CHAIR_TECHNICAL_BARRIER_DECISION", "sBarrier": sBarrier,
        "dictSubject": deepcopy(dictSubject), "dictMembershipPin": dictMembershipPin,
        "dictSigner": dictSigner, "sResult": sResult, "dictEvidenceManifestPin": dictManifestPin,
        "bCouncilVerdictClaimed": False, "bFailureAcceptedAsSuccess": False}
    dictDecisionPin = _fdictWriteProvenanceFixture(pathRoot / (sName + "-decision.json"), dictDecision)
    return {"dictFact": {"sAuthorityKind": "chair-technical", "sBarrier": sBarrier,
        "dictSubject": deepcopy(dictSubject), "dictSigner": dictSigner, "sResult": sResult,
        "sDecisionSha256": dictDecisionPin["sSha256"], "sEvidenceManifestSha256": dictManifestPin["sSha256"]},
        "dictDecisionPin": dictDecisionPin, "dictEvidenceManifestPin": dictManifestPin}


def _ftBuildOwnedProvenanceFixture(pathRoot, sPhase="guide-review", sBarrier="guide-accepted", bNativeReady=False):
    dictController, _ = _ftBuildOwnedBridgeFixture(pathRoot)
    dictSources = {"campaignCoordinator.py": Path(campaignCoordinatorBridge.campaignCoordinator.__file__),
        "campaignCoordinatorBridge.py": Path(campaignCoordinatorBridge.__file__),
        "campaignJournalWriter.py": Path(campaignJournalWriter.__file__)}
    dictController["saAllowedReadRoots"] = list(dict.fromkeys(
        [str(pathRoot), str(Path(__file__).parent)] + [str(pathFile.parent) for pathFile in dictSources.values()]))
    dictMembership = {"saActiveMembers": ["chair", "fixture-reviewer-one", "fixture-reviewer-two"],
        "dictActiveReviewers": {sRole: {"sRole": sRole, "sConversationId": "owned-conversation-" + sRole}
            for sRole in ("fixture-reviewer-one", "fixture-reviewer-two")}}
    dictMembershipPin = _fdictWriteProvenanceFixture(pathRoot / "membership-three.json", dictMembership)
    dictState = json.loads(Path(dictController["sStatePath"]).read_bytes())
    dictState["saMembers"] = dictMembership["saActiveMembers"]
    dictState["dictSubject"].update(sMembershipSha256=dictMembershipPin["sSha256"], sPhase=sPhase,
        sInstallationId=None, sContextSha256=None, sRuntimeScopeSha256=None)
    for sAxis, sLabel in (("sSourceSha256", "source"), ("sPlanSha256", "strategy"), ("sGuideSha256", "guide")):
        dictAxisPin = _fdictWriteProvenanceFixture(pathRoot / ("subject-" + sLabel + ".json"), {
            "sState": "OWNED_FIXTURE_SUBJECT_DOCUMENT", "sKind": sLabel})
        dictState["dictSubject"][sAxis] = dictAxisPin["sSha256"]
    dictInstallationPin = None
    dictContextPin = None
    dictRuntimePin = None
    if bNativeReady:
        pathInstallation = Path(dictController["sInstallationPath"])
        baInstallation = pathInstallation.read_bytes()
        pathRetained = pathRoot / "installation-retained.json"
        pathRetained.write_bytes(baInstallation)
        pathRetained.chmod(0o600)
        sInstallation = hashlib.sha256(baInstallation).hexdigest()
        dictInstallationPin = {"sPath": str(pathRetained), "iBytes": len(baInstallation), "sSha256": sInstallation}
        dictContextPin = _fdictWriteProvenanceFixture(pathRoot / "context.json", {
            "sState": "ACTUAL_CONTEXT_VERIFIED_BY_CHAIR_UNDER_ACCEPTED_GUIDE", "sInstallationSha256": sInstallation})
        dictRuntimePin = _fdictWriteProvenanceFixture(pathRoot / "runtime.json", {
            "sState": "FROZEN_POST_W0_ACTUAL_RUNTIME_SCOPE", "sInstallationSha256": sInstallation})
        dictState["dictSubject"].update(sInstallationId=sInstallation,
            sContextSha256=dictContextPin["sSha256"], sRuntimeScopeSha256=dictRuntimePin["sSha256"])
    if sBarrier in ("guide-accepted", "strategy-accepted", "quality-accepted"):
        dictRecord = _fdictCreateMemberBarrierFixture(dictController, pathRoot, dictMembershipPin,
            dictMembership, dictState["dictSubject"], "current-three", sBarrier)
    else:
        dictRecord = _fdictCreateTechnicalBarrierFixture(dictController, pathRoot, dictMembershipPin,
            dictState["dictSubject"], sBarrier, "current-technical")
    dictState["listBarrierFacts"] = [dictRecord["dictFact"]]
    dictState["dictBarrierSubjects"] = {sBarrier: deepcopy(dictState["dictSubject"])}
    _fdictWriteProvenanceFixture(Path(dictController["sStatePath"]), dictState)
    dictAdapters = _fdictBuildOwnedAdapters()
    dictPromotionPin = _fdictWriteOwnedProvenancePromotion(dictController, pathRoot,
        dictMembershipPin, dictMembership, dictState, dictAdapters)
    dictCatalog = {"dictMembershipPin": dictMembershipPin, "dictPromotionPin": dictPromotionPin,
        "listBarriers": [dictRecord], "listHistoricalBarriers": [], "saAdmissionRequestPins": [],
        "dictContextPin": dictContextPin, "dictRuntimePin": dictRuntimePin, "dictActivationPermitPin": None,
        "dictInstallationPin": dictInstallationPin,
        "bOwnedFixtureOnly": True}
    _fdictWriteProvenanceFixture(Path(dictController["sEvidencePath"]), dictCatalog)
    return dictController, dictCatalog, dictAdapters, dictMembership


def _ftBuildThreeMemberCampaignFixture(pathRoot):
    return _ftBuildOwnedProvenanceFixture(pathRoot)


def _fnAssertMemberCampaignRefusal(dictController, dictCatalog, dictAdapters, sReason):
    _fdictWriteProvenanceFixture(Path(dictController["sEvidencePath"]), dictCatalog)
    baJournal = Path(dictController["sJournalPath"]).read_bytes()
    with pytest.raises(ValueError, match=sReason):
        campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    assert Path(dictController["sJournalPath"]).read_bytes() == baJournal
    assert not (Path(dictController["sEffectRoot"]) / "counter.txt").exists()


def testThreeMemberCampaignReadsEveryOriginalChain(tmp_path):
    """Read every original owned-file chain through the real campaign parser."""
    dictController, dictCatalog, dictAdapters, dictMembership = _ftBuildThreeMemberCampaignFixture(tmp_path)
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    assert dictState["saMembers"] == ["chair", "fixture-reviewer-one", "fixture-reviewer-two"]
    assert dictState["listBarrierFacts"] == [dictCatalog["listBarriers"][0]["dictFact"]]
    assert set(dictState["listBarrierFacts"][0]["dictReports"]) == set(dictMembership["saActiveMembers"])
    assert dictState["listSubjectTransitions"] == []
    assert not (Path(dictController["sEffectRoot"]) / "counter.txt").exists()


@pytest.mark.parametrize("sMutation,sReason", [
    ("missing-member", "every required reviewer"),
    ("duplicated-member", "original instruction targets do not match its actual reviewer membership"),
    ("missing-cross", "independent and cross-review"),
    ("independent-reused-as-cross", "review stage"),
    ("extra-member", "every required reviewer"),
])
def testThreeMemberCampaignRejectsIncompleteOrDuplicatedVotes(tmp_path, sMutation, sReason):
    dictController, dictCatalog, dictAdapters, _ = _ftBuildThreeMemberCampaignFixture(tmp_path)
    campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictReviews = dictCatalog["listBarriers"][0]["dictOriginalReviews"]
    if sMutation == "missing-member":
        del dictReviews["fixture-reviewer-two"]
    elif sMutation == "duplicated-member":
        dictReviews["fixture-reviewer-two"] = deepcopy(dictReviews["fixture-reviewer-one"])
    elif sMutation == "missing-cross":
        del dictReviews["fixture-reviewer-two"]["dictCrossReview"]
    elif sMutation == "independent-reused-as-cross":
        dictReviews["fixture-reviewer-two"]["dictCrossReview"] = deepcopy(dictReviews["fixture-reviewer-two"]["dictIndependent"])
    else:
        dictReviews["fixture-reviewer-absent"] = deepcopy(dictReviews["fixture-reviewer-one"])
    _fnAssertMemberCampaignRefusal(dictController, dictCatalog, dictAdapters, sReason)


@pytest.mark.parametrize("sMutation,sReason", [
    ("wrong-conversation", "actual packet/recipient|addressed current original reviewer"),
    ("wrong-membership", "another membership decision"),
    ("wrong-document", "different Guide subject"),
    ("wrong-independent-link", "original independent report"),
])
def testThreeMemberCampaignRejectsGenuineButInapplicableReport(tmp_path, sMutation, sReason):
    dictController, dictCatalog, dictAdapters, dictMembership = _ftBuildThreeMemberCampaignFixture(tmp_path)
    campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictRecord = dictCatalog["listBarriers"][0]
    dictIndependent = dictRecord["dictOriginalReviews"]["fixture-reviewer-two"]["dictIndependent"]
    dictRecipient = {**dictMembership["dictActiveReviewers"]["fixture-reviewer-two"],
                     "sMembershipDecisionSha256": dictCatalog["dictMembershipPin"]["sSha256"], "sInstructionType": "cross-review"}
    dictFields = {"sCandidateDocumentSha256": "2" * 64, "sSourceManifestSha256": "9" * 64,
                  "sGuideScopeSha256": "a" * 64, "sOriginalIndependentReportSha256": dictIndependent["dictReportPin"]["sSha256"]}
    if sMutation == "wrong-conversation":
        dictRecipient["sConversationId"] = "owned-unrelated-conversation"
    elif sMutation == "wrong-membership":
        dictRecipient["sMembershipDecisionSha256"] = "b" * 64
    elif sMutation == "wrong-document":
        dictFields["sCandidateDocumentSha256"] = "b" * 64
    else:
        dictFields["sOriginalIndependentReportSha256"] = "b" * 64
    dictRecord["dictOriginalReviews"]["fixture-reviewer-two"]["dictCrossReview"] = _fdictCreateOriginalFixtureReport(
        dictController, tmp_path, "inapplicable-reviewer-two-cross", dictFields, dictRecipient)
    _fnRefreshMemberBarrierFixture(tmp_path, dictRecord, "current-three")
    _fnAssertMemberCampaignRefusal(dictController, dictCatalog, dictAdapters, sReason)


@pytest.mark.parametrize("sArtifact", ["dictPacketPin", "dictReceiptPin", "dictOriginalLinePin", "dictInstructionPin"])
def testThreeMemberCampaignReadsSecondReviewersActualArtifact(tmp_path, sArtifact):
    dictController, dictCatalog, dictAdapters, _ = _ftBuildThreeMemberCampaignFixture(tmp_path)
    campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictPins = dictCatalog["listBarriers"][0]["dictOriginalReviews"]["fixture-reviewer-two"]["dictCrossReview"]
    pathArtifact = Path(dictPins[sArtifact]["sPath"])
    pathArtifact.write_bytes(pathArtifact.read_bytes() + b" ")
    _fnAssertMemberCampaignRefusal(dictController, dictCatalog, dictAdapters, "authority pin|authority file")


@pytest.mark.parametrize("sMutation", ["missing-member", "missing-cross", "wrong-initial-state"])
def testThreeMemberPromotionRequiresEveryExactStageAndInitialState(tmp_path, sMutation):
    dictController, dictCatalog, dictAdapters, _ = _ftBuildThreeMemberCampaignFixture(tmp_path)
    campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictPromotion = json.loads(Path(dictCatalog["dictPromotionPin"]["sPath"]).read_bytes())
    if sMutation == "missing-member":
        del dictPromotion["dictOriginalReviews"]["fixture-reviewer-two"]
    elif sMutation == "missing-cross":
        del dictPromotion["dictOriginalReviews"]["fixture-reviewer-two"]["dictCrossReview"]
    else:
        dictState = json.loads(Path(dictController["sStatePath"]).read_bytes())
        dictState["dictSubject"]["iRound"] += 1
        _fdictWriteProvenanceFixture(Path(dictController["sStatePath"]), dictState)
        dictPromotion["sInitialStateSha256"] = hashlib.sha256(Path(dictController["sStatePath"]).read_bytes()).hexdigest()
    dictCatalog["dictPromotionPin"] = _fdictWriteProvenanceFixture(Path(dictCatalog["dictPromotionPin"]["sPath"]), dictPromotion)
    _fnAssertMemberCampaignRefusal(dictController, dictCatalog, dictAdapters, "every required reviewer|independent and cross-review|exact initial membership and state")


def testHistoricalTwoMemberAgreementKeepsItsOwnMembership(tmp_path):
    dictController, dictCatalog, dictAdapters, _ = _ftBuildThreeMemberCampaignFixture(tmp_path)
    dictMembership = {"saActiveMembers": ["chair", "fixture-reviewer"], "dictActiveReviewer": {
        "sRole": "fixture-reviewer", "sConversationId": "fixture-conversation"}}
    dictMembershipPin = _fdictWriteProvenanceFixture(tmp_path / "membership-historical-two.json", dictMembership)
    dictSubject = deepcopy(dictCatalog["listBarriers"][0]["dictFact"]["dictSubject"])
    dictSubject.update(sMembershipSha256=dictMembershipPin["sSha256"], iEpoch=1)
    dictHistorical = _fdictCreateMemberBarrierFixture(dictController, tmp_path, dictMembershipPin,
        dictMembership, dictSubject, "historical-two")
    dictCatalog["listHistoricalBarriers"] = [dictHistorical]
    _fdictWriteProvenanceFixture(Path(dictController["sEvidencePath"]), dictCatalog)
    dictBefore = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    assert len(dictBefore["listBarrierFacts"]) == 1
    assert dictBefore["listBarrierFacts"][0]["saMembers"] == ["chair", "fixture-reviewer-one", "fixture-reviewer-two"]
    assert dictHistorical["dictFact"]["saMembers"] == ["chair", "fixture-reviewer"]
    dictCatalog["listBarriers"].append(dictCatalog["listHistoricalBarriers"].pop())
    _fnAssertMemberCampaignRefusal(dictController, dictCatalog, dictAdapters, "current barrier.*current membership")


@pytest.mark.parametrize("bExtraTarget,bWrongConversation", [(False, False), (True, False), (False, True)])
def testThreeMemberImmutableInstructionSelectsItsOwnRecipient(tmp_path, bExtraTarget, bWrongConversation):
    dictController, dictCatalog, _, dictMembership = _ftBuildThreeMemberCampaignFixture(tmp_path)
    sRole = "fixture-reviewer-two"
    pathPacket = tmp_path / "recipient-two.packet.json"
    dictPacketPin = _fdictWriteProvenanceFixture(pathPacket, {"sScope": "owned-single-recipient"})
    dictInstruction = {"sInstructionId": "owned-addressed-two", "sMembershipDecisionSha256": dictCatalog["dictMembershipPin"]["sSha256"],
        "saTargetRoles": [sRole], "dictAssignments": {sRole: {
            "sExpectedConversationId": dictMembership["dictActiveReviewers"][sRole]["sConversationId"],
            "sPacketPath": str(pathPacket), "sOutputPath": str(tmp_path / "recipient-two.report.json"),
            "sPacketDigest": dictPacketPin["sSha256"]}}}
    if bExtraTarget:
        dictInstruction["saTargetRoles"].append("fixture-reviewer-one")
        dictInstruction["dictAssignments"]["fixture-reviewer-one"] = deepcopy(dictInstruction["dictAssignments"][sRole])
    if bWrongConversation:
        dictInstruction["dictAssignments"][sRole]["sExpectedConversationId"] = "owned-unrelated-conversation"
    dictPayload = {"sKind": "instruction", "sIdentity": "owned-addressed-two", "sWorkerId": sRole,
                   "sTaskClass": "", "iLeaseGeneration": 0, "dictPayload": {"dictInstruction": dictInstruction}}
    dictPin = _fdictWriteProvenanceFixture(Path(dictController["sRequestRoot"]) / "owned-recipient-two.json", dictPayload)
    dictRequest = {sKey: jsonValue for sKey, jsonValue in dictPayload.items() if sKey != "dictPayload"}
    dictRequest.update(sEffectId="owned-recipient-two", sRequestSha256=dictPin["sSha256"])
    baJournal = Path(dictController["sJournalPath"]).read_bytes()
    if bExtraTarget or bWrongConversation:
        with pytest.raises(ValueError, match="actual current membership|actual packet/recipient"):
            campaignCoordinatorBridge._fnRequireInstructionRouting(dictController, dictRequest, dictPayload["dictPayload"]["dictInstruction"])
    else:
        assert campaignCoordinatorBridge._fnRequireInstructionRouting(dictController, dictRequest, dictPayload["dictPayload"]["dictInstruction"]) is None
    assert Path(dictController["sJournalPath"]).read_bytes() == baJournal
    assert not (Path(dictController["sEffectRoot"]) / "counter.txt").exists()



def testThreeMemberReportAndPacketPinsCanNameRetainedCopies(tmp_path):
    """Owned custody copies preserve original assignment paths without relabeling them."""
    dictController, dictCatalog, dictAdapters, _ = _ftBuildThreeMemberCampaignFixture(tmp_path)
    campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictRecord = dictCatalog["listBarriers"][0]
    dictPins = dictRecord["dictOriginalReviews"]["fixture-reviewer-two"]["dictCrossReview"]
    dictOriginal = deepcopy(dictPins)
    for sSlot in ("dictReportPin", "dictPacketPin"):
        pathOriginal = Path(dictPins[sSlot]["sPath"])
        pathCopy = tmp_path / ("custody-copy-" + pathOriginal.name)
        pathCopy.write_bytes(pathOriginal.read_bytes())
        dictPins[sSlot] = {**dictPins[sSlot], "sPath": str(pathCopy)}
        pathOriginal.unlink()
    _fnRefreshMemberBarrierFixture(tmp_path, dictRecord, "current-three")
    _fdictWriteProvenanceFixture(Path(dictController["sEvidencePath"]), dictCatalog)
    baJournal = Path(dictController["sJournalPath"]).read_bytes()
    dictAfter = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    assert dictAfter["listBarrierFacts"] == [dictRecord["dictFact"]]
    assert all(dictPins[sSlot]["sSha256"] == dictOriginal[sSlot]["sSha256"]
               and dictPins[sSlot]["sPath"] != dictOriginal[sSlot]["sPath"]
               and not Path(dictOriginal[sSlot]["sPath"]).exists()
               for sSlot in ("dictReportPin", "dictPacketPin"))
    assert Path(dictController["sJournalPath"]).read_bytes() == baJournal
    assert not (Path(dictController["sEffectRoot"]) / "counter.txt").exists()


@pytest.mark.parametrize("sPhase,sBarrier,sNextPhase", [
    ("admission-controls", "controls-complete", "runtime-review"),
    ("runtime-review", "runtime-accepted", "implementation"),
    ("implementation", "implementation-complete", "quality-review"),
    ("settlement", "settlement-complete", "strategy-review"),
])
def testTechnicalExitUsesExactChairEvidenceWithoutInventedReviewerVotes(sPhase, sBarrier, sNextPhase):
    dictState, dictProposal = _ftBuildDecisionFixture(sKind="instruction")
    dictState["dictSubject"]["sPhase"] = sPhase
    _fnSelectFixtureBarrier(dictState, sBarrier)
    dictProposal.pop("dictRequest")
    dictProposal.update(sAction="advance-phase", sNextPhase=sNextPhase,
                        dictSubject=deepcopy(dictState["dictSubject"]))
    dictFact = deepcopy(dictState["listBarrierFacts"][0])
    assert set(dictFact) == {"sAuthorityKind", "sBarrier", "dictSubject", "dictSigner",
                             "sResult", "sDecisionSha256", "sEvidenceManifestSha256"}
    dictResult = fdictCheckDecision(dictState, dictProposal)
    assert dictResult["sDecision"] == "ALLOW" and dictResult["sReason"] == "ADVANCE_PHASE"
    assert dictResult["dictNextState"]["listSubjectTransitions"][-1]["dictExitBarrierFact"] == dictFact
    assert dictState["listBarrierFacts"][0] == dictFact


@pytest.mark.parametrize("sDamage,sReason,sDecision", [
    ("missing", "BARRIER_MISSING", "HOLD"),
    ("wrong-signer-role", "MALFORMED_INPUT", "REFUSE"),
    ("wrong-signer-uid", "BARRIER_MEMBERS_MISMATCH", "REFUSE"),
    ("missing-evidence-digest", "MALFORMED_INPUT", "REFUSE"),
    ("missing-decision-digest", "MALFORMED_INPUT", "REFUSE"),
    ("wrong-authority-kind", "MALFORMED_INPUT", "REFUSE"),
    ("technical-quality", "MALFORMED_INPUT", "REFUSE"),
    ("invented-review-fields", "MALFORMED_INPUT", "REFUSE"),
    ("unsatisfied", "TECHNICAL_GATE_UNSATISFIED", "REFUSE"),
    ("indeterminate", "TECHNICAL_EVIDENCE_INDETERMINATE", "HOLD"),
    ("wrong-subject", "BARRIER_SUBJECT_MISMATCH", "REFUSE"),
])
def testTechnicalFactCannotSubstituteMissingOrForeignAuthority(sDamage, sReason, sDecision):
    dictState, dictProposal = _ftBuildDecisionFixture()
    dictFact = dictState["listBarrierFacts"][0]
    if sDamage == "missing":
        dictState["listBarrierFacts"] = []
    elif sDamage == "wrong-signer-role":
        dictFact["dictSigner"]["sRole"] = "reviewer-1"
    elif sDamage == "wrong-signer-uid":
        dictFact["dictSigner"]["iUid"] = 502
    elif sDamage == "missing-evidence-digest":
        dictFact["sEvidenceManifestSha256"] = ""
    elif sDamage == "missing-decision-digest":
        dictFact["sDecisionSha256"] = ""
    elif sDamage == "wrong-authority-kind":
        dictFact["sAuthorityKind"] = "council-review"
    elif sDamage == "technical-quality":
        dictFact["sBarrier"] = "quality-accepted"
    elif sDamage == "invented-review-fields":
        dictFact["dictReports"] = {}
    elif sDamage == "unsatisfied":
        dictFact["sResult"] = "UNSATISFIED"
    elif sDamage == "indeterminate":
        dictFact["sResult"] = "INDETERMINATE"
    else:
        dictFact["dictSubject"]["sSourceSha256"] = "a" * 64
    dictBefore = deepcopy(dictState)
    dictResult = fdictCheckDecision(dictState, dictProposal)
    assert (dictResult["sDecision"], dictResult["sReason"]) == (sDecision, sReason)
    assert dictState == dictBefore and dictResult["listIntents"] == []


@pytest.mark.parametrize("sBarrier", ["strategy-accepted", "guide-accepted", "quality-accepted"])
def testCouncilBarrierCannotBeReplacedByChairTechnicalAssertion(sBarrier):
    dictState, dictProposal = _ftBuildDecisionFixture(sKind="instruction")
    dictFact = dictState["listBarrierFacts"][0]
    dictFact["sBarrier"] = sBarrier
    assert fdictCheckDecision(dictState, dictProposal)["sReason"] == "MALFORMED_INPUT"


def _ftBuildActivationDecisionFixture(sKind="task", sAction="persist-intent"):
    dictState, dictProposal = _ftBuildDecisionFixture(sAction=sAction, sKind=sKind)
    dictState["dictSubject"]["sPhase"] = "quality-review"
    dictQuality = _fdictBuildFixtureBarrier(dictState, "quality-accepted")
    dictFrom = deepcopy(dictState["dictSubject"])
    dictState["dictSubject"]["sPhase"] = "settlement"
    dictState["listBarrierFacts"] = [dictQuality]
    dictState["dictBarrierSubjects"] = {"quality-accepted": deepcopy(dictFrom)}
    dictState["listSubjectTransitions"] = [{"sTransitionKind": "phase-advance", "dictFromSubject": dictFrom,
        "dictToSubject": deepcopy(dictState["dictSubject"]), "dictExitBarrierFact": deepcopy(dictQuality)}]
    sPermitId = "activation-" + dictQuality["sAgreementSha256"]
    dictState["dictActivationPermit"] = {"sPermitId": sPermitId,
        "dictSubject": deepcopy(dictState["dictSubject"]), "dictQualityExitFact": deepcopy(dictQuality),
        "sPromotionSha256": "a" * 64, "sScopeSha256": "b" * 64,
        "dictPermitPin": {"sPath": "/owned/permit.json", "iBytes": 1, "sSha256": "c" * 64},
        "sInstructionRequestSha256": "6" * 64, "sTaskRequestSha256": "7" * 64}
    dictProposal["dictSubject"] = deepcopy(dictState["dictSubject"])
    dictProposal["dictRequest"].update(sTaskClass="activation", sActivationPermitId=sPermitId,
        sRequestSha256="6" * 64 if sKind == "instruction" else "7" * 64)
    return dictState, dictProposal


@pytest.mark.parametrize("sKind", ["instruction", "task"])
def testExactQualityCarryAllowsOnlyItsBoundedActivationRequest(sKind):
    dictState, dictProposal = _ftBuildActivationDecisionFixture(sKind)
    dictBefore = deepcopy(dictState)
    dictResult = fdictCheckDecision(dictState, dictProposal)
    assert dictResult["sReason"] == "PERSIST_INTENT" and dictResult["sDecision"] == "ALLOW"
    assert dictResult["dictNextState"]["dictEffects"]["effect-alpha"]["dictRequest"] == dictProposal["dictRequest"]
    assert dictState == dictBefore


@pytest.mark.parametrize("sStage", ["INTENT", "PUBLISHED", "OBSERVED", "RECEIPT",
                                      "ACKNOWLEDGED", "INDETERMINATE", "SUPERSEDED", "RECONCILED"])
@pytest.mark.parametrize("sKind", ["instruction", "task"])
def testAnyDurableActivationStageConsumesItsPermitKindForOtherEffect(sStage, sKind):
    """Every retained stage consumes the pure policy slot; no effect-changing kill is inferred."""
    dictState, dictProposal = _ftBuildActivationDecisionFixture(sKind)
    dictRequest = deepcopy(dictProposal["dictRequest"])
    dictState["dictEffects"]["effect-alpha"] = {"dictRequest": dictRequest, "sStage": sStage}
    dictProposal["dictRequest"]["sEffectId"] = "effect-other"
    dictResult = fdictCheckDecision(dictState, dictProposal)
    assert (dictResult["sDecision"], dictResult["sReason"]) == ("REFUSE", "ACTIVATION_SLOT_ALREADY_USED")
    assert dictResult["listIntents"] == []


@pytest.mark.parametrize("sDamage,sReason", [
    ("no-permit", "ACTIVATION_PERMIT_MISSING_OR_WRONG_SUBJECT"),
    ("wrong-id", "ACTIVATION_PERMIT_MISSING_OR_WRONG_SUBJECT"),
    ("other-source", "ACTIVATION_PERMIT_MISSING_OR_WRONG_SUBJECT"),
    ("wrong-request", "ACTIVATION_REQUEST_NOT_PERMITTED"),
    ("no-quality-edge", "ACTIVATION_CURRENT_QUALITY_EXIT_MISSING"),
    ("old-quality-members", "ACTIVATION_CURRENT_QUALITY_EXIT_MISSING"),
    ("missing-context", "ACTIVATION_NATIVE_CONTEXT_MISSING"),
])
def testActivationNeverCreatesGeneralSettlementDispatchAuthority(sDamage, sReason):
    dictState, dictProposal = _ftBuildActivationDecisionFixture()
    if sDamage == "no-permit":
        dictState["dictActivationPermit"] = None
    elif sDamage == "wrong-id":
        dictProposal["dictRequest"]["sActivationPermitId"] = "different-permit"
    elif sDamage == "other-source":
        dictState["dictSubject"]["sSourceSha256"] = "a" * 64
        dictState["listSubjectTransitions"] = []
        dictProposal["dictSubject"] = deepcopy(dictState["dictSubject"])
    elif sDamage == "wrong-request":
        dictProposal["dictRequest"]["sRequestSha256"] = "f" * 64
    elif sDamage == "no-quality-edge":
        dictState["listSubjectTransitions"] = []
    elif sDamage == "old-quality-members":
        dictState["saMembers"].append("restored-reviewer")
    else:
        dictState["dictSubject"]["sContextSha256"] = None
        dictQuality = dictState["dictActivationPermit"]["dictQualityExitFact"]
        dictQuality["dictSubject"]["sContextSha256"] = None
        dictState["dictActivationPermit"]["dictSubject"]["sContextSha256"] = None
        dictState["listSubjectTransitions"][0]["dictFromSubject"]["sContextSha256"] = None
        dictState["listSubjectTransitions"][0]["dictToSubject"]["sContextSha256"] = None
        dictState["listSubjectTransitions"][0]["dictExitBarrierFact"] = deepcopy(dictQuality)
        dictProposal["dictSubject"] = deepcopy(dictState["dictSubject"])
    dictResult = fdictCheckDecision(dictState, dictProposal)
    assert (dictResult["sDecision"], dictResult["sReason"]) == ("REFUSE", sReason)
    assert dictResult["listIntents"] == []


@pytest.mark.parametrize("sKind", ["instruction", "task"])
def testOrdinaryRequestsRetainTheirExistingPhaseRules(sKind):
    dictState, dictProposal = _ftBuildActivationDecisionFixture(sKind)
    dictProposal["dictRequest"].pop("sActivationPermitId")
    dictProposal["dictRequest"]["sTaskClass"] = "application" if sKind == "task" else ""
    dictResult = fdictCheckDecision(dictState, dictProposal)
    if sKind == "task":
        assert dictResult["sReason"] == "TASK_PHASE_MISMATCH"
    else:
        assert dictResult["sDecision"] == "ALLOW" and dictResult["sReason"] == "PERSIST_INTENT"
        assert dictResult["dictNextState"]["dictEffects"]["effect-alpha"]["dictRequest"]["sTaskClass"] == ""


def testCompleteTypedPhaseCycleKeepsEveryOriginalExitAndClearsOnlyNativeEpochAxes():
    dictState, dictProposal = _ftBuildDecisionFixture(sKind="instruction")
    dictState["saMembers"] = ["chair", "reviewer-one", "reviewer-two"]
    dictState["dictLease"] = None
    dictState["dictSubject"]["sPhase"] = "source-preparation"
    dictInitialSubject = deepcopy(dictState["dictSubject"])
    listOriginalFacts = []
    dictProposal.pop("dictRequest")
    listSteps = [
        ("source-preparation", "source-preparation-complete", "guide-review", "chair-technical"),
        ("guide-review", "guide-accepted", "admission-controls", "council-review"),
        ("admission-controls", "controls-complete", "runtime-review", "chair-technical"),
        ("runtime-review", "runtime-accepted", "implementation", "chair-technical"),
        ("implementation", "implementation-complete", "quality-review", "chair-technical"),
        ("quality-review", "quality-accepted", "settlement", "council-review"),
        ("settlement", "settlement-complete", "strategy-review", "chair-technical"),
        ("strategy-review", "strategy-accepted", "source-preparation", "council-review"),
    ]
    for sPhase, sBarrier, sNextPhase, sAuthority in listSteps:
        assert dictState["dictSubject"]["sPhase"] == sPhase
        _fnSelectFixtureBarrier(dictState, sBarrier)
        dictFact = deepcopy(dictState["listBarrierFacts"][0])
        assert dictFact["sAuthorityKind"] == sAuthority
        if sAuthority == "chair-technical":
            assert "dictReports" not in dictFact and "saMembers" not in dictFact
        else:
            assert set(dictFact["dictReports"]) == {"chair", "reviewer-one", "reviewer-two"}
        dictProposal.update(sAction="advance-phase", sNextPhase=sNextPhase,
            dictSubject=deepcopy(dictState["dictSubject"]),
            iExpectedRevision=dictState["iRevision"], sExpectedSnapshotSha256=dictState["sSnapshotSha256"])
        dictResult = fdictCheckDecision(dictState, dictProposal)
        assert dictResult["sDecision"] == "ALLOW" and dictResult["sReason"] == "ADVANCE_PHASE"
        dictState = dictResult["dictNextState"]
        listOriginalFacts.append(dictFact)
        assert [dictEdge["dictExitBarrierFact"] for dictEdge in dictState["listSubjectTransitions"]] == listOriginalFacts
    assert dictState["dictSubject"] == {**dictInitialSubject, "iEpoch": dictInitialSubject["iEpoch"] + 1,
        "iRound": 0, "sInstallationId": None, "sContextSha256": None, "sRuntimeScopeSha256": None}
    assert len(dictState["listSubjectTransitions"]) == 8




def _ftBuildReviewSelectionFixture(sPhase="quality-review", sDocumentKind="code-evidence", sAxis="sSourceSha256", bSameDocument=False):
    dictState, _ = _ftBuildDecisionFixture()
    dictState["dictSubject"]["sPhase"] = sPhase
    dictFrom = deepcopy(dictState["dictSubject"])
    dictTo = deepcopy(dictFrom)
    dictTo["iRound"] += 1
    if not bSameDocument:
        dictTo[sAxis] = "f" * 64
    dictSelection = {"sSelectionId": "selection-owned-alpha",
        "dictFromSubject": dictFrom, "dictToSubject": dictTo, "sDocumentKind": sDocumentKind,
        "dictDocumentPin": {"sPath": "/owned/document.json", "iBytes": 19, "sSha256": dictTo[sAxis]},
        "dictProvenancePin": {"sPath": "/owned/provenance.json", "iBytes": 23, "sSha256": "a" * 64},
        "dictSelectionPin": {"sPath": "/owned/selection.json", "iBytes": 29, "sSha256": "b" * 64},
        "sReason": "A separately recorded exact review round requires its own acceptance.",
        "dictSigner": {"sRole": "chair", "iUid": 501}}
    dictProposal = {"sAction": "select-review-subject", "dictSubject": deepcopy(dictFrom),
        "iExpectedRevision": dictState["iRevision"], "sExpectedSnapshotSha256": dictState["sSnapshotSha256"],
        "dictSelection": dictSelection}
    return dictState, dictProposal


@pytest.mark.parametrize("sPhase,sDocumentKind,sAxis", [
    ("quality-review", "code-evidence", "sSourceSha256"),
    ("strategy-review", "campaign-strategy", "sPlanSha256"),
    ("guide-review", "waypoint-implementation-guide", "sGuideSha256"),
])
@pytest.mark.parametrize("bSameDocument", [False, True])
def testReviewSelectionChangesOnlyItsWhitelistedAxisAndFreshRound(sPhase, sDocumentKind, sAxis, bSameDocument):
    dictState, dictProposal = _ftBuildReviewSelectionFixture(sPhase, sDocumentKind, sAxis, bSameDocument)
    dictBefore = deepcopy(dictState)
    dictResult = fdictCheckDecision(dictState, dictProposal)
    assert (dictResult["sDecision"], dictResult["sReason"]) == ("ALLOW", "SELECT_REVIEW_SUBJECT")
    dictNext = dictResult["dictNextState"]
    assert dictNext["dictSubject"] == dictProposal["dictSelection"]["dictToSubject"]
    assert dictNext["dictSubject"]["iRound"] == dictState["dictSubject"]["iRound"] + 1
    assert dictNext["listSubjectTransitions"] == [{"sTransitionKind": "review-selection",
        "dictFromSubject": dictState["dictSubject"], "dictToSubject": dictNext["dictSubject"],
        "dictSelection": dictProposal["dictSelection"]}]
    assert dictNext["listBarrierFacts"] == [] and dictNext["dictBarrierSubjects"] == {}
    assert dictNext["dictLease"] is None and dictNext["dictActivationPermit"] is None
    assert dictState == dictBefore


@pytest.mark.parametrize("sDamage,sReason", [
    ("wrong-kind", "MALFORMED_INPUT"), ("wrong-phase", "MALFORMED_INPUT"),
    ("round-reset", "MALFORMED_INPUT"), ("round-skip", "MALFORMED_INPUT"),
    ("epoch-change", "MALFORMED_INPUT"), ("membership-change", "MALFORMED_INPUT"),
    ("native-context-change", "MALFORMED_INPUT"), ("extra-request", "MALFORMED_INPUT"),
    ("wrong-signer", "REVIEW_SELECTION_SUBJECT_OR_SIGNER_MISMATCH"),
    ("unsettled-effect", "UNRESOLVED_EFFECT"),
])
def testSelectionCannotSmuggleAuthorityOrDiscardUnsettledEffects(sDamage, sReason):
    dictState, dictProposal = _ftBuildReviewSelectionFixture()
    dictSelection = dictProposal["dictSelection"]
    if sDamage == "wrong-kind":
        dictSelection["sDocumentKind"] = "runtime-evidence"
    elif sDamage == "wrong-phase":
        dictSelection["dictFromSubject"]["sPhase"] = "implementation"
    elif sDamage == "round-reset":
        dictSelection["dictToSubject"]["iRound"] = 0
    elif sDamage == "round-skip":
        dictSelection["dictToSubject"]["iRound"] += 1
    elif sDamage == "epoch-change":
        dictSelection["dictToSubject"]["iEpoch"] += 1
    elif sDamage == "membership-change":
        dictSelection["dictToSubject"]["sMembershipSha256"] = "a" * 64
    elif sDamage == "native-context-change":
        dictSelection["dictToSubject"]["sContextSha256"] = "a" * 64
    elif sDamage == "extra-request":
        dictProposal["dictRequest"] = _ftBuildDecisionFixture()[1]["dictRequest"]
    elif sDamage == "wrong-signer":
        dictSelection["dictSigner"]["iUid"] = 502
    else:
        dictRequest = _ftBuildDecisionFixture()[1]["dictRequest"]
        dictState["dictEffects"]["effect-alpha"] = {"dictRequest": dictRequest, "sStage": "INDETERMINATE"}
    dictBefore = deepcopy(dictState)
    dictResult = fdictCheckDecision(dictState, dictProposal)
    assert dictResult["sReason"] == sReason and dictResult["sDecision"] in ("REFUSE", "HOLD")
    assert dictResult["listIntents"] == [] and dictState == dictBefore


@pytest.mark.parametrize("bSameDocument", [False, True])
def testSelectedReviewNeedsFreshCurrentAcceptanceRatherThanOldAdoption(bSameDocument):
    dictState, dictProposal = _ftBuildReviewSelectionFixture(bSameDocument=bSameDocument)
    dictOldFact = _fdictBuildFixtureBarrier(dictState, "quality-accepted")
    dictNext = fdictCheckDecision(dictState, dictProposal)["dictNextState"]
    dictExit = {"sAction": "advance-phase", "sNextPhase": "settlement",
        "dictSubject": deepcopy(dictNext["dictSubject"]), "iExpectedRevision": dictNext["iRevision"],
        "sExpectedSnapshotSha256": dictNext["sSnapshotSha256"]}
    dictRuntimeEntry = _fdictBuildFixtureBarrier(dictNext, "runtime-accepted")
    dictNext["listBarrierFacts"] = [dictOldFact, dictRuntimeEntry]
    dictNext["dictBarrierSubjects"] = {"quality-accepted": deepcopy(dictOldFact["dictSubject"]),
        "runtime-accepted": deepcopy(dictRuntimeEntry["dictSubject"])}
    assert fdictCheckDecision(dictNext, dictExit)["sReason"] == "EXIT_BARRIER_CURRENT_SUBJECT_MISMATCH"
    _fnSelectFixtureBarrier(dictNext, "quality-accepted")
    dictNext["listBarrierFacts"][0]["sSubjectAdoptionSha256"] = "a" * 64
    assert fdictCheckDecision(dictNext, dictExit)["sReason"] == "SELECTED_REVIEW_REQUIRES_FRESH_ACCEPTANCE"
    dictNext["listBarrierFacts"][0]["sSubjectAdoptionSha256"] = ""
    dictResult = fdictCheckDecision(dictNext, dictExit)
    assert dictResult["sReason"] == "ADVANCE_PHASE" and dictResult["sDecision"] == "ALLOW"
    assert dictResult["dictNextState"]["listSubjectTransitions"][0] == dictNext["listSubjectTransitions"][0]



def _fnResealUncommittedOwnedProvenance(dictController, dictCatalog, dictAdapters, dictMembership, sName):
    """Complete fixture arrangement before its first reader or journal transition."""
    listBefore = [json.loads(baLine) for baLine in Path(dictController["sJournalPath"]).read_bytes().splitlines()]
    assert not any(dictEvent["sEventKind"].startswith("coordinator-") for dictEvent in listBefore)
    pathRoot = Path(dictController["sStatePath"]).parent
    dictState = json.loads(Path(dictController["sStatePath"]).read_bytes())
    dictState["listBarrierFacts"] = [dictRecord["dictFact"] for dictRecord in dictCatalog["listBarriers"]]
    dictState["dictBarrierSubjects"] = {dictFact["sBarrier"]: deepcopy(dictFact["dictSubject"])
        for dictFact in dictState["listBarrierFacts"]}
    _fdictWriteProvenanceFixture(Path(dictController["sStatePath"]), dictState)
    dictPromotion = json.loads(Path(dictCatalog["dictPromotionPin"]["sPath"]).read_bytes())
    dictCatalog["dictPromotionPin"] = _fdictWriteOwnedProvenancePromotion(dictController, pathRoot,
        dictCatalog["dictMembershipPin"], dictMembership, dictState, dictAdapters,
        dictPromotion["dictActivationScopePin"], sName)
    _fdictWriteProvenanceFixture(Path(dictController["sEvidencePath"]), dictCatalog)


def _fnReplaceOwnedTechnicalRecord(pathRoot, dictCatalog, dictRecord, dictManifest, sResult, sName):
    dictManifestPin = _fdictWriteProvenanceFixture(pathRoot / (sName + "-evidence.json"), dictManifest)
    dictDecision = json.loads(Path(dictRecord["dictDecisionPin"]["sPath"]).read_bytes())
    dictDecision.update(sResult=sResult, dictEvidenceManifestPin=dictManifestPin)
    dictDecisionPin = _fdictWriteProvenanceFixture(pathRoot / (sName + "-decision.json"), dictDecision)
    dictRecord["dictDecisionPin"] = dictDecisionPin
    dictRecord["dictEvidenceManifestPin"] = dictManifestPin
    dictRecord["dictFact"].update(sResult=sResult,
        sDecisionSha256=dictDecisionPin["sSha256"], sEvidenceManifestSha256=dictManifestPin["sSha256"])
    dictCatalog["listBarriers"] = [dictRecord]


@pytest.mark.parametrize("sPhase,sBarrier", [
    ("source-preparation", "source-preparation-complete"),
    ("admission-controls", "controls-complete"),
    ("runtime-review", "runtime-accepted"),
    ("implementation", "implementation-complete"),
    ("settlement", "settlement-complete"),
])
def testOwnedTechnicalProvenanceReadsRealDecisionEvidenceAndLiteralResult(tmp_path, sPhase, sBarrier):
    dictController, dictCatalog, dictAdapters, _ = _ftBuildOwnedProvenanceFixture(tmp_path, sPhase, sBarrier, bNativeReady=(sBarrier == "runtime-accepted"))
    baJournal = Path(dictController["sJournalPath"]).read_bytes()
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictFact = dictState["listBarrierFacts"][0]
    assert dictFact == dictCatalog["listBarriers"][0]["dictFact"]
    assert dictFact["sAuthorityKind"] == "chair-technical" and dictFact["sResult"] == "SATISFIED"
    assert dictFact["dictSigner"] == {"sRole": "chair", "iUid": os.getuid()}
    assert "dictReports" not in dictFact and "saMembers" not in dictFact
    assert Path(dictController["sJournalPath"]).read_bytes() == baJournal
    assert not (Path(dictController["sEffectRoot"]) / "counter.txt").exists()


@pytest.mark.parametrize("sDamage", ["missing-pin", "missing-condition", "false-condition",
    "literal-result-mismatch", "false-success-label", "formal-timeout-as-complete"])
def testOwnedTechnicalEvidenceCannotManufactureSatisfiedGate(tmp_path, sDamage):
    dictController, dictCatalog, dictAdapters, dictMembership = _ftBuildOwnedProvenanceFixture(
        tmp_path, "admission-controls", "controls-complete")
    dictRecord = dictCatalog["listBarriers"][0]
    dictManifest = json.loads(Path(dictRecord["dictEvidenceManifestPin"]["sPath"]).read_bytes())
    if sDamage == "missing-pin":
        dictManifest["dictEvidencePins"]["captures"] = None
    elif sDamage == "missing-condition":
        dictManifest["dictConditions"]["bRequiredControlsVerified"] = None
    elif sDamage == "false-condition":
        dictManifest["dictConditions"]["bRequiredControlsVerified"] = False
    elif sDamage == "literal-result-mismatch":
        dictManifest["listObservations"][0]["sOutcome"] = "FAIL"
    elif sDamage == "false-success-label":
        dictManifest["bFailureAcceptedAsSuccess"] = True
    else:
        dictResultPin = _fdictWriteProvenanceFixture(tmp_path / "actual-formal-timeout.json", {"sStatus": "INCOMPLETE"})
        dictManifest["dictFormalModelRequirement"] = {"bRequired": True,
            "dictResultPin": dictResultPin, "saOutcomePath": ["sStatus"]}
    _fnReplaceOwnedTechnicalRecord(tmp_path, dictCatalog, dictRecord, dictManifest, "SATISFIED", "negative")
    _fnResealUncommittedOwnedProvenance(dictController, dictCatalog, dictAdapters, dictMembership, "negative-promotion")
    baJournal = Path(dictController["sJournalPath"]).read_bytes()
    with pytest.raises((ValueError, OSError)):
        campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    assert Path(dictController["sJournalPath"]).read_bytes() == baJournal
    assert not (Path(dictController["sEffectRoot"]) / "counter.txt").exists()


def testOwnedRequiredFormalTimeoutRemainsIndeterminateWithoutAReviewVote(tmp_path):
    dictController, dictCatalog, dictAdapters, dictMembership = _ftBuildOwnedProvenanceFixture(
        tmp_path, "admission-controls", "controls-complete")
    dictRecord = dictCatalog["listBarriers"][0]
    dictManifest = json.loads(Path(dictRecord["dictEvidenceManifestPin"]["sPath"]).read_bytes())
    dictResultPin = _fdictWriteProvenanceFixture(tmp_path / "actual-formal-timeout.json", {"sStatus": "INCOMPLETE"})
    dictManifest["dictFormalModelRequirement"] = {"bRequired": True,
        "dictResultPin": dictResultPin, "saOutcomePath": ["sStatus"]}
    _fnReplaceOwnedTechnicalRecord(tmp_path, dictCatalog, dictRecord, dictManifest, "INDETERMINATE", "indeterminate")
    dictGuideEntry = _fdictCreateMemberBarrierFixture(dictController, tmp_path,
        dictCatalog["dictMembershipPin"], dictMembership, dictRecord["dictFact"]["dictSubject"],
        "indeterminate-guide-entry", "guide-accepted")
    dictCatalog["listBarriers"].append(dictGuideEntry)
    _fnResealUncommittedOwnedProvenance(dictController, dictCatalog, dictAdapters, dictMembership, "indeterminate-promotion")
    baJournal = Path(dictController["sJournalPath"]).read_bytes()
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    assert dictState["listBarrierFacts"][0]["sResult"] == "INDETERMINATE"
    dictProposal = {"sAction": "advance-phase", "sNextPhase": "runtime-review",
        "dictSubject": dictState["dictSubject"], "iExpectedRevision": dictState["iRevision"],
        "sExpectedSnapshotSha256": dictState["sSnapshotSha256"]}
    dictResult = campaignCoordinatorBridge.fdictCheckAndCommit(dictController, dictProposal, dictAdapters)
    assert (dictResult["sDecision"], dictResult["sReason"]) == ("HOLD", "TECHNICAL_EVIDENCE_INDETERMINATE")
    assert Path(dictController["sJournalPath"]).read_bytes() == baJournal


def testOwnedClassifiedUnavailableObservationDoesNotBecomeLiteralPass(tmp_path):
    dictController, dictCatalog, dictAdapters, dictMembership = _ftBuildOwnedProvenanceFixture(
        tmp_path, "implementation", "implementation-complete")
    dictRecord = dictCatalog["listBarriers"][0]
    dictManifest = json.loads(Path(dictRecord["dictEvidenceManifestPin"]["sPath"]).read_bytes())
    dictLiteralPin = _fdictWriteProvenanceFixture(tmp_path / "literal-unavailable.json", {"sStatus": "UNAVAILABLE"})
    dictManifest["listObservations"] = [{"sObservationId": "preserved-owned-clock-limitation",
        "sOutcome": "UNAVAILABLE", "sDisposition": "PRESERVED_FACILITY_LIMITATION",
        "dictResultPin": dictLiteralPin, "saOutcomePath": ["sStatus"]}]
    _fnReplaceOwnedTechnicalRecord(tmp_path, dictCatalog, dictRecord, dictManifest, "SATISFIED", "classified")
    _fnResealUncommittedOwnedProvenance(dictController, dictCatalog, dictAdapters, dictMembership, "classified-promotion")
    baJournal = Path(dictController["sJournalPath"]).read_bytes()
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    assert dictState["listBarrierFacts"][0]["sResult"] == "SATISFIED"
    assert json.loads(Path(dictLiteralPin["sPath"]).read_bytes()) == {"sStatus": "UNAVAILABLE"}
    assert json.loads(Path(dictRecord["dictEvidenceManifestPin"]["sPath"]).read_bytes())["listObservations"][0]["sOutcome"] == "UNAVAILABLE"
    assert Path(dictController["sJournalPath"]).read_bytes() == baJournal


def testOwnedProvenanceCannotBeOpenedAsRootCampaignAuthority(tmp_path):
    dictController, _, dictAdapters, _ = _ftBuildOwnedProvenanceFixture(tmp_path)
    baJournal = Path(dictController["sJournalPath"]).read_bytes()
    dictController["sMode"] = "campaign"
    with pytest.raises((ValueError, OSError)):
        campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    assert Path(dictController["sJournalPath"]).read_bytes() == baJournal
    assert not (Path(dictController["sEffectRoot"]) / "counter.txt").exists()



def _fnSetOwnedCurrentRecords(dictController, dictCatalog, listRecords):
    for dictRecord in dictCatalog["listBarriers"]:
        if dictRecord not in dictCatalog["listHistoricalBarriers"]:
            dictCatalog["listHistoricalBarriers"].append(deepcopy(dictRecord))
    dictCatalog["listBarriers"] = listRecords
    _fdictWriteProvenanceFixture(Path(dictController["sEvidencePath"]), dictCatalog)


def _fdictCommitOwnedControl(dictController, dictAdapters, sAction, **dictFields):
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictProposal = {"sAction": sAction, "dictSubject": deepcopy(dictState["dictSubject"]),
        "iExpectedRevision": dictState["iRevision"], "sExpectedSnapshotSha256": dictState["sSnapshotSha256"],
        **dictFields}
    return campaignCoordinatorBridge.fdictCheckAndCommit(dictController, dictProposal, dictAdapters)


def _fdictAdoptOwnedDocumentEntry(pathRoot, dictOriginal, dictSubject, sName):
    dictRecord = deepcopy(dictOriginal)
    dictRecord["dictFact"]["dictSubject"] = deepcopy(dictSubject)
    _fnRefreshMemberBarrierFixture(pathRoot, dictRecord, sName)
    return dictRecord


def _fdictPrepareOwnedBinding(dictController, dictCatalog, dictState, sKind, sName):
    pathRoot = Path(dictController["sStatePath"]).parent
    pathInstallation = Path(dictController["sInstallationPath"])
    baInstallation = pathInstallation.read_bytes()
    recordInstallation = pathInstallation.stat()
    dictProtectedPin = {"sPath": str(pathInstallation), "iBytes": len(baInstallation),
        "sSha256": hashlib.sha256(baInstallation).hexdigest()}
    pathRetained = pathRoot / (sName + "-installation-retained.json")
    pathRetained.write_bytes(baInstallation)
    pathRetained.chmod(0o600)
    dictInstallationPin = {**dictProtectedPin, "sPath": str(pathRetained)}
    if sKind == "native-context":
        dictContextPin = _fdictWriteProvenanceFixture(pathRoot / (sName + "-context.json"), {
            "sState": "ACTUAL_CONTEXT_VERIFIED_BY_CHAIR_UNDER_ACCEPTED_GUIDE",
            "sInstallationSha256": dictInstallationPin["sSha256"]})
        dictRuntimePin = None
    else:
        dictContextPin = dictCatalog["dictContextPin"]
        dictRuntimePin = _fdictWriteProvenanceFixture(pathRoot / (sName + "-runtime.json"), {
            "sState": "FROZEN_POST_W0_ACTUAL_RUNTIME_SCOPE", "sInstallationSha256": dictInstallationPin["sSha256"]})
    dictTo = deepcopy(dictState["dictSubject"])
    dictTo.update(iRound=dictTo["iRound"] + 1, sInstallationId=dictInstallationPin["sSha256"],
        sContextSha256=dictContextPin["sSha256"], sRuntimeScopeSha256=(None if dictRuntimePin is None else dictRuntimePin["sSha256"]))
    dictBinding = {"sBindingKind": sKind, "dictFromSubject": deepcopy(dictState["dictSubject"]),
        "dictToSubject": dictTo, "dictInstallationPin": dictInstallationPin, "dictContextPin": dictContextPin,
        "dictRuntimePin": dictRuntimePin, "dictSigner": {"sRole": "chair", "iUid": os.getuid()},
        "sReason": "Bind actual owned installation/context evidence without a grant."}
    dictIdentityFields = {"iDevice": "st_dev", "iInode": "st_ino", "iUid": "st_uid", "iGid": "st_gid",
        "iMode": "st_mode", "iLinks": "st_nlink", "iBytes": "st_size", "iMtimeNs": "st_mtime_ns", "iCtimeNs": "st_ctime_ns"}
    dictBindingPin = _fdictWriteProvenanceFixture(pathRoot / (sName + "-binding.json"), {
        **dictBinding, "sState": "CHAIR_BINDS_ACTUAL_EXECUTION_CONTEXT",
        "bNewAuthorityGranted": False, "bCouncilVerdictClaimed": False, "iObservedAtEpoch": int(time.time()),
        "dictProtectedInstallationPin": dictProtectedPin,
        "dictProtectedInstallationIdentity": {sKey: getattr(recordInstallation, sField) for sKey, sField in dictIdentityFields.items()}})
    return {**dictBinding, "dictBindingPin": dictBindingPin}


def _fnInstallOwnedBindingCatalog(dictController, dictCatalog, dictBinding):
    for sKey in ("dictInstallationPin", "dictContextPin", "dictRuntimePin"):
        dictCatalog[sKey] = dictBinding[sKey]
    _fdictWriteProvenanceFixture(Path(dictController["sEvidencePath"]), dictCatalog)


def _fnPublishOwnedEffectWithHeldAppend(dictController, dictRequest, fileJournal):
    _fnPublishOwnedEffect(dictController, dictRequest, fileJournal)
    recordBefore = os.fstat(fileJournal.fileno())
    iSequence = campaignJournalWriter.fiAppendJournalLocked(fileJournal, "owned-publication-held-descriptor", {
        "sEffectId": dictRequest["sEffectId"], "sRequestSha256": dictRequest["sRequestSha256"]})
    recordAfter = os.fstat(fileJournal.fileno())
    assert iSequence > 0 and (recordBefore.st_dev, recordBefore.st_ino) == (recordAfter.st_dev, recordAfter.st_ino)


def _ftPrepareOwnedActivationSuffix(dictController, dictCatalog, dictAdapters, dictMembership, dictQuality):
    pathRoot = Path(dictController["sStatePath"]).parent
    dictScopePin = _fdictWriteProvenanceFixture(pathRoot / "activation-scope.json", {
        "sState": "OWNED_FIXTURE_CLOSING_ACTIVATION_SCOPE", "dictSubject": dictQuality["dictFact"]["dictSubject"],
        "sNativeRoleId": "owned-counter", "saNativeArgv": [], "dictNativeSourcePins": {},
        "sInstructionType": "receipt-only", "saInstructionTargetRoles": ["fixture-reviewer-one"],
        "iMaximumNativeTasks": 1, "iMaximumInstructions": 1})
    dictInitial = json.loads(Path(dictController["sStatePath"]).read_bytes())
    dictCatalog["dictPromotionPin"] = _fdictWriteOwnedProvenancePromotion(dictController, pathRoot,
        dictCatalog["dictMembershipPin"], dictMembership, dictInitial, dictAdapters, dictScopePin, "activation-promotion")
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    sPermitId = "activation-" + dictQuality["dictFact"]["sAgreementSha256"]
    dictRequests = {}
    dictRequestPins = {}
    for sKind in ("task", "instruction"):
        sEffect = "activation-" + sKind
        dictPayload = {"sKind": sKind, "sIdentity": "owned-" + sKind + "-once",
            "sWorkerId": "worker-gamma" if sKind == "task" else "fixture-reviewer-one",
            "sTaskClass": "activation", "sActivationPermitId": sPermitId,
            "iLeaseGeneration": dictState["iLeaseGeneration"] + 1 if sKind == "task" else 0,
            "dictPayload": {"sFixtureAction": "increment-counter"}}
        dictPin = _fdictWriteProvenanceFixture(Path(dictController["sRequestRoot"]) / (sEffect + ".json"), dictPayload)
        dictRequests[sKind] = {sKey: jsonValue for sKey, jsonValue in dictPayload.items() if sKey != "dictPayload"}
        dictRequests[sKind].update(sEffectId=sEffect, sRequestSha256=dictPin["sSha256"])
        dictRequestPins[sKind] = dictPin
    dictSubject = deepcopy(dictQuality["dictFact"]["dictSubject"])
    dictSubject["sPhase"] = "settlement"
    dictPermitPin = _fdictWriteProvenanceFixture(pathRoot / "activation-permit.json", {
        "sState": "OWNED_FIXTURE_ACTIVATION_PERMIT_NOT_OPERATIONAL", "sPermitId": sPermitId,
        "dictSubject": dictSubject, "dictQualityExitFact": dictQuality["dictFact"],
        "dictPromotionPin": dictCatalog["dictPromotionPin"], "dictScopePin": dictScopePin,
        "dictInstructionRequestPin": dictRequestPins["instruction"], "dictTaskRequestPin": dictRequestPins["task"],
        "dictNativeCapsulePin": None, "dictSigner": {"sRole": "chair", "iUid": os.getuid()}})
    return dictPermitPin, dictRequests


def _fdictOwnedRequestAction(dictController, dictAdapters, dictRequest, sAction):
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictProposal = {"sAction": sAction, "dictSubject": dictState["dictSubject"],
        "iExpectedRevision": dictState["iRevision"], "sExpectedSnapshotSha256": dictState["sSnapshotSha256"],
        "dictRequest": dictRequest}
    if sAction == "acquire-lease":
        dictProposal["iExpiresAt"] = int(time.time()) + 120
    return campaignCoordinatorBridge.fdictCheckAndCommit(dictController, dictProposal, dictAdapters)



def testOwnedEightPhaseCycleBindsActualContextAndConsumesActivationOncePerKind(tmp_path):
    """Drive owned files/counters and synthetic review provenance, never campaign authority."""
    dictController, dictCatalog, dictAdapters, dictMembership = _ftBuildOwnedProvenanceFixture(
        tmp_path, "source-preparation", "source-preparation-complete")
    dictInitial = json.loads(Path(dictController["sStatePath"]).read_bytes())
    dictPriorSubject = deepcopy(dictInitial["dictSubject"])
    dictPriorSubject.update(iEpoch=dictPriorSubject["iEpoch"] - 1, sPhase="strategy-review")
    dictOriginalStrategy = _fdictCreateMemberBarrierFixture(dictController, tmp_path,
        dictCatalog["dictMembershipPin"], dictMembership, dictPriorSubject, "prior-strategy", "strategy-accepted")
    dictStrategyEntry = _fdictAdoptOwnedDocumentEntry(tmp_path, dictOriginalStrategy,
        dictInitial["dictSubject"], "strategy-entry")
    dictSourceExit = dictCatalog["listBarriers"][0]
    _fnSetOwnedCurrentRecords(dictController, dictCatalog, [dictStrategyEntry, dictSourceExit])
    assert _fdictCommitOwnedControl(dictController, dictAdapters, "advance-phase", sNextPhase="guide-review")["sDecision"] == "ALLOW"
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictGuide = _fdictCreateMemberBarrierFixture(dictController, tmp_path, dictCatalog["dictMembershipPin"],
        dictMembership, dictState["dictSubject"], "guide-exit", "guide-accepted", False)
    dictStrategyGuideEntry = _fdictAdoptOwnedDocumentEntry(tmp_path, dictOriginalStrategy,
        dictState["dictSubject"], "strategy-guide-entry")
    _fnSetOwnedCurrentRecords(dictController, dictCatalog, [dictStrategyGuideEntry, dictGuide])
    assert _fdictCommitOwnedControl(dictController, dictAdapters, "advance-phase", sNextPhase="admission-controls")["sDecision"] == "ALLOW"
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictNative = _fdictPrepareOwnedBinding(dictController, dictCatalog, dictState, "native-context", "cycle-native")
    assert _fdictCommitOwnedControl(dictController, dictAdapters, "bind-execution-context", dictBinding=dictNative)["sDecision"] == "ALLOW"
    _fnInstallOwnedBindingCatalog(dictController, dictCatalog, dictNative)
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictGuideEntry = _fdictAdoptOwnedDocumentEntry(tmp_path, dictGuide, dictState["dictSubject"], "guide-after-native")
    dictControls = _fdictCreateTechnicalBarrierFixture(dictController, tmp_path, dictCatalog["dictMembershipPin"],
        dictState["dictSubject"], "controls-complete", "controls-exit")
    _fnSetOwnedCurrentRecords(dictController, dictCatalog, [dictGuideEntry, dictControls])
    assert _fdictCommitOwnedControl(dictController, dictAdapters, "advance-phase", sNextPhase="runtime-review")["sDecision"] == "ALLOW"
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictRuntimeBinding = _fdictPrepareOwnedBinding(dictController, dictCatalog, dictState, "runtime-scope", "cycle-runtime")
    assert _fdictCommitOwnedControl(dictController, dictAdapters, "bind-execution-context", dictBinding=dictRuntimeBinding)["sDecision"] == "ALLOW"
    _fnInstallOwnedBindingCatalog(dictController, dictCatalog, dictRuntimeBinding)
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictGuideEntry = _fdictAdoptOwnedDocumentEntry(tmp_path, dictGuide, dictState["dictSubject"], "guide-after-runtime")
    dictRuntime = _fdictCreateTechnicalBarrierFixture(dictController, tmp_path, dictCatalog["dictMembershipPin"],
        dictState["dictSubject"], "runtime-accepted", "runtime-exit")
    _fnSetOwnedCurrentRecords(dictController, dictCatalog, [dictGuideEntry, dictRuntime])
    assert _fdictCommitOwnedControl(dictController, dictAdapters, "advance-phase", sNextPhase="implementation")["sDecision"] == "ALLOW"
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictImplementation = _fdictCreateTechnicalBarrierFixture(dictController, tmp_path, dictCatalog["dictMembershipPin"],
        dictState["dictSubject"], "implementation-complete", "implementation-exit")
    _fnSetOwnedCurrentRecords(dictController, dictCatalog, [dictRuntime, dictImplementation])
    assert _fdictCommitOwnedControl(dictController, dictAdapters, "advance-phase", sNextPhase="quality-review")["sDecision"] == "ALLOW"
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictQuality = _fdictCreateMemberBarrierFixture(dictController, tmp_path, dictCatalog["dictMembershipPin"],
        dictMembership, dictState["dictSubject"], "quality-exit", "quality-accepted", False)
    _fnSetOwnedCurrentRecords(dictController, dictCatalog, [dictRuntime, dictQuality])
    dictPermitPin, dictRequests = _ftPrepareOwnedActivationSuffix(dictController, dictCatalog, dictAdapters, dictMembership, dictQuality)
    _fdictWriteProvenanceFixture(Path(dictController["sEvidencePath"]), dictCatalog)
    assert _fdictCommitOwnedControl(dictController, dictAdapters, "advance-phase", sNextPhase="settlement")["sDecision"] == "ALLOW"
    dictCatalog["dictActivationPermitPin"] = dictPermitPin
    _fdictWriteProvenanceFixture(Path(dictController["sEvidencePath"]), dictCatalog)
    pathCounter = Path(dictController["sEffectRoot"]) / "counter.txt"
    for iExpected, sKind in enumerate(("task", "instruction"), 1):
        dictRequest = dictRequests[sKind]
        if sKind == "task":
            assert _fdictOwnedRequestAction(dictController, dictAdapters, dictRequest, "acquire-lease")["sDecision"] == "ALLOW"
        assert _fdictOwnedRequestAction(dictController, dictAdapters, dictRequest, "persist-intent")["sDecision"] == "ALLOW"
        assert _fdictOwnedRequestAction(dictController, dictAdapters, dictRequest, "publish")["sDecision"] == "ALLOW"
        assert pathCounter.read_text() == str(iExpected)
        assert _fdictOwnedRequestAction(dictController, dictAdapters, dictRequest, "record-receipt")["sDecision"] == "ALLOW"
        assert _fdictOwnedRequestAction(dictController, dictAdapters, dictRequest, "reconcile")["sReason"] == "ACK_MISSING"
        assert _fdictOwnedRequestAction(dictController, dictAdapters, dictRequest, "publish")["sReason"] == "NO_BLIND_REPLAY"
        dictCatalog["dictActivationPermitPin"] = None
        _fdictWriteProvenanceFixture(Path(dictController["sEvidencePath"]), dictCatalog)
        _fnWriteOwnedAcknowledgement(dictController, dictRequest)
        assert _fdictOwnedRequestAction(dictController, dictAdapters, dictRequest, "acknowledge")["sDecision"] == "ALLOW"
        assert _fdictOwnedRequestAction(dictController, dictAdapters, dictRequest, "reconcile")["sDecision"] == "ALLOW"
        campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
        assert pathCounter.read_text() == str(iExpected)
        dictCatalog["dictActivationPermitPin"] = dictPermitPin
        _fdictWriteProvenanceFixture(Path(dictController["sEvidencePath"]), dictCatalog)
    dictCatalog["dictActivationPermitPin"] = None
    _fdictWriteProvenanceFixture(Path(dictController["sEvidencePath"]), dictCatalog)
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    assert all(dictState["dictEffects"][dictRequests[sKind]["sEffectId"]]["sStage"] == "RECONCILED" for sKind in dictRequests)
    assert _fdictOwnedRequestAction(dictController, dictAdapters, dictRequests["task"], "reconcile")["sReason"] == "ALREADY_RECONCILED"
    dictSettlement = _fdictCreateTechnicalBarrierFixture(dictController, tmp_path, dictCatalog["dictMembershipPin"],
        dictState["dictSubject"], "settlement-complete", "settlement-exit")
    _fnSetOwnedCurrentRecords(dictController, dictCatalog, [dictQuality, dictSettlement])
    assert _fdictCommitOwnedControl(dictController, dictAdapters, "advance-phase", sNextPhase="strategy-review")["sDecision"] == "ALLOW"
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictStrategy = _fdictCreateMemberBarrierFixture(dictController, tmp_path, dictCatalog["dictMembershipPin"],
        dictMembership, dictState["dictSubject"], "only-current-epoch-strategy-exit", "strategy-accepted", False)
    _fnSetOwnedCurrentRecords(dictController, dictCatalog, [dictSettlement, dictStrategy])
    assert _fdictCommitOwnedControl(dictController, dictAdapters, "advance-phase", sNextPhase="source-preparation")["sDecision"] == "ALLOW"
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    assert dictState["dictSubject"]["iEpoch"] == dictInitial["dictSubject"]["iEpoch"] + 1
    assert dictState["dictSubject"]["iRound"] == 0
    assert all(dictState["dictSubject"][sKey] is None for sKey in ("sInstallationId", "sContextSha256", "sRuntimeScopeSha256"))
    assert [dictEdge["dictFromSubject"]["sPhase"] for dictEdge in dictState["listSubjectTransitions"] if dictEdge["sTransitionKind"] == "phase-advance"] == [
        "source-preparation", "guide-review", "admission-controls", "runtime-review", "implementation", "quality-review", "settlement", "strategy-review"]
    assert pathCounter.read_bytes() == b"2"


def testOwnedHeldDescriptorAppendDoesNotReacquirePublicationLock(tmp_path):
    dictController, dictTemplate = _ftBuildOwnedBridgeFixture(tmp_path)
    dictAdapters = _fdictBuildOwnedAdapters()
    dictAdapters["fnPublishTask"] = _fnPublishOwnedEffectWithHeldAppend
    assert _fdictCommitOwnedAction(dictController, dictTemplate, "persist-intent")["sDecision"] == "ALLOW"
    dictProposal = _fdictBuildCurrentProposal(dictController, dictTemplate, "publish")
    assert campaignCoordinatorBridge.fdictCheckAndCommit(dictController, dictProposal, dictAdapters)["sDecision"] == "ALLOW"
    listEvents = [json.loads(baLine) for baLine in Path(dictController["sJournalPath"]).read_bytes().splitlines()]
    assert len([dictEvent for dictEvent in listEvents if dictEvent["sEventKind"] == "owned-publication-held-descriptor"]) == 1
    assert (Path(dictController["sEffectRoot"]) / "counter.txt").read_bytes() == b"1"
    assert _fdictCommitOwnedAction(dictController, dictTemplate, "publish")["sReason"] == "NO_BLIND_REPLAY"
    campaignCoordinatorBridge.fdictReadControllerState(dictController)
    with Path(dictController["sJournalPath"]).open("r+b") as fileUnregistered:
        with pytest.raises(ValueError):
            campaignJournalWriter.fiAppendJournalLocked(fileUnregistered, "unregistered-must-not-append", {})



def testOwnedInstallationReplacementKeepsHistoryButRequiresActualContextRebinding(tmp_path):
    """Replace the real owned file; retained history is readable and stale effects stay blocked."""
    dictController, dictCatalog, dictAdapters, dictMembership = _ftBuildOwnedProvenanceFixture(tmp_path)
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictStrategy = _fdictCreateMemberBarrierFixture(dictController, tmp_path,
        dictCatalog["dictMembershipPin"], dictMembership, dictState["dictSubject"],
        "renewal-strategy-entry", "strategy-accepted")
    dictGuide = _fdictCreateMemberBarrierFixture(dictController, tmp_path,
        dictCatalog["dictMembershipPin"], dictMembership, dictState["dictSubject"],
        "renewal-guide-exit", "guide-accepted", False)
    _fnSetOwnedCurrentRecords(dictController, dictCatalog, [dictStrategy, dictGuide])
    assert _fdictCommitOwnedControl(dictController, dictAdapters, "advance-phase",
        sNextPhase="admission-controls")["sDecision"] == "ALLOW"
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictOriginalBinding = _fdictPrepareOwnedBinding(dictController, dictCatalog, dictState,
        "native-context", "before-replacement")
    assert _fdictCommitOwnedControl(dictController, dictAdapters, "bind-execution-context",
        dictBinding=dictOriginalBinding)["sDecision"] == "ALLOW"
    _fnInstallOwnedBindingCatalog(dictController, dictCatalog, dictOriginalBinding)
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictOriginalEntry = _fdictAdoptOwnedDocumentEntry(tmp_path, dictGuide,
        dictState["dictSubject"], "guide-before-replacement")
    _fnSetOwnedCurrentRecords(dictController, dictCatalog, [dictOriginalEntry])
    dictBefore = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    pathInstallation = Path(dictController["sInstallationPath"])
    iOriginalInode = pathInstallation.stat().st_ino
    dictRetainedBytes = {dictPin["sPath"]: Path(dictPin["sPath"]).read_bytes()
        for dictPin in (dictOriginalBinding["dictBindingPin"], dictOriginalBinding["dictInstallationPin"],
                        dictOriginalBinding["dictContextPin"])}
    pathReplacement = tmp_path / "new-protected-installation.json"
    _fdictWriteProvenanceFixture(pathReplacement, {
        "sState": "OWNED_FIXTURE_INSTALLATION_NOT_OPERATIONAL", "sRenewalIdentity": "owned-renewal-two",
        "iLeaseDeadlineEpoch": int(time.time()) + 7200})
    os.replace(pathReplacement, pathInstallation)
    assert pathInstallation.stat().st_ino != iOriginalInode
    assert hashlib.sha256(pathInstallation.read_bytes()).hexdigest() != dictBefore["dictSubject"]["sInstallationId"]
    dictAfterReplacement = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    assert dictAfterReplacement["dictSubject"] == dictBefore["dictSubject"]
    assert dictAfterReplacement["listSubjectTransitions"] == dictBefore["listSubjectTransitions"]
    assert all(Path(sPath).read_bytes() == baContent for sPath, baContent in dictRetainedBytes.items())
    dictPayload = {"sKind": "task", "sIdentity": "owned-renewal-control", "sWorkerId": "worker-gamma",
        "sTaskClass": "admission", "iLeaseGeneration": dictBefore["iLeaseGeneration"] + 1,
        "dictPayload": {"sFixtureAction": "increment-counter"}}
    dictRequestPin = _fdictWriteProvenanceFixture(Path(dictController["sRequestRoot"]) / "renewal-control.json", dictPayload)
    dictRequest = {sKey: jsonValue for sKey, jsonValue in dictPayload.items() if sKey != "dictPayload"}
    dictRequest.update(sEffectId="renewal-control", sRequestSha256=dictRequestPin["sSha256"])
    dictCatalog["saAdmissionRequestPins"] = [dictRequestPin]
    _fdictWriteProvenanceFixture(Path(dictController["sEvidencePath"]), dictCatalog)
    baJournal = Path(dictController["sJournalPath"]).read_bytes()
    pathCounter = Path(dictController["sEffectRoot"]) / "counter.txt"
    with pytest.raises(ValueError, match="current installation changed"):
        _fdictOwnedRequestAction(dictController, dictAdapters, dictRequest, "acquire-lease")
    assert Path(dictController["sJournalPath"]).read_bytes() == baJournal
    assert not pathCounter.exists()
    dictRenewedBinding = _fdictPrepareOwnedBinding(dictController, dictCatalog, dictAfterReplacement,
        "native-context", "after-replacement")
    assert _fdictCommitOwnedControl(dictController, dictAdapters, "bind-execution-context",
        dictBinding=dictRenewedBinding)["sDecision"] == "ALLOW"
    _fnInstallOwnedBindingCatalog(dictController, dictCatalog, dictRenewedBinding)
    dictRenewed = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictRenewedEntry = _fdictAdoptOwnedDocumentEntry(tmp_path, dictGuide,
        dictRenewed["dictSubject"], "guide-after-replacement")
    _fnSetOwnedCurrentRecords(dictController, dictCatalog, [dictRenewedEntry])
    dictReloaded = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    assert dictReloaded["dictSubject"] == dictRenewedBinding["dictToSubject"]
    assert dictReloaded["dictSubject"]["sInstallationId"] == hashlib.sha256(pathInstallation.read_bytes()).hexdigest()
    assert dictReloaded["listSubjectTransitions"][-2]["dictBinding"] == dictOriginalBinding
    assert dictReloaded["listSubjectTransitions"][-1]["dictBinding"] == dictRenewedBinding
    assert all(Path(sPath).read_bytes() == baContent for sPath, baContent in dictRetainedBytes.items())
    assert _fdictOwnedRequestAction(dictController, dictAdapters, dictRequest, "acquire-lease")["sDecision"] == "ALLOW"
    assert _fdictOwnedRequestAction(dictController, dictAdapters, dictRequest, "persist-intent")["sDecision"] == "ALLOW"
    assert _fdictOwnedRequestAction(dictController, dictAdapters, dictRequest, "publish")["sDecision"] == "ALLOW"
    assert pathCounter.read_bytes() == b"1"
    campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    assert pathCounter.read_bytes() == b"1"


def testOwnedGuideSelectionCommitsNewRoundBeforeFreshReviewAndContextBinding(tmp_path):
    """Drive a real signed selection edge; reuse Strategy ENTRY without a second Strategy review."""
    dictController, dictCatalog, dictAdapters, dictMembership = _ftBuildOwnedProvenanceFixture(tmp_path)
    dictInitialBytes = Path(dictController["sStatePath"]).read_bytes()
    dictBefore = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictStrategy = _fdictCreateMemberBarrierFixture(dictController, tmp_path,
        dictCatalog["dictMembershipPin"], dictMembership, dictBefore["dictSubject"],
        "unchanged-strategy-entry", "strategy-accepted")
    dictOriginalGuide = deepcopy(dictCatalog["listBarriers"][0])
    _fnSetOwnedCurrentRecords(dictController, dictCatalog, [dictStrategy, dictOriginalGuide])
    dictBefore = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictOriginalReviewBytes = {dictPin["sPath"]: Path(dictPin["sPath"]).read_bytes()
        for dictRecord in (dictStrategy, dictOriginalGuide)
        for dictSlots in dictRecord["dictOriginalReviews"].values()
        for dictStage in dictSlots.values() for dictPin in dictStage.values()}
    dictDocumentPin = _fdictWriteProvenanceFixture(tmp_path / "selected-guide-document.json", {
        "sState": "OWNED_FIXTURE_SELECTED_GUIDE_DOCUMENT", "sRevision": "separately-reviewed-candidate"})
    dictProvenancePin = _fdictWriteProvenanceFixture(tmp_path / "selected-guide-provenance.json", {
        "sState": "OWNED_FIXTURE_REVIEW_SELECTION_NOT_ACCEPTANCE",
        "dictPriorAgreementPin": dictOriginalGuide["dictAgreementPin"], "bAcceptanceClaimed": False})
    dictTo = deepcopy(dictBefore["dictSubject"])
    dictTo.update(sGuideSha256=dictDocumentPin["sSha256"], iRound=dictTo["iRound"] + 1)
    dictSelection = {"sSelectionId": "owned-guide-selection", "dictFromSubject": dictBefore["dictSubject"],
        "dictToSubject": dictTo, "sDocumentKind": "waypoint-implementation-guide",
        "dictDocumentPin": dictDocumentPin, "dictProvenancePin": dictProvenancePin,
        "dictSigner": {"sRole": "chair", "iUid": os.getuid()},
        "sReason": "Submit actual selected document bytes for a fresh Guide review, not acceptance."}
    dictSelectionPin = _fdictWriteProvenanceFixture(tmp_path / "selected-guide-edge.json", {
        **dictSelection, "sState": "CHAIR_SELECTS_REVIEW_CANDIDATE_NOT_ACCEPTANCE",
        "bAcceptanceClaimed": False, "bRuntimeAuthorityChanged": False})
    dictSelection["dictSelectionPin"] = dictSelectionPin
    assert _fdictCommitOwnedControl(dictController, dictAdapters, "select-review-subject",
        dictSelection=dictSelection)["sDecision"] == "ALLOW"
    _fnSetOwnedCurrentRecords(dictController, dictCatalog, [])
    dictSelected = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    assert dictSelected["dictSubject"] == dictTo
    assert dictSelected["dictLease"] is None and dictSelected["dictActivationPermit"] is None
    assert dictSelected["listBarrierFacts"] == []
    dictStrategyEntry = _fdictAdoptOwnedDocumentEntry(tmp_path, dictStrategy,
        dictSelected["dictSubject"], "same-strategy-selected-guide-entry")
    assert dictStrategyEntry["dictOriginalReviews"] == dictStrategy["dictOriginalReviews"]
    _fnSetOwnedCurrentRecords(dictController, dictCatalog, [dictStrategyEntry])
    baBeforeMissingReview = Path(dictController["sJournalPath"]).read_bytes()
    dictNoAcceptance = _fdictCommitOwnedControl(dictController, dictAdapters, "advance-phase", sNextPhase="admission-controls")
    assert (dictNoAcceptance["sDecision"], dictNoAcceptance["sReason"]) == ("HOLD", "BARRIER_MISSING")
    assert Path(dictController["sJournalPath"]).read_bytes() == baBeforeMissingReview
    dictFreshGuide = _fdictCreateMemberBarrierFixture(dictController, tmp_path,
        dictCatalog["dictMembershipPin"], dictMembership, dictSelected["dictSubject"],
        "fresh-selected-guide", "guide-accepted", False)
    assert dictFreshGuide["dictFact"]["sSubjectAdoptionSha256"] == ""
    assert dictFreshGuide["dictOriginalReviews"] != dictOriginalGuide["dictOriginalReviews"]
    _fnSetOwnedCurrentRecords(dictController, dictCatalog, [dictStrategyEntry, dictFreshGuide])
    assert _fdictCommitOwnedControl(dictController, dictAdapters, "advance-phase", sNextPhase="admission-controls")["sDecision"] == "ALLOW"
    dictAdmitted = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictBinding = _fdictPrepareOwnedBinding(dictController, dictCatalog, dictAdmitted,
        "native-context", "selected-guide-context")
    assert _fdictCommitOwnedControl(dictController, dictAdapters, "bind-execution-context", dictBinding=dictBinding)["sDecision"] == "ALLOW"
    _fnInstallOwnedBindingCatalog(dictController, dictCatalog, dictBinding)
    dictBound = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictGuideEntry = _fdictAdoptOwnedDocumentEntry(tmp_path, dictFreshGuide,
        dictBound["dictSubject"], "selected-guide-bound-context-entry")
    _fnSetOwnedCurrentRecords(dictController, dictCatalog, [dictGuideEntry])
    dictReloaded = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    assert [dictEdge["sTransitionKind"] for dictEdge in dictReloaded["listSubjectTransitions"]] == [
        "review-selection", "phase-advance", "execution-binding"]
    assert dictReloaded["listSubjectTransitions"][0]["dictSelection"] == dictSelection
    assert dictReloaded["dictSubject"] == dictBinding["dictToSubject"]
    assert Path(dictController["sStatePath"]).read_bytes() == dictInitialBytes
    assert all(Path(sPath).read_bytes() == baContent for sPath, baContent in dictOriginalReviewBytes.items())
    assert not (Path(dictController["sEffectRoot"]) / "counter.txt").exists()
    baJournal = Path(dictController["sJournalPath"]).read_bytes()
    baSelection = Path(dictSelectionPin["sPath"]).read_bytes()
    assert baSelection.endswith(b"\n")
    Path(dictSelectionPin["sPath"]).write_bytes(baSelection[:-1] + b" ")
    with pytest.raises(ValueError, match="authority pin does not match actual bytes"):
        campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    assert Path(dictController["sJournalPath"]).read_bytes() == baJournal
    assert not (Path(dictController["sEffectRoot"]) / "counter.txt").exists()



def testCommittedAdmissionListCannotAuthorizeAnUnselectedActualRequest(tmp_path):
    """Current pinned catalog selection owns admission authority, never replay metadata."""
    dictController, dictCatalog, dictAdapters, dictMembership = _ftBuildOwnedProvenanceFixture(tmp_path)
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictStrategy = _fdictCreateMemberBarrierFixture(dictController, tmp_path,
        dictCatalog["dictMembershipPin"], dictMembership, dictState["dictSubject"],
        "catalog-strategy-entry", "strategy-accepted")
    dictGuide = _fdictCreateMemberBarrierFixture(dictController, tmp_path,
        dictCatalog["dictMembershipPin"], dictMembership, dictState["dictSubject"],
        "catalog-guide-exit", "guide-accepted", False)
    _fnSetOwnedCurrentRecords(dictController, dictCatalog, [dictStrategy, dictGuide])
    assert _fdictCommitOwnedControl(dictController, dictAdapters, "advance-phase",
        sNextPhase="admission-controls")["sDecision"] == "ALLOW"
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictBinding = _fdictPrepareOwnedBinding(dictController, dictCatalog, dictState,
        "native-context", "catalog-context")
    assert _fdictCommitOwnedControl(dictController, dictAdapters, "bind-execution-context",
        dictBinding=dictBinding)["sDecision"] == "ALLOW"
    _fnInstallOwnedBindingCatalog(dictController, dictCatalog, dictBinding)
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictGuideEntry = _fdictAdoptOwnedDocumentEntry(tmp_path, dictGuide,
        dictState["dictSubject"], "catalog-bound-guide-entry")
    _fnSetOwnedCurrentRecords(dictController, dictCatalog, [dictGuideEntry])
    dictRequests = {}
    for sName in ("selected", "unselected"):
        dictPayload = {"sKind": "task", "sIdentity": "native-catalog-" + sName,
            "sWorkerId": "worker-gamma", "sTaskClass": "admission", "iLeaseGeneration": dictState["iLeaseGeneration"] + 1,
            "dictPayload": {"sFixtureAction": "increment-counter"}}
        dictPin = _fdictWriteProvenanceFixture(Path(dictController["sRequestRoot"]) / ("catalog-" + sName + ".json"), dictPayload)
        dictRequest = {sKey: jsonValue for sKey, jsonValue in dictPayload.items() if sKey != "dictPayload"}
        dictRequest.update(sEffectId="catalog-" + sName, sRequestSha256=dictPin["sSha256"])
        dictRequests[sName] = {"dictPin": dictPin, "dictRequest": dictRequest}
    dictCatalog["saAdmissionRequestPins"] = [dictRequests["selected"]["dictPin"]]
    _fdictWriteProvenanceFixture(Path(dictController["sEvidencePath"]), dictCatalog)
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    dictProposal = {"sAction": "acquire-lease", "dictSubject": deepcopy(dictState["dictSubject"]),
        "iExpectedRevision": dictState["iRevision"], "sExpectedSnapshotSha256": dictState["sSnapshotSha256"],
        "dictRequest": dictRequests["selected"]["dictRequest"], "iExpiresAt": int(time.time()) + 120}
    dictDecision = fdictCheckDecision(dictState, dictProposal)
    assert dictDecision["sDecision"] == "ALLOW"
    dictPoisoned = deepcopy(dictDecision["dictNextState"])
    dictPoisoned["saAdmissionRequestSha256"] = [dictRequests["unselected"]["dictPin"]["sSha256"]]
    with campaignJournalWriter.contextLockJournal(dictController["sJournalPath"]) as (fileJournal, dictSnapshot):
        campaignJournalWriter.fdictAppendLockedEvent(fileJournal, dictSnapshot, {
            "sActorId": "chair", "sEventKind": "coordinator-transition", "dictData": {
                "dictProposal": dictProposal, "dictNextState": dictPoisoned,
                "sDecision": "ALLOW", "sReason": "OWNED_METADATA_POISON_NEGATIVE"}})
    dictReloaded = campaignCoordinatorBridge.fdictReadControllerState(dictController, dictAdapters)
    assert dictReloaded["saAdmissionRequestSha256"] == [dictRequests["selected"]["dictPin"]["sSha256"]]
    baJournal = Path(dictController["sJournalPath"]).read_bytes()
    dictRefused = _fdictOwnedRequestAction(dictController, dictAdapters,
        dictRequests["unselected"]["dictRequest"], "persist-intent")
    assert (dictRefused["sDecision"], dictRefused["sReason"]) == ("REFUSE", "CONTROL_PAYLOAD_NOT_ACCEPTED")
    assert Path(dictController["sJournalPath"]).read_bytes() == baJournal
    assert not (Path(dictController["sEffectRoot"]) / "counter.txt").exists()


S_HISTORICAL_INSTRUCTION_FIXTURE = r'''
{
  "dictLegacyShapeAboveBoundaryEvent": {
    "dictData": {},
    "dictInstruction": {
      "sAuthority": "fixture-authority",
      "sInstruction": "Acknowledge the generic notice.",
      "sInstructionDigest": "a22f3181ec4f5a7cf77ae980e58c3afb458b39090c285cfbb781cc1920596fab",
      "sInstructionId": "legacy-shape-new-publication",
      "sInstructionType": "notice",
      "saTargetRoles": [
        "reviewer-a"
      ]
    },
    "iSequence": 10,
    "sActorId": "chair",
    "sEventKind": "council-instruction-published",
    "sTimestamp": "2000-01-01T00:00:00+00:00"
  },
  "dictMalformedModernEvent": {
    "dictData": {},
    "dictInstruction": {
      "dictAssignments": {
        "reviewer-a": {
          "sExpectedConversationId": "session-a",
          "sOutputPath": "/fixture/reports/current.json",
          "sPacketDigest": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
          "sPacketPath": "/fixture/packets/current.json"
        }
      },
      "sInstruction": "Assess the assigned generic source packet.",
      "sInstructionDigest": "0000000000000000000000000000000000000000000000000000000000000000",
      "sInstructionId": "modern-bad",
      "sInstructionType": "review",
      "sPhase": "quality-review",
      "sRound": "round-current",
      "sScope": "source assessment",
      "sTaskId": "task-repair",
      "saTargetRoles": [
        "reviewer-a"
      ]
    },
    "iSequence": 10,
    "sActorId": "chair",
    "sEventKind": "council-instruction-published",
    "sTimestamp": "2000-01-01T00:00:00+00:00"
  },
  "dictModernInstructionEvent": {
    "dictData": {},
    "dictInstruction": {
      "dictAssignments": {
        "reviewer-a": {
          "sExpectedConversationId": "session-a",
          "sOutputPath": "/fixture/reports/current.json",
          "sPacketDigest": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
          "sPacketPath": "/fixture/packets/current.json"
        }
      },
      "sInstruction": "Assess the assigned generic source packet.",
      "sInstructionDigest": "57e0e9d0dec736aceb34ec64770627ba537d8bd2ebbe6a60f3ba111fecd3cabf",
      "sInstructionId": "modern-current",
      "sInstructionType": "review",
      "sPhase": "quality-review",
      "sRound": "round-current",
      "sScope": "source assessment",
      "sTaskId": "task-current",
      "saTargetRoles": [
        "reviewer-a"
      ]
    },
    "iSequence": 10,
    "sActorId": "chair",
    "sEventKind": "council-instruction-published",
    "sTimestamp": "2000-01-01T00:00:00+00:00"
  },
  "dictStrictRepairEvent": {
    "dictData": {},
    "dictInstruction": {
      "dictAssignments": {
        "reviewer-a": {
          "sExpectedConversationId": "session-a",
          "sOutputPath": "/fixture/reports/current.json",
          "sPacketDigest": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
          "sPacketPath": "/fixture/packets/current.json"
        }
      },
      "sInstruction": "Assess the assigned generic source packet.",
      "sInstructionDigest": "e2cdbaafe2013bce802c630d0720fda7f698ccd84e6eed801912e38d1ae5a452",
      "sInstructionId": "modern-repair",
      "sInstructionType": "review",
      "sPhase": "quality-review",
      "sRound": "round-current",
      "sScope": "source assessment",
      "sSupersedesInstructionId": "modern-bad",
      "sTaskId": "task-repair",
      "saTargetRoles": [
        "reviewer-a"
      ]
    },
    "iSequence": 11,
    "sActorId": "chair",
    "sEventKind": "council-instruction-published",
    "sTimestamp": "2000-01-01T00:00:00+00:00"
  },
  "listHistoricalEvents": [
    {
      "dictData": {},
      "dictInstruction": {
        "sAuthority": "fixture-authority",
        "sInstruction": "Acknowledge the generic notice.",
        "sInstructionDigest": "909b740c8e6556e132fb5a4bc5a40884e686a6ea6ee390f3e26211976075cc6b",
        "sInstructionId": "legacy-sparse",
        "sInstructionType": "notice",
        "saTargetRoles": [
          "reviewer-a"
        ]
      },
      "iSequence": 2,
      "sActorId": "chair",
      "sEventKind": "council-instruction-published",
      "sTimestamp": "2000-01-01T00:00:00+00:00"
    },
    {
      "dictData": {},
      "dictInstruction": {
        "dictAssignments": {
          "reviewer-b": {
            "sExpectedConversationId": "session-b",
            "sOutputPath": "/fixture/reports/beta.json",
            "sPacketDigest": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            "sPacketPath": "/fixture/packets/beta.json"
          }
        },
        "sInstruction": "Assess the first generic packet.",
        "sInstructionDigest": "a1f001c2c01371001010e07a01085a1af2b0e986c9ba602f5832bccd77e8745b",
        "sInstructionId": "legacy-no-task",
        "sInstructionType": "review",
        "sScope": "fixture scope",
        "saTargetRoles": [
          "reviewer-b"
        ]
      },
      "iSequence": 3,
      "sActorId": "chair",
      "sEventKind": "council-instruction-published",
      "sTimestamp": "2000-01-01T00:00:00+00:00"
    },
    {
      "dictData": {},
      "dictInstruction": {
        "dictAssignments": {
          "reviewer-a": {
            "sExpectedConversationId": "session-a",
            "sOutputPath": "/fixture/reports/gamma.json",
            "sPacketDigest": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc",
            "sPacketPath": "/fixture/packets/gamma.json"
          }
        },
        "sInstruction": "Assess the second generic packet.",
        "sInstructionDigest": "3ff87e4ce288749a9b1f9b36687a8fa239b62adcf86d9e54372b42f0feaf677d",
        "sInstructionId": "legacy-no-phase-round",
        "sInstructionType": "review",
        "sScope": "second fixture scope",
        "sTaskId": "task-legacy-gamma",
        "saTargetRoles": [
          "reviewer-a"
        ]
      },
      "iSequence": 4,
      "sActorId": "chair",
      "sEventKind": "council-instruction-published",
      "sTimestamp": "2000-01-01T00:00:00+00:00"
    },
    {
      "dictData": {},
      "dictInstruction": {
        "sInstruction": "Acknowledge the second generic notice.",
        "sInstructionDigest": "ec1a1e01cf1dcdd49ba51c14ccbfc3a1b750c5babfd53c75669eae5f107a2a8a",
        "sInstructionId": "legacy-no-assignments",
        "sInstructionType": "notice",
        "sPhase": "source-preparation",
        "sRound": "round-legacy-delta",
        "sScope": "notice scope",
        "sTaskId": "task-legacy-delta",
        "saTargetRoles": [
          "reviewer-b"
        ]
      },
      "iSequence": 6,
      "sActorId": "chair",
      "sEventKind": "council-instruction-published",
      "sTimestamp": "2000-01-01T00:00:00+00:00"
    },
    {
      "dictData": {},
      "dictInstruction": {
        "dictAssignments": {
          "reviewer-a": {
            "sBaselineSourceRoot": "/fixture/source",
            "sExpectedConversationId": "session-a",
            "sOutputPath": "/fixture/reports/epsilon.json",
            "sPacketDigest": "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
            "sPacketPath": "/fixture/packets/epsilon.json"
          }
        },
        "sInstruction": "Assess the third generic packet.",
        "sInstructionDigest": "e05f4f8d7b6c8699d3cccd3a431f9a7f32e2d5f0ff727b825eb1595f88eb62a6",
        "sInstructionId": "legacy-extra-assignment",
        "sInstructionType": "review",
        "sPhase": "guide-review",
        "sRound": "round-legacy-epsilon",
        "sScope": "third fixture scope",
        "sTaskId": "task-legacy-epsilon",
        "saTargetRoles": [
          "reviewer-a"
        ]
      },
      "iSequence": 7,
      "sActorId": "chair",
      "sEventKind": "council-instruction-published",
      "sTimestamp": "2000-01-01T00:00:00+00:00"
    },
    {
      "dictData": {},
      "dictInstruction": {
        "dictAssignments": {
          "reviewer-b": {
            "sExpectedConversationId": "session-b",
            "sFailurePath": "/fixture/failures/zeta.json",
            "sFailureSha256": "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
            "sOutputPath": "/fixture/reports/zeta.json",
            "sReceiptPath": "/fixture/receipts/zeta.json"
          }
        },
        "sInstruction": "Assess the fourth generic packet.",
        "sInstructionDigest": "456a8d2c377d38db6246d9519753e256310c30c5b68cb01f90d2f53daf412e56",
        "sInstructionId": "legacy-receipt-assignment",
        "sInstructionType": "review",
        "sPhase": "quality-review",
        "sRound": "round-legacy-zeta",
        "sScope": "fourth fixture scope",
        "sTaskId": "task-legacy-zeta",
        "saTargetRoles": [
          "reviewer-b"
        ]
      },
      "iSequence": 9,
      "sActorId": "chair",
      "sEventKind": "council-instruction-published",
      "sTimestamp": "2000-01-01T00:00:00+00:00"
    }
  ],
  "saExpectedRepairedVisibleIds": [
    "legacy-sparse",
    "legacy-no-task",
    "legacy-no-phase-round",
    "legacy-no-assignments",
    "legacy-extra-assignment",
    "legacy-receipt-assignment",
    "modern-repair"
  ]
}
'''


def _ftBuildHistoricalInstructionPrefix(pathRoot):
    dictFixture = json.loads(S_HISTORICAL_INSTRUCTION_FIXTURE)
    baPrefix = b"".join((json.dumps(dictEvent, sort_keys=True,
        separators=(",", ":")) + "\n").encode("utf-8")
        for dictEvent in dictFixture["listHistoricalEvents"])
    assert hashlib.sha256(baPrefix).hexdigest() == "f5755f4a2364f5027a4e78e58ee39255ea1c5d7da805348e799e688f64c56ba4"
    pathJournal = _fpathCreateOwnedJournal(pathRoot)
    pathJournal.write_bytes(baPrefix)
    return pathJournal, {"iSequence": 9,
        "sSha256": "f5755f4a2364f5027a4e78e58ee39255ea1c5d7da805348e799e688f64c56ba4",
        "baPrefix": baPrefix}


def _fnAnchorOwnedHistoricalPrefix(dictController, dictPrefix):
    pathInitial = Path(dictController["sStatePath"])
    dictInitial = json.loads(pathInitial.read_bytes())
    dictInitial["iRevision"] = dictPrefix["iSequence"]
    dictInitial["sSnapshotSha256"] = dictPrefix["sSha256"]
    _fnWriteOwnedAuthority(dictController, dictInitial)


def testOwnedAuthenticatedHistoricalPrefixKeepsExactOriginalFields(tmp_path):
    """An authenticated old prefix is displayed unchanged, never normalized."""
    pathJournal, dictPrefix = _ftBuildHistoricalInstructionPrefix(tmp_path)
    baOriginal = pathJournal.read_bytes()
    dictFixture = json.loads(S_HISTORICAL_INSTRUCTION_FIXTURE)
    with campaignJournalWriter.contextLockJournal(pathJournal) as tLocked:
        fileJournal, dictSnapshot = tLocked
        with pytest.raises(ValueError):
            campaignJournalWriter.flistProjectVisibleInstructions(dictSnapshot["listEvents"])
        listVisible = campaignJournalWriter.flistProjectVisibleInstructions(
            dictSnapshot["listEvents"], dictPrefix)
        assert listVisible == [dict(dictEvent["dictInstruction"], iSequence=dictEvent["iSequence"])
            for dictEvent in dictFixture["listHistoricalEvents"]]
        assert [dictRow["sInstructionId"] for dictRow in listVisible] == [
            "legacy-sparse", "legacy-no-task", "legacy-no-phase-round",
            "legacy-no-assignments", "legacy-extra-assignment", "legacy-receipt-assignment"]
        assert "sTaskId" not in listVisible[0] and "dictAssignments" not in listVisible[0]
        dictSnapshot = campaignJournalWriter.fdictAppendLockedEvent(fileJournal, dictSnapshot, {
            "sActorId": "chair", "sEventKind": "council-instruction-published", "dictData": {},
            "dictInstruction": dictFixture["dictModernInstructionEvent"]["dictInstruction"]})
        listCurrent = campaignJournalWriter.flistProjectVisibleInstructions(
            dictSnapshot["listEvents"], dictPrefix)
        assert listCurrent[:-1] == listVisible and listCurrent[-1]["iSequence"] == 10
        assert listCurrent[-1]["sInstructionId"] == "modern-current"
    assert pathJournal.read_bytes().startswith(baOriginal)


@pytest.mark.falsification
@pytest.mark.parametrize("sDamage", [
    "digest",
    "missing-cutoff", "boolean-cutoff", "bytearray", "unterminated", "extra-field",
])
def testOwnedHistoricalPrefixRejectsMalformedOrUnboundCarrier(tmp_path, sDamage):
    """Kills: accepting a prefix when its bytes do not match the frozen digest."""
    pathJournal, dictPrefix = _ftBuildHistoricalInstructionPrefix(tmp_path)
    baOriginal = pathJournal.read_bytes()
    if sDamage == "digest":
        dictPrefix["sSha256"] = "0" * 64
    elif sDamage == "missing-cutoff":
        dictPrefix["iSequence"] = 8
    elif sDamage == "boolean-cutoff":
        dictPrefix["iSequence"] = True
    elif sDamage == "bytearray":
        dictPrefix["baPrefix"] = bytearray(dictPrefix["baPrefix"])
    elif sDamage == "unterminated":
        dictPrefix["baPrefix"] = dictPrefix["baPrefix"][:-1]
        dictPrefix["sSha256"] = hashlib.sha256(dictPrefix["baPrefix"]).hexdigest()
    else:
        dictPrefix["iUntrustedCutoff"] = 99
    with campaignJournalWriter.contextLockJournal(pathJournal) as tLocked:
        _, dictSnapshot = tLocked
        with pytest.raises(ValueError):
            campaignJournalWriter.flistProjectVisibleInstructions(dictSnapshot["listEvents"], dictPrefix)
    assert pathJournal.read_bytes() == baOriginal


@pytest.mark.parametrize("sDamage", ["different-prefix-object", "duplicate-id", "nonchair", "bad-digest"])
def testOwnedHistoricalPrefixDoesNotBlessChangedOrInvalidHistory(tmp_path, sDamage):
    pathJournal, dictPrefix = _ftBuildHistoricalInstructionPrefix(tmp_path)
    listEvents = json.loads(S_HISTORICAL_INSTRUCTION_FIXTURE)["listHistoricalEvents"]
    if sDamage == "duplicate-id":
        listEvents[1]["dictInstruction"] = deepcopy(listEvents[0]["dictInstruction"])
    elif sDamage == "nonchair":
        listEvents[0]["sActorId"] = "reviewer-a"
    elif sDamage == "bad-digest":
        listEvents[0]["dictInstruction"]["sInstructionDigest"] = "0" * 64
    else:
        listEvents[0]["dictInstruction"]["sInstruction"] = "Different generic notice."
    baChanged = b"".join((json.dumps(dictEvent, sort_keys=True,
        separators=(",", ":")) + "\n").encode() for dictEvent in listEvents)
    pathJournal.write_bytes(baChanged)
    if sDamage != "different-prefix-object":
        dictPrefix["baPrefix"] = baChanged
        dictPrefix["sSha256"] = hashlib.sha256(baChanged).hexdigest()
    with campaignJournalWriter.contextLockJournal(pathJournal) as tLocked:
        _, dictSnapshot = tLocked
        with pytest.raises(ValueError):
            campaignJournalWriter.flistProjectVisibleInstructions(dictSnapshot["listEvents"], dictPrefix)
    assert pathJournal.read_bytes() == baChanged


@pytest.mark.falsification
def testOwnedHistoricalCutoffNeverAdmitsANewLegacyShapedInstruction(tmp_path):
    """Kills: applying legacy validation to an instruction above the authenticated cutoff."""
    pathJournal, dictPrefix = _ftBuildHistoricalInstructionPrefix(tmp_path)
    dictEvent = json.loads(S_HISTORICAL_INSTRUCTION_FIXTURE)["dictLegacyShapeAboveBoundaryEvent"]
    baOriginal = pathJournal.read_bytes()
    with pathJournal.open("ab") as fileOutput:
        fileOutput.write((json.dumps(dictEvent, sort_keys=True, separators=(",", ":")) + "\n").encode())
    baWithInvalidNew = pathJournal.read_bytes()
    with campaignJournalWriter.contextLockJournal(pathJournal) as tLocked:
        fileJournal, dictSnapshot = tLocked
        with pytest.raises(ValueError):
            campaignJournalWriter.flistProjectVisibleInstructions(dictSnapshot["listEvents"], dictPrefix)
        dictNew = deepcopy(dictEvent["dictInstruction"])
        dictNew["sInstructionId"] = "legacy-shaped-new-attempt"
        with pytest.raises(ValueError):
            campaignJournalWriter.fdictAppendLockedEvent(fileJournal, dictSnapshot, {
                "sActorId": "chair", "sEventKind": "council-instruction-published",
                "dictData": {}, "dictInstruction": dictNew})
    assert pathJournal.read_bytes() == baWithInvalidNew
    assert baWithInvalidNew.startswith(baOriginal)


def testOwnedHistoricalPrefixStillNeedsStrictValidSameTaskRepair(tmp_path):
    """The malformed-modern/valid-repair pair retains the existing repair contract."""
    pathJournal, dictPrefix = _ftBuildHistoricalInstructionPrefix(tmp_path)
    dictFixture = json.loads(S_HISTORICAL_INSTRUCTION_FIXTURE)
    with pathJournal.open("ab") as fileOutput:
        fileOutput.write((json.dumps(dictFixture["dictMalformedModernEvent"], sort_keys=True,
            separators=(",", ":")) + "\n").encode())
    baMalformed = pathJournal.read_bytes()
    with campaignJournalWriter.contextLockJournal(pathJournal) as tLocked:
        fileJournal, dictSnapshot = tLocked
        with pytest.raises(ValueError):
            campaignJournalWriter.flistProjectVisibleInstructions(dictSnapshot["listEvents"], dictPrefix)
        dictRepair = dictFixture["dictStrictRepairEvent"]["dictInstruction"]
        dictWrongTask = deepcopy(dictRepair)
        dictWrongTask["sTaskId"] = "different-repair-task"
        dictWrongTask.pop("sInstructionDigest")
        with pytest.raises(ValueError):
            campaignJournalWriter.fdictAppendLockedEvent(fileJournal, dictSnapshot, {
                "sActorId": "chair", "sEventKind": "council-instruction-published",
                "dictData": {}, "dictInstruction": dictWrongTask})
        assert pathJournal.read_bytes() == baMalformed
        dictSnapshot = campaignJournalWriter.fdictAppendLockedEvent(fileJournal, dictSnapshot, {
            "sActorId": "chair", "sEventKind": "council-instruction-published",
            "dictData": {}, "dictInstruction": dictRepair})
        listVisible = campaignJournalWriter.flistProjectVisibleInstructions(
            dictSnapshot["listEvents"], dictPrefix)
    assert [dictRow["sInstructionId"] for dictRow in listVisible] == [
        "legacy-sparse", "legacy-no-task", "legacy-no-phase-round", "legacy-no-assignments",
        "legacy-extra-assignment", "legacy-receipt-assignment", "modern-repair"]
    assert listVisible[-1]["iSequence"] == 11 and pathJournal.read_bytes().startswith(baMalformed)


def testOwnedBridgeAuthenticatedHistoricalPrefixReachesOneActualEffect(tmp_path):
    pathHistory = tmp_path / "history-input"
    pathHistory.mkdir()
    _, dictPrefix = _ftBuildHistoricalInstructionPrefix(pathHistory)
    dictController, dictTemplate = _ftBuildOwnedBridgeFixture(tmp_path)
    pathJournal = Path(dictController["sJournalPath"])
    pathJournal.write_bytes(dictPrefix["baPrefix"])
    _fnAnchorOwnedHistoricalPrefix(dictController, dictPrefix)
    dictState = campaignCoordinatorBridge.fdictReadControllerState(dictController, _fdictBuildOwnedAdapters())
    assert dictState["sIntegrity"] == "VALID" and dictState["iRevision"] == 9
    assert _fdictCommitOwnedAction(dictController, dictTemplate, "persist-intent")["sDecision"] == "ALLOW"
    assert _fdictCommitOwnedAction(dictController, dictTemplate, "publish")["sDecision"] == "ALLOW"
    assert (tmp_path / "effects" / "counter.txt").read_text(encoding="ascii") == "1"
    assert pathJournal.read_bytes().startswith(dictPrefix["baPrefix"])
    dictReplay = _fdictCommitOwnedAction(dictController, dictTemplate, "publish")
    assert (dictReplay["sDecision"], dictReplay["sReason"]) == ("HOLD", "NO_BLIND_REPLAY")
    assert (tmp_path / "effects" / "counter.txt").read_text(encoding="ascii") == "1"


@pytest.mark.falsification
@pytest.mark.parametrize("sDamage", [
    "instruction", "noninstruction", "cutoff-missing",
])
def testOwnedBridgeInitialPrefixPinRefusesChangedHistoryBeforeEffect(tmp_path, sDamage):
    """Kills: deriving trusted history authority from the changed current journal itself."""
    pathHistory = tmp_path / "history-input"
    pathHistory.mkdir()
    _, dictPrefix = _ftBuildHistoricalInstructionPrefix(pathHistory)
    dictController, dictTemplate = _ftBuildOwnedBridgeFixture(tmp_path)
    pathJournal = Path(dictController["sJournalPath"])
    pathJournal.write_bytes(dictPrefix["baPrefix"])
    _fnAnchorOwnedHistoricalPrefix(dictController, dictPrefix)
    listEvents = json.loads(S_HISTORICAL_INSTRUCTION_FIXTURE)["listHistoricalEvents"]
    if sDamage == "instruction":
        dictInstruction = listEvents[0]["dictInstruction"]
        dictInstruction["sInstruction"] = "A different authenticated-looking notice."
        dictInstruction["sInstructionDigest"] = hashlib.sha256(json.dumps({
            sKey: jsonValue for sKey, jsonValue in dictInstruction.items()
            if sKey not in ("iSequence", "sInstructionDigest")}, sort_keys=True,
            separators=(",", ":")).encode()).hexdigest()
    elif sDamage == "noninstruction":
        listEvents.insert(3, {"iSequence": 5, "sActorId": "chair", "sEventKind": "owned-audit",
            "sTimestamp": "2000-01-01T00:00:00+00:00", "dictData": {"sNote": "different prefix"}})
    else:
        listEvents[-1]["iSequence"] = 8
    baChanged = b"".join((json.dumps(dictEvent, sort_keys=True,
        separators=(",", ":")) + "\n").encode() for dictEvent in listEvents)
    pathJournal.write_bytes(baChanged)
    listResults = [_fdictCommitOwnedAction(dictController, dictTemplate, sAction)
        for sAction in ("persist-intent", "publish")]
    assert [(dictResult["sDecision"], dictResult["sReason"]) for dictResult in listResults] == [
        ("HOLD", "JOURNAL_MALFORMED"), ("HOLD", "JOURNAL_MALFORMED")]
    assert not (tmp_path / "effects" / "counter.txt").exists()
    assert pathJournal.read_bytes() == baChanged


def _ftBuildOwnedCaptureReaderFixture(pathRoot, dictCapture):
    """Synthetic Native-shaped DATA; no Parent, publisher or process is invoked."""
    dictController, _ = _ftBuildOwnedBridgeFixture(pathRoot)
    dictController["sMode"] = "campaign"
    dictNative = {"iSequence": 17, "sTaskId": "owned-capture-task", "sNonce": "a" * 32,
        "sRoleId": "post-w0-validation-001", "sRoleSha256": "b" * 64, "sRegistrySha256": "c" * 64}
    dictInputPin = _fdictWriteProvenanceFixture(pathRoot / "publication-input.json",
        {"sRoleId": "post-w0-validation-001"})
    dictPayload = {"sKind": "task", "sIdentity": "owned-capture-task", "sWorkerId": "worker-capture",
        "sTaskClass": "application", "iLeaseGeneration": 3,
        "dictPayload": {"dictPublicationInputPin": dictInputPin, "dictNativeRequest": dictNative}}
    dictRequest = {sKey: deepcopy(jsonValue) for sKey, jsonValue in dictPayload.items() if sKey != "dictPayload"}
    dictRequest.update(sEffectId="owned-capture-effect")
    dictRequestPin = _fdictWriteProvenanceFixture(
        Path(dictController["sRequestRoot"]) / "owned-capture-effect.json", dictPayload)
    dictRequest["sRequestSha256"] = dictRequestPin["sSha256"]
    dictEffectPin = _fdictWriteProvenanceFixture(pathRoot / "published-request.json", dictNative)
    dictReceiptPin = _fdictWriteProvenanceFixture(pathRoot / "parent-receipt.json", {
        "sState": "LOCAL_CAPTURE_FINISHED_REQUIRES_CHAIR_ACTUAL_EVIDENCE_REVIEW", "dictRequest": dictNative})
    dictCapturePin = _fdictWriteProvenanceFixture(pathRoot / "capture.json", dictCapture)
    _fdictWriteProvenanceFixture(Path(dictController["sEffectRoot"]) / "owned-capture-effect.observation.json", {
        "dictEffectPin": dictEffectPin, "dictReceiptPin": dictReceiptPin, "dictCapturePin": dictCapturePin,
        "dictFailurePin": None, "dictAcknowledgementPin": None, "dictNextRequestPin": None})
    return dictController, dictRequest, dictReceiptPin


def _fdictBuildCleanCaptureReaderData():
    return {"iExitCode": 0, "bPassed": True, "bLeaderReaped": True, "bPreReapSettled": True,
        "bGroupSettled": True, "bStreamsDrained": True, "bTimedOut": False, "bOutputExceeded": False,
        "iDiscardedObservedBytes": 0, "sFailure": "", "saEvidenceWriteFailures": []}


@pytest.mark.parametrize("bExplicitEmptyCleanup", [False, True])
def testOwnedCampaignCaptureReaderAcceptsActualCleanFieldShape(tmp_path, bExplicitEmptyCleanup):
    dictCapture = _fdictBuildCleanCaptureReaderData()
    if bExplicitEmptyCleanup:
        dictCapture["saCleanupFailures"] = []
    dictController, dictRequest, dictReceiptPin = _ftBuildOwnedCaptureReaderFixture(tmp_path, dictCapture)
    dictEvidence = campaignCoordinatorBridge._fdictVerifyCampaignEvidence(dictController, dictRequest)
    assert dictEvidence == {"sRequestSha256": dictRequest["sRequestSha256"], "sOutcome": "present",
        "sReceiptSha256": dictReceiptPin["sSha256"], "sReceiptRequestSha256": dictRequest["sRequestSha256"],
        "sAcknowledgementSha256": "", "sAcknowledgementRequestSha256": ""}


@pytest.mark.parametrize("sKey,jsonValue,bMissing", [
    pytest.param("sFailure", "capture failed after apparent exit", False,
        id="capture-failure"),
    pytest.param("sFailure", None, True, id="missing-failure"),
    pytest.param("saEvidenceWriteFailures", ["raw stream copy failed"], False,
        id="evidence-failure"),
    pytest.param("saEvidenceWriteFailures", None, False, id="null-evidence"),
    pytest.param("saEvidenceWriteFailures", None, True, id="missing-evidence"),
    pytest.param("saCleanupFailures", ["process group not settled"], False, id="cleanup-failure"),
    pytest.param("saCleanupFailures", None, False, id="null-cleanup"),
])
def testOwnedCampaignCaptureReaderRefusesPoisonedFailureEvidence(tmp_path, sKey, jsonValue, bMissing):
    _fnRequireOwnedPoisonedCaptureRefusal(tmp_path, sKey, jsonValue, bMissing)


@pytest.mark.falsification
def testOwnedHistoricalPrefixRejectsInvalidIdentifiersDespiteValidDigests(tmp_path):
    """Kills: omitting the identifier-shape check for authenticated legacy instructions."""
    for sCaseName, sIdentifier in (("empty", ""), ("invalid", "Legacy/invalid")):
        pathCase = tmp_path / sCaseName
        pathCase.mkdir()
        pathJournal, dictPrefix = _ftBuildHistoricalInstructionPrefix(pathCase)
        listEvents = json.loads(S_HISTORICAL_INSTRUCTION_FIXTURE)["listHistoricalEvents"]
        dictInstruction = listEvents[0]["dictInstruction"]
        dictInstruction["sInstructionId"] = sIdentifier
        dictInstruction["sInstructionDigest"] = hashlib.sha256(json.dumps({
            sKey: jsonValue for sKey, jsonValue in dictInstruction.items()
            if sKey not in ("iSequence", "sInstructionDigest")}, sort_keys=True,
            separators=(",", ":")).encode()).hexdigest()
        baChanged = b"".join((json.dumps(dictEvent, sort_keys=True,
            separators=(",", ":")) + "\n").encode() for dictEvent in listEvents)
        pathJournal.write_bytes(baChanged)
        dictPrefix.update(baPrefix=baChanged, sSha256=hashlib.sha256(baChanged).hexdigest())
        with campaignJournalWriter.contextLockJournal(pathJournal) as tLocked:
            _, dictSnapshot = tLocked
            with pytest.raises(ValueError, match="historical visible instruction ID, digest or actor is invalid"):
                campaignJournalWriter.flistProjectVisibleInstructions(dictSnapshot["listEvents"], dictPrefix)
        assert pathJournal.read_bytes() == baChanged


def _fnRequireOwnedPoisonedCaptureRefusal(pathRoot, sKey, jsonValue, bMissing=False):
    dictCapture = _fdictBuildCleanCaptureReaderData()
    if bMissing:
        dictCapture.pop(sKey, None)
    else:
        dictCapture[sKey] = jsonValue
    dictController, dictRequest, _ = _ftBuildOwnedCaptureReaderFixture(pathRoot, dictCapture)
    with pytest.raises(ValueError, match="actual task capture is not known settled with intact streams"):
        campaignCoordinatorBridge._fdictVerifyCampaignEvidence(dictController, dictRequest)
    assert not (pathRoot / "effects" / "counter.txt").exists()


@pytest.mark.falsification
def testOwnedCampaignCaptureReaderRefusesReportedCaptureFailure(tmp_path):
    """Kills: accepting a capture that reports a failure after an apparent zero exit."""
    _fnRequireOwnedPoisonedCaptureRefusal(tmp_path, "sFailure", "capture failed after apparent exit")


@pytest.mark.falsification
def testOwnedCampaignCaptureReaderRefusesReportedEvidenceWriteFailure(tmp_path):
    """Kills: accepting a capture whose evidence-write failure list is nonempty."""
    _fnRequireOwnedPoisonedCaptureRefusal(tmp_path, "saEvidenceWriteFailures", ["raw stream copy failed"])
