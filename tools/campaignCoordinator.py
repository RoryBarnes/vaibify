"""Pure decisions for a serialized development-campaign effect boundary.

Only a trusted bridge may construct state: barrier and evidence records are
verified observations, never assertions copied from the proposal. This module
does not verify signatures, read a journal, consult a clock, or perform effects.
The writer must reread state and check the decision under its effect lock.
"""

from copy import deepcopy

__all__ = ["fdictCheckDecision"]

SA_PHASES = (
    "source-preparation", "guide-review", "admission-controls", "runtime-review",
    "implementation", "quality-review", "settlement", "strategy-review",
)
DICT_PHASE_BARRIERS = dict(zip(SA_PHASES, (
    "strategy-accepted", "strategy-accepted", "guide-accepted",
    "guide-accepted", "runtime-accepted", "runtime-accepted",
    "quality-accepted", "settlement-complete",
)))
DICT_EXIT_BARRIERS = dict(zip(SA_PHASES, (
    "source-preparation-complete", "guide-accepted", "controls-complete",
    "runtime-accepted", "implementation-complete", "quality-accepted",
    "settlement-complete", "strategy-accepted",
)))
SET_COUNCIL_BARRIERS = frozenset({
    "strategy-accepted", "guide-accepted", "quality-accepted",
})
SET_TECHNICAL_BARRIERS = frozenset({
    "source-preparation-complete", "controls-complete", "runtime-accepted",
    "implementation-complete", "settlement-complete",
})
SET_STAGES = frozenset({
    "INTENT", "PUBLISHED", "OBSERVED", "RECEIPT", "ACKNOWLEDGED",
    "RECONCILED", "INDETERMINATE", "SUPERSEDED",
})
SET_TERMINAL_STAGES = frozenset({"RECONCILED", "SUPERSEDED"})
SET_ACTIONS = frozenset({
    "acquire-lease", "persist-intent", "publish", "observe", "record-receipt",
    "acknowledge", "reconcile", "advance-phase", "select-review-subject",
    "bind-execution-context",
})
SET_SUBJECT_KEYS = frozenset({
    "iEpoch", "sPlanSha256", "sGuideSha256", "sSourceSha256",
    "sMembershipSha256", "sPhase", "iRound", "sInstallationId",
    "sContextSha256", "sRuntimeScopeSha256",
})
SET_REQUEST_KEYS = frozenset({
    "sEffectId", "sRequestSha256", "sKind", "sIdentity", "sWorkerId",
    "iLeaseGeneration", "sTaskClass",
})
SET_STATE_KEYS = frozenset({
    "iSchemaVersion", "dictSubject", "iRevision", "sSnapshotSha256", "iNow",
    "sIntegrity", "saMembers", "dictLease", "iLeaseGeneration", "dictEffects",
    "listBarrierFacts", "dictBarrierSubjects", "listSubjectTransitions", "dictEvidence", "saAdmissionRequestSha256",
    "iChairUid", "dictActivationPermit",
})


def _fbHasKeys(dictValue, setKeys):
    return type(dictValue) is dict and set(dictValue) == setKeys


def _fbIsIdentifier(sValue):
    return (type(sValue) is str and 0 < len(sValue) <= 256
            and sValue.isascii() and sValue[0].isalnum()
            and all(sCharacter.isalnum() or sCharacter in "._-"
                    for sCharacter in sValue))


def _fbIsDigest(sValue, bAllowMissing=False):
    return (type(sValue) is str and (
        (bAllowMissing and sValue == "") or (
            len(sValue) == 64 and all(
                sCharacter in "0123456789abcdef" for sCharacter in sValue))))


def _fbIsInteger(iValue):
    return type(iValue) is int and iValue >= 0


def _fbIsSubject(dictSubject):
    return (_fbHasKeys(dictSubject, SET_SUBJECT_KEYS)
            and all(_fbIsInteger(dictSubject[sKey])
                    for sKey in ("iEpoch", "iRound"))
            and dictSubject["sPhase"] in SA_PHASES
            and (dictSubject["sInstallationId"] is None
                 or _fbIsIdentifier(dictSubject["sInstallationId"]))
            and all(_fbIsDigest(dictSubject[sKey]) for sKey in SET_SUBJECT_KEYS
                    if sKey.endswith("Sha256")
                    and sKey not in ("sContextSha256", "sRuntimeScopeSha256"))
            and all(dictSubject[sKey] is None or _fbIsDigest(dictSubject[sKey])
                    for sKey in ("sContextSha256", "sRuntimeScopeSha256")))


def _fbIsRequest(dictRequest):
    if type(dictRequest) is not dict:
        return False
    bActivation = dictRequest.get("sTaskClass") == "activation"
    setKeys = SET_REQUEST_KEYS | ({"sActivationPermitId"} if bActivation else set())
    return (_fbHasKeys(dictRequest, setKeys)
            and dictRequest["sKind"] in ("instruction", "task")
            and _fbIsInteger(dictRequest["iLeaseGeneration"])
            and ((dictRequest["sKind"] == "instruction"
                  and dictRequest["sTaskClass"] in ("", "activation")
                  and dictRequest["iLeaseGeneration"] == 0)
                 or (dictRequest["sKind"] == "task"
                     and dictRequest["sTaskClass"] in ("admission", "application", "activation")
                     and dictRequest["iLeaseGeneration"] > 0))
            and (not bActivation or _fbIsIdentifier(dictRequest["sActivationPermitId"]))
            and _fbIsDigest(dictRequest["sRequestSha256"])
            and all(_fbIsIdentifier(dictRequest[sKey])
                    for sKey in ("sEffectId", "sIdentity", "sWorkerId")))


def _fbIsMembers(saMembers):
    return (type(saMembers) is list and bool(saMembers)
            and all(_fbIsIdentifier(sMember) for sMember in saMembers)
            and len(set(saMembers)) == len(saMembers))


def _fbIsBarrier(dictBarrier):
    if type(dictBarrier) is not dict:
        return False
    if dictBarrier.get("sAuthorityKind") == "historical-document-entry":
        return (_fbHasKeys(dictBarrier, {
                    "sAuthorityKind", "sBarrier", "dictSubject", "dictOriginalFact",
                    "dictSigner", "sAdoptionSha256", "sOriginalMembershipSha256",
                    "sCurrentMembershipDecisionSha256"})
                and dictBarrier["sBarrier"] in ("strategy-accepted", "guide-accepted")
                and _fbIsSubject(dictBarrier["dictSubject"])
                and type(dictBarrier["dictOriginalFact"]) is dict
                and dictBarrier["dictOriginalFact"].get("sAuthorityKind") == "council-review"
                and _fbIsSatisfiedBarrier(dictBarrier["dictOriginalFact"])
                and dictBarrier["dictOriginalFact"]["sBarrier"] == dictBarrier["sBarrier"]
                and dictBarrier["dictOriginalFact"]["dictSubject"]["sMembershipSha256"]
                    == dictBarrier["sOriginalMembershipSha256"]
                and dictBarrier["dictSubject"]["sMembershipSha256"]
                    == dictBarrier["sCurrentMembershipDecisionSha256"]
                and _fbHasKeys(dictBarrier["dictSigner"], {"sRole", "iUid"})
                and dictBarrier["dictSigner"]["sRole"] == "chair"
                and _fbIsInteger(dictBarrier["dictSigner"]["iUid"])
                and dictBarrier["dictSigner"]["iUid"] > 0
                and all(_fbIsDigest(dictBarrier[sKey]) for sKey in (
                    "sAdoptionSha256", "sOriginalMembershipSha256", "sCurrentMembershipDecisionSha256")))
    if dictBarrier.get("sAuthorityKind") == "chair-technical":
        return (_fbHasKeys(dictBarrier, {
                    "sAuthorityKind", "sBarrier", "dictSubject", "dictSigner",
                    "sResult", "sDecisionSha256", "sEvidenceManifestSha256"})
                and type(dictBarrier["sBarrier"]) is str
                and dictBarrier["sBarrier"] in SET_TECHNICAL_BARRIERS
                and _fbIsSubject(dictBarrier["dictSubject"])
                and _fbHasKeys(dictBarrier["dictSigner"], {"sRole", "iUid"})
                and dictBarrier["dictSigner"]["sRole"] == "chair"
                and _fbIsInteger(dictBarrier["dictSigner"]["iUid"])
                and dictBarrier["dictSigner"]["iUid"] > 0
                and dictBarrier["sResult"] in ("SATISFIED", "UNSATISFIED", "INDETERMINATE")
                and _fbIsDigest(dictBarrier["sDecisionSha256"])
                and _fbIsDigest(dictBarrier["sEvidenceManifestSha256"]))
    if not _fbHasKeys(dictBarrier, {
            "sBarrier", "dictSubject", "saMembers", "dictReports", "sVerdict",
            "sReceiptSha256", "sAgreementSha256", "sAuthorityKind", "sSubjectAdoptionSha256"}):
        return False
    dictReports = dictBarrier["dictReports"]
    return (_fbIsSubject(dictBarrier["dictSubject"])
            and dictBarrier["sAuthorityKind"] == "council-review"
            and type(dictBarrier["sBarrier"]) is str
            and dictBarrier["sBarrier"] in SET_COUNCIL_BARRIERS
            and _fbIsMembers(dictBarrier["saMembers"])
            and dictBarrier["sVerdict"] in ("ACCEPT", "REVISE", "NO_CONSENSUS")
            and _fbIsDigest(dictBarrier["sReceiptSha256"])
            and _fbIsDigest(dictBarrier["sAgreementSha256"])
            and _fbIsDigest(dictBarrier["sSubjectAdoptionSha256"], True)
            and type(dictReports) is dict
            and all(_fbIsIdentifier(sMember)
                    and _fbHasKeys(dictReport, {
                        "sIndependentSha256", "sCrossReviewSha256"})
                    and all(_fbIsDigest(sDigest)
                            for sDigest in dictReport.values())
                    for sMember, dictReport in dictReports.items()))


def _fbIsSatisfiedBarrier(dictFact):
    if not _fbIsBarrier(dictFact):
        return False
    if dictFact["sAuthorityKind"] == "historical-document-entry":
        return _fbIsSatisfiedBarrier(dictFact["dictOriginalFact"])
    if dictFact["sAuthorityKind"] == "chair-technical":
        return dictFact["sResult"] == "SATISFIED"
    return (dictFact["sVerdict"] == "ACCEPT"
            and set(dictFact["dictReports"]) == set(dictFact["saMembers"]))


def _fbHasBarrierAuthority(dictState, dictFact):
    if dictFact["dictSubject"]["sMembershipSha256"] != dictState["dictSubject"]["sMembershipSha256"]:
        return False
    if dictFact["sAuthorityKind"] in ("chair-technical", "historical-document-entry"):
        return ("chair" in dictState["saMembers"]
                and dictFact["dictSigner"] == {"sRole": "chair", "iUid": dictState["iChairUid"]})
    return (set(dictFact["saMembers"]) == set(dictState["saMembers"])
            and set(dictFact["dictReports"]) == set(dictState["saMembers"]))


def _fbIsActivationPermit(dictPermit):
    if not _fbHasKeys(dictPermit, {
            "sPermitId", "dictSubject", "dictQualityExitFact", "sPromotionSha256",
            "sScopeSha256", "dictPermitPin", "sInstructionRequestSha256", "sTaskRequestSha256"}):
        return False
    dictSubject = dictPermit["dictSubject"]
    dictFact = dictPermit["dictQualityExitFact"]
    return (_fbIsIdentifier(dictPermit["sPermitId"])
            and _fbIsSubject(dictSubject) and dictSubject["sPhase"] == "settlement"
            and _fbIsSatisfiedBarrier(dictFact)
            and dictFact["sAuthorityKind"] == "council-review"
            and dictFact["sBarrier"] == "quality-accepted"
            and dictFact["sSubjectAdoptionSha256"] == ""
            and dictPermit["sPermitId"] == "activation-" + dictFact["sAgreementSha256"]
            and dictFact["dictSubject"]["sPhase"] == "quality-review"
            and _fdictBuildNextPhaseSubject(dictFact["dictSubject"], "settlement") == dictSubject
            and all(_fbIsDigest(dictPermit[sKey]) for sKey in (
                "sPromotionSha256", "sScopeSha256",
                "sInstructionRequestSha256", "sTaskRequestSha256"))
            and _fbIsPin(dictPermit["dictPermitPin"])
            and dictPermit["sInstructionRequestSha256"] != dictPermit["sTaskRequestSha256"])


def _fdictBuildNextPhaseSubject(dictSubject, sNextPhase):
    dictNext = deepcopy(dictSubject)
    dictNext["sPhase"] = sNextPhase
    if sNextPhase == "source-preparation":
        dictNext["iEpoch"] += 1
        dictNext["iRound"] = 0
        for sKey in ("sInstallationId", "sContextSha256", "sRuntimeScopeSha256"):
            dictNext[sKey] = None
    return dictNext


def _fbIsPhaseTransition(dictTransition):
    if not _fbHasKeys(dictTransition, {
            "sTransitionKind", "dictFromSubject", "dictToSubject", "dictExitBarrierFact"}):
        return False
    dictFrom = dictTransition["dictFromSubject"]
    dictTo = dictTransition["dictToSubject"]
    dictFact = dictTransition["dictExitBarrierFact"]
    if not (_fbIsSubject(dictFrom) and _fbIsSubject(dictTo)
            and _fbIsBarrier(dictFact)):
        return False
    sNext = SA_PHASES[(SA_PHASES.index(dictFrom["sPhase"]) + 1) % len(SA_PHASES)]
    return (dictTransition["sTransitionKind"] == "phase-advance"
            and dictTo == _fdictBuildNextPhaseSubject(dictFrom, sNext)
            and dictFact["sBarrier"] == DICT_EXIT_BARRIERS[dictFrom["sPhase"]]
            and dictFact["dictSubject"] == dictFrom
            and dictFact["sAuthorityKind"] != "historical-document-entry"
            and (dictFact["sAuthorityKind"] != "council-review"
                 or dictFact["sSubjectAdoptionSha256"] == "")
            and _fbIsSatisfiedBarrier(dictFact))


def _fbHasPhaseAuthority(dictState, dictFact):
    dictCurrent = dictState["dictSubject"]
    if dictFact["dictSubject"] == dictCurrent:
        return True
    dictCursor = dictFact["dictSubject"]
    bStarted = False
    for dictTransition in dictState["listSubjectTransitions"]:
        if dictTransition["sTransitionKind"] != "phase-advance":
            if bStarted:
                return False
            continue
        if not bStarted:
            if dictTransition["dictExitBarrierFact"] != dictFact:
                continue
            bStarted = True
        if (dictTransition["dictFromSubject"] != dictCursor
                or not _fbHasBarrierAuthority(dictState, dictTransition["dictExitBarrierFact"])):
            return False
        dictCursor = dictTransition["dictToSubject"]
        if dictCursor == dictCurrent:
            return True
    return False


def _fbIsPin(dictPin):
    return (_fbHasKeys(dictPin, {"sPath", "sSha256", "iBytes"})
            and type(dictPin["sPath"]) is str and bool(dictPin["sPath"])
            and _fbIsDigest(dictPin["sSha256"])
            and _fbIsInteger(dictPin["iBytes"]) and dictPin["iBytes"] <= 33554432)


def _fbIsReviewSelection(dictSelection):
    if not _fbHasKeys(dictSelection, {
            "sSelectionId", "dictFromSubject", "dictToSubject", "sDocumentKind",
            "dictDocumentPin", "dictProvenancePin", "dictSelectionPin", "sReason", "dictSigner"}):
        return False
    dictFrom = dictSelection["dictFromSubject"]
    dictTo = dictSelection["dictToSubject"]
    dictAxes = {"code-evidence": ("quality-review", "sSourceSha256"),
                "campaign-strategy": ("strategy-review", "sPlanSha256"),
                "waypoint-implementation-guide": ("guide-review", "sGuideSha256")}
    if (not _fbIsSubject(dictFrom) or not _fbIsSubject(dictTo)
            or type(dictSelection["sDocumentKind"]) is not str
            or dictSelection["sDocumentKind"] not in dictAxes
            or not all(_fbIsPin(dictSelection[sKey]) for sKey in (
                "dictDocumentPin", "dictProvenancePin", "dictSelectionPin"))):
        return False
    sPhase, sAxis = dictAxes[dictSelection["sDocumentKind"]]
    dictExpected = deepcopy(dictFrom)
    dictExpected[sAxis] = dictSelection["dictDocumentPin"]["sSha256"]
    dictExpected["iRound"] += 1
    return (_fbIsIdentifier(dictSelection["sSelectionId"])
            and dictFrom["sPhase"] == sPhase and dictTo == dictExpected
            and type(dictSelection["sReason"]) is str and 0 < len(dictSelection["sReason"].strip()) <= 4096
            and _fbHasKeys(dictSelection["dictSigner"], {"sRole", "iUid"})
            and dictSelection["dictSigner"]["sRole"] == "chair"
            and _fbIsInteger(dictSelection["dictSigner"]["iUid"])
            and dictSelection["dictSigner"]["iUid"] > 0)


def _fbIsExecutionBinding(dictBinding):
    if not _fbHasKeys(dictBinding, {
            "sBindingKind", "dictFromSubject", "dictToSubject", "dictInstallationPin",
            "dictContextPin", "dictRuntimePin", "dictBindingPin", "dictSigner", "sReason"}):
        return False
    dictFrom = dictBinding["dictFromSubject"]
    dictTo = dictBinding["dictToSubject"]
    if (not _fbIsSubject(dictFrom) or not _fbIsSubject(dictTo)
            or not all(_fbIsPin(dictBinding[sKey]) for sKey in (
                "dictInstallationPin", "dictContextPin", "dictBindingPin"))):
        return False
    dictExpected = deepcopy(dictFrom)
    dictExpected["iRound"] += 1
    if dictBinding["sBindingKind"] == "native-context":
        if dictFrom["sPhase"] != "admission-controls" or dictBinding["dictRuntimePin"] is not None:
            return False
        dictExpected.update(sInstallationId=dictBinding["dictInstallationPin"]["sSha256"],
                            sContextSha256=dictBinding["dictContextPin"]["sSha256"],
                            sRuntimeScopeSha256=None)
    elif dictBinding["sBindingKind"] == "runtime-scope":
        if (dictFrom["sPhase"] != "runtime-review" or not _fbIsPin(dictBinding["dictRuntimePin"])
                or dictFrom["sInstallationId"] != dictBinding["dictInstallationPin"]["sSha256"]
                or dictFrom["sContextSha256"] != dictBinding["dictContextPin"]["sSha256"]):
            return False
        dictExpected["sRuntimeScopeSha256"] = dictBinding["dictRuntimePin"]["sSha256"]
    else:
        return False
    return (dictTo == dictExpected
            and _fbHasKeys(dictBinding["dictSigner"], {"sRole", "iUid"})
            and dictBinding["dictSigner"]["sRole"] == "chair"
            and _fbIsInteger(dictBinding["dictSigner"]["iUid"])
            and dictBinding["dictSigner"]["iUid"] > 0
            and type(dictBinding["sReason"]) is str and 0 < len(dictBinding["sReason"].strip()) <= 4096)


def _fbIsSubjectTransition(dictTransition):
    if type(dictTransition) is not dict:
        return False
    if dictTransition.get("sTransitionKind") == "phase-advance":
        return _fbIsPhaseTransition(dictTransition)
    if dictTransition.get("sTransitionKind") == "execution-binding":
        return (_fbHasKeys(dictTransition, {"sTransitionKind", "dictFromSubject", "dictToSubject", "dictBinding"})
                and _fbIsExecutionBinding(dictTransition["dictBinding"])
                and dictTransition["dictFromSubject"] == dictTransition["dictBinding"]["dictFromSubject"]
                and dictTransition["dictToSubject"] == dictTransition["dictBinding"]["dictToSubject"])
    return (_fbHasKeys(dictTransition, {"sTransitionKind", "dictFromSubject", "dictToSubject", "dictSelection"})
            and dictTransition["sTransitionKind"] == "review-selection"
            and _fbIsReviewSelection(dictTransition["dictSelection"])
            and dictTransition["dictFromSubject"] == dictTransition["dictSelection"]["dictFromSubject"]
            and dictTransition["dictToSubject"] == dictTransition["dictSelection"]["dictToSubject"])


def _fbIsEvidence(dictEvidence):
    return (_fbHasKeys(dictEvidence, {
        "sRequestSha256", "sOutcome", "sReceiptSha256", "sReceiptRequestSha256",
        "sAcknowledgementSha256", "sAcknowledgementRequestSha256"})
        and dictEvidence["sOutcome"] in ("present", "absent", "unknown")
        and _fbIsDigest(dictEvidence["sRequestSha256"])
        and all(_fbIsDigest(dictEvidence[sKey], True) for sKey in (
            "sReceiptSha256", "sReceiptRequestSha256",
            "sAcknowledgementSha256", "sAcknowledgementRequestSha256"))
        and bool(dictEvidence["sReceiptSha256"]) == bool(
            dictEvidence["sReceiptRequestSha256"])
        and bool(dictEvidence["sAcknowledgementSha256"]) == bool(
            dictEvidence["sAcknowledgementRequestSha256"]))


def _fbIsState(dictState):
    if not _fbHasKeys(dictState, SET_STATE_KEYS):
        return False
    dictLease = dictState["dictLease"]
    dictEffects = dictState["dictEffects"]
    return (type(dictState["iSchemaVersion"]) is int
            and dictState["iSchemaVersion"] == 3
            and _fbIsInteger(dictState["iChairUid"]) and dictState["iChairUid"] > 0
            and (dictState["dictActivationPermit"] is None
                 or _fbIsActivationPermit(dictState["dictActivationPermit"]))
            and _fbIsSubject(dictState["dictSubject"])
            and _fbIsDigest(dictState["sSnapshotSha256"])
            and all(_fbIsInteger(dictState[sKey])
                    for sKey in ("iRevision", "iNow", "iLeaseGeneration"))
            and dictState["sIntegrity"] in ("VALID", "MALFORMED", "SUPERSEDED")
            and _fbIsMembers(dictState["saMembers"])
            and type(dictState["saAdmissionRequestSha256"]) is list
            and all(_fbIsDigest(sDigest)
                    for sDigest in dictState["saAdmissionRequestSha256"])
            and (dictLease is None or (
                _fbHasKeys(dictLease, {"sWorkerId", "iGeneration", "iExpiresAt"})
                and _fbIsIdentifier(dictLease["sWorkerId"])
                and _fbIsInteger(dictLease["iGeneration"])
                and dictLease["iGeneration"] == dictState["iLeaseGeneration"]
                and _fbIsInteger(dictLease["iExpiresAt"])))
            and type(dictEffects) is dict
            and all(_fbHasKeys(dictEffect, {"dictRequest", "sStage"})
                    and _fbIsRequest(dictEffect["dictRequest"])
                    and sEffectId == dictEffect["dictRequest"]["sEffectId"]
                    and type(dictEffect["sStage"]) is str
                    and dictEffect["sStage"] in SET_STAGES
                    for sEffectId, dictEffect in dictEffects.items())
            and type(dictState["listSubjectTransitions"]) is list
            and len(dictState["listSubjectTransitions"]) <= 256
            and all(_fbIsSubjectTransition(dictTransition)
                    for dictTransition in dictState["listSubjectTransitions"])
            and all(dictPrevious["dictToSubject"] == dictNext["dictFromSubject"]
                    for dictPrevious, dictNext in zip(
                        dictState["listSubjectTransitions"], dictState["listSubjectTransitions"][1:]))
            and (not dictState["listSubjectTransitions"]
                 or dictState["listSubjectTransitions"][-1]["dictToSubject"] == dictState["dictSubject"])
            and type(dictState["dictEvidence"]) is dict
            and all(sEffectId in dictEffects and _fbIsEvidence(dictEvidence)
                    for sEffectId, dictEvidence in dictState["dictEvidence"].items())
            and type(dictState["listBarrierFacts"]) is list
            and all(_fbIsBarrier(dictBarrier)
                    for dictBarrier in dictState["listBarrierFacts"])
            and type(dictState["dictBarrierSubjects"]) is dict
            and all(type(sBarrier) is str
                    and sBarrier in set(DICT_EXIT_BARRIERS.values())
                    and _fbIsSubject(dictSubject)
                    for sBarrier, dictSubject in dictState["dictBarrierSubjects"].items()))


def _fbIsProposal(dictProposal):
    if type(dictProposal) is not dict:
        return False
    sAction = dictProposal.get("sAction")
    setKeys = {"sAction", "dictSubject", "iExpectedRevision", "sExpectedSnapshotSha256"}
    if sAction == "advance-phase":
        setKeys.add("sNextPhase")
    elif sAction == "select-review-subject":
        setKeys.add("dictSelection")
    elif sAction == "bind-execution-context":
        setKeys.add("dictBinding")
    else:
        setKeys.add("dictRequest")
    if sAction == "acquire-lease":
        setKeys.add("iExpiresAt")
    return (_fbHasKeys(dictProposal, setKeys)
            and type(sAction) is str and sAction in SET_ACTIONS
            and _fbIsSubject(dictProposal["dictSubject"])
            and _fbIsInteger(dictProposal["iExpectedRevision"])
            and _fbIsDigest(dictProposal["sExpectedSnapshotSha256"])
            and (sAction in ("advance-phase", "select-review-subject", "bind-execution-context")
                 or _fbIsRequest(dictProposal["dictRequest"]))
            and (sAction != "acquire-lease" or _fbIsInteger(dictProposal["iExpiresAt"]))
            and (sAction != "advance-phase" or dictProposal["sNextPhase"] in SA_PHASES)
            and (sAction != "select-review-subject" or _fbIsReviewSelection(dictProposal["dictSelection"]))
            and (sAction != "bind-execution-context" or _fbIsExecutionBinding(dictProposal["dictBinding"])))


def _fdictMakeDecision(sDecision, sReason, sEffectId="", sNextAction=""):
    return {"sDecision": sDecision, "sReason": sReason,
            "sEffectId": sEffectId, "sNextAction": sNextAction,
            "dictNextState": None, "listIntents": []}


def _fdictCheckBarrier(dictState, sBarrier, bExit=False):
    listFacts = [dictFact for dictFact in dictState["listBarrierFacts"]
                 if dictFact["sBarrier"] == sBarrier]
    if not listFacts:
        return _fdictMakeDecision("HOLD", "BARRIER_MISSING")
    if len(listFacts) != 1:
        return _fdictMakeDecision("REFUSE", "BARRIER_AMBIGUOUS")
    dictExpectedSubject = dictState["dictBarrierSubjects"].get(sBarrier)
    if dictExpectedSubject is None:
        return _fdictMakeDecision("HOLD", "BARRIER_SUBJECT_MISSING")
    dictFact = listFacts[0]
    if dictFact["dictSubject"] != dictExpectedSubject:
        return _fdictMakeDecision("REFUSE", "BARRIER_SUBJECT_MISMATCH")
    if not _fbHasBarrierAuthority(dictState, dictFact):
        return _fdictMakeDecision("REFUSE", "BARRIER_MEMBERS_MISMATCH")
    if not _fbIsSatisfiedBarrier(dictFact):
        if dictFact["sAuthorityKind"] == "council-review":
            return _fdictMakeDecision("REFUSE", "NO_CONSENSUS")
        if dictFact["sResult"] == "INDETERMINATE":
            return _fdictMakeDecision("HOLD", "TECHNICAL_EVIDENCE_INDETERMINATE")
        return _fdictMakeDecision("REFUSE", "TECHNICAL_GATE_UNSATISFIED")
    if bExit and dictFact["dictSubject"] != dictState["dictSubject"]:
        return _fdictMakeDecision("REFUSE", "EXIT_BARRIER_CURRENT_SUBJECT_MISMATCH")
    if bExit and (dictFact["sAuthorityKind"] == "historical-document-entry"
                  or (dictFact["sAuthorityKind"] == "council-review"
                      and dictFact["sSubjectAdoptionSha256"])):
        return _fdictMakeDecision("REFUSE", "SELECTED_REVIEW_REQUIRES_FRESH_ACCEPTANCE")
    if not bExit and not _fbHasPhaseAuthority(dictState, dictFact):
        return _fdictMakeDecision("REFUSE", "ENTRY_PHASE_AUTHORITY_MISSING")
    return _fdictMakeDecision("ALLOW", "EXACT_BARRIER")


def _fdictCheckLease(dictState, dictProposal):
    dictRequest = dictProposal["dictRequest"]
    dictLease = dictState["dictLease"]
    if dictRequest["sKind"] == "instruction":
        if dictProposal["sAction"] == "acquire-lease":
            return _fdictMakeDecision("REFUSE", "INSTRUCTION_HAS_NO_NATIVE_LEASE")
        if dictRequest["sWorkerId"] not in dictState["saMembers"]:
            return _fdictMakeDecision("REFUSE", "WORKER_NOT_MEMBER")
        return _fdictMakeDecision("ALLOW", "INSTRUCTION_AUTHORITY")
    if dictProposal["sAction"] in (
            "observe", "record-receipt", "acknowledge", "reconcile"):
        return _fdictMakeDecision("ALLOW", "RECONCILIATION_ONLY")
    if dictProposal["sAction"] == "acquire-lease":
        if dictLease is not None and dictLease["iExpiresAt"] > dictState["iNow"]:
            return _fdictMakeDecision("REFUSE", "LEASE_OCCUPIED")
        if any(dictEffect["sStage"] not in SET_TERMINAL_STAGES
               for dictEffect in dictState["dictEffects"].values()):
            return _fdictMakeDecision("HOLD", "UNRESOLVED_EFFECT")
        if dictRequest["iLeaseGeneration"] != dictState["iLeaseGeneration"] + 1:
            return _fdictMakeDecision("REFUSE", "LEASE_GENERATION_MISMATCH")
        if dictProposal["iExpiresAt"] <= dictState["iNow"]:
            return _fdictMakeDecision("REFUSE", "LEASE_EXPIRED")
        return _fdictMakeDecision("ALLOW", "ACQUIRE_LEASE")
    if (dictLease is None
            or dictRequest["iLeaseGeneration"] != dictState["iLeaseGeneration"]
            or dictRequest["sWorkerId"] != dictLease["sWorkerId"]):
        return _fdictMakeDecision("REFUSE", "LEASE_IDENTITY_MISMATCH")
    if (dictProposal["sAction"] in ("persist-intent", "publish", "advance-phase")
            and dictLease["iExpiresAt"] <= dictState["iNow"]):
        return _fdictMakeDecision("REFUSE", "LEASE_EXPIRED")
    return _fdictMakeDecision("ALLOW", "CURRENT_LEASE")


def _fdictCheckTaskAuthority(dictState, dictRequest):
    dictSubject = dictState["dictSubject"]
    sTaskClass = dictRequest["sTaskClass"]
    if sTaskClass == "activation":
        return _fdictCheckActivationAuthority(dictState, dictRequest)
    if dictSubject["sInstallationId"] is None or dictSubject["sContextSha256"] is None:
        return _fdictMakeDecision("REFUSE", "NATIVE_AUTHORITY_MISSING")
    if sTaskClass == "admission":
        if dictSubject["sPhase"] != "admission-controls":
            return _fdictMakeDecision("REFUSE", "TASK_PHASE_MISMATCH")
        if dictRequest["sRequestSha256"] not in dictState["saAdmissionRequestSha256"]:
            return _fdictMakeDecision("REFUSE", "CONTROL_PAYLOAD_NOT_ACCEPTED")
        return _fdictCheckBarrier(dictState, "guide-accepted")
    if dictSubject["sPhase"] != "implementation":
        return _fdictMakeDecision("REFUSE", "TASK_PHASE_MISMATCH")
    if dictSubject["sRuntimeScopeSha256"] is None:
        return _fdictMakeDecision("REFUSE", "RUNTIME_AUTHORITY_MISSING")
    return _fdictCheckBarrier(dictState, "runtime-accepted")


def _fdictCheckActivationAuthority(dictState, dictRequest):
    dictPermit = dictState["dictActivationPermit"]
    if (dictState["dictSubject"]["sPhase"] != "settlement"
            or dictPermit is None or dictPermit["dictSubject"] != dictState["dictSubject"]
            or dictRequest["sActivationPermitId"] != dictPermit["sPermitId"]):
        return _fdictMakeDecision("REFUSE", "ACTIVATION_PERMIT_MISSING_OR_WRONG_SUBJECT")
    if (not _fbHasBarrierAuthority(dictState, dictPermit["dictQualityExitFact"])
            or not any(dictEdge["sTransitionKind"] == "phase-advance"
                       and dictEdge["dictExitBarrierFact"] == dictPermit["dictQualityExitFact"]
                       and dictEdge["dictToSubject"] == dictState["dictSubject"]
                       for dictEdge in dictState["listSubjectTransitions"])):
        return _fdictMakeDecision("REFUSE", "ACTIVATION_CURRENT_QUALITY_EXIT_MISSING")
    if any(dictState["dictSubject"][sKey] is None for sKey in (
            "sInstallationId", "sContextSha256", "sRuntimeScopeSha256")):
        return _fdictMakeDecision("REFUSE", "ACTIVATION_NATIVE_CONTEXT_MISSING")
    sPin = "sTaskRequestSha256" if dictRequest["sKind"] == "task" else "sInstructionRequestSha256"
    if dictRequest["sRequestSha256"] != dictPermit[sPin]:
        return _fdictMakeDecision("REFUSE", "ACTIVATION_REQUEST_NOT_PERMITTED")
    for sEffectId, dictEffect in dictState["dictEffects"].items():
        dictPrevious = dictEffect["dictRequest"]
        if (dictPrevious.get("sActivationPermitId") == dictPermit["sPermitId"]
                and dictPrevious["sKind"] == dictRequest["sKind"]
                and sEffectId != dictRequest["sEffectId"]):
            return _fdictMakeDecision("REFUSE", "ACTIVATION_SLOT_ALREADY_USED")
    return _fdictMakeDecision("ALLOW", "EXACT_BOUNDED_ACTIVATION")


def _fdictCheckEffect(dictState, dictProposal):
    dictRequest = dictProposal["dictRequest"]
    sEffectId = dictRequest["sEffectId"]
    sAction = dictProposal["sAction"]
    dictStored = dictState["dictEffects"].get(sEffectId)
    if dictStored is not None:
        if dictStored["dictRequest"] != dictRequest:
            return _fdictMakeDecision("REFUSE", "EFFECT_ID_REUSED", sEffectId)
        if dictStored["sStage"] == "SUPERSEDED":
            return _fdictMakeDecision("REFUSE", "EFFECT_SUPERSEDED", sEffectId)
    for sOtherId, dictOther in dictState["dictEffects"].items():
        dictOtherRequest = dictOther["dictRequest"]
        if (sOtherId != sEffectId and dictOtherRequest["sKind"] == dictRequest["sKind"]
                and dictOtherRequest["sIdentity"] == dictRequest["sIdentity"]):
            return _fdictMakeDecision("REFUSE", "IDENTITY_REUSED", sEffectId)
    if sAction == "persist-intent":
        if dictStored is not None:
            return _fdictMakeDecision("HOLD", "INTENT_ALREADY_PERSISTED",
                                     sEffectId, "reconcile")
        if any(dictEffect["sStage"] not in SET_TERMINAL_STAGES
               for dictEffect in dictState["dictEffects"].values()):
            return _fdictMakeDecision("HOLD", "UNRESOLVED_EFFECT", sEffectId)
        return _fdictMakeDecision("ALLOW", "PERSIST_INTENT", sEffectId, sAction)
    if dictStored is None:
        return _fdictMakeDecision("REFUSE", "INTENT_MISSING", sEffectId)
    dictEvidence = dictState["dictEvidence"].get(sEffectId)
    if dictEvidence is None:
        return _fdictMakeDecision("HOLD", "EVIDENCE_MISSING", sEffectId, "reconcile")
    sRequestSha256 = dictRequest["sRequestSha256"]
    if (dictEvidence["sRequestSha256"] != sRequestSha256
            or dictEvidence["sReceiptRequestSha256"] not in ("", sRequestSha256)
            or dictEvidence["sAcknowledgementRequestSha256"] not in ("", sRequestSha256)):
        return _fdictMakeDecision("REFUSE", "EVIDENCE_REQUEST_MISMATCH", sEffectId)
    sOutcome = dictEvidence["sOutcome"]
    if sAction == "publish":
        if not (dictStored["sStage"] == "INTENT" and sOutcome == "absent"):
            return _fdictMakeDecision("HOLD", "NO_BLIND_REPLAY", sEffectId, "reconcile")
        return _fdictMakeDecision("ALLOW", "PUBLISH_ONCE", sEffectId, sAction)
    dictRecordedStages = {
        "observe": ("OBSERVED", "RECEIPT", "ACKNOWLEDGED", "RECONCILED"),
        "record-receipt": ("RECEIPT", "ACKNOWLEDGED", "RECONCILED"),
        "acknowledge": ("ACKNOWLEDGED", "RECONCILED"),
    }
    if dictStored["sStage"] in dictRecordedStages.get(sAction, ()):
        return _fdictMakeDecision("HOLD", "ALREADY_RECORDED", sEffectId, "reconcile")
    if sOutcome != "present":
        return _fdictMakeDecision("HOLD", "EFFECT_UNSETTLED", sEffectId, "reconcile")
    if sAction == "observe":
        return _fdictMakeDecision("ALLOW", "RECORD_OBSERVATION", sEffectId, sAction)
    if not dictEvidence["sReceiptSha256"]:
        return _fdictMakeDecision("HOLD", "RECEIPT_MISSING", sEffectId, "record-receipt")
    if sAction == "record-receipt":
        return _fdictMakeDecision("ALLOW", "RECORD_RECEIPT", sEffectId, sAction)
    if not dictEvidence["sAcknowledgementSha256"]:
        return _fdictMakeDecision("HOLD", "ACK_MISSING", sEffectId, "acknowledge")
    if sAction == "acknowledge":
        return _fdictMakeDecision("ALLOW", "RECORD_ACK", sEffectId, sAction)
    if dictStored["sStage"] == "RECONCILED":
        return _fdictMakeDecision("HOLD", "ALREADY_RECONCILED", sEffectId)
    return _fdictMakeDecision("ALLOW", "RECONCILE_EXISTING", sEffectId, "reconcile")


def _fdictEvaluateDecision(dictState, dictProposal):
    if not _fbIsState(dictState) or not _fbIsProposal(dictProposal):
        return _fdictMakeDecision("REFUSE", "MALFORMED_INPUT")
    if dictState["sIntegrity"] != "VALID":
        return _fdictMakeDecision("HOLD", "JOURNAL_" + dictState["sIntegrity"])
    if dictProposal["dictSubject"] != dictState["dictSubject"]:
        return _fdictMakeDecision("REFUSE", "SUBJECT_MISMATCH")
    if (dictProposal["iExpectedRevision"] != dictState["iRevision"]
            or dictProposal["sExpectedSnapshotSha256"] != dictState["sSnapshotSha256"]):
        return _fdictMakeDecision("REFUSE", "STALE_SNAPSHOT")
    sAction = dictProposal["sAction"]
    sPhase = dictState["dictSubject"]["sPhase"]
    if sAction not in ("advance-phase", "select-review-subject", "bind-execution-context"):
        dictDecision = _fdictCheckLease(dictState, dictProposal)
        if dictDecision["sDecision"] != "ALLOW":
            return dictDecision
    if sAction == "bind-execution-context":
        dictBinding = dictProposal["dictBinding"]
        if len(dictState["listSubjectTransitions"]) >= 256:
            return _fdictMakeDecision("HOLD", "PHASE_HISTORY_BOUND_REACHED")
        if (dictBinding["dictFromSubject"] != dictState["dictSubject"]
                or dictBinding["dictSigner"] != {"sRole": "chair", "iUid": dictState["iChairUid"]}):
            return _fdictMakeDecision("REFUSE", "EXECUTION_BINDING_SUBJECT_OR_SIGNER_MISMATCH")
        if any(dictEffect["sStage"] not in SET_TERMINAL_STAGES
               for dictEffect in dictState["dictEffects"].values()):
            return _fdictMakeDecision("HOLD", "UNRESOLVED_EFFECT")
        return _fdictMakeDecision("ALLOW", "BIND_EXECUTION_CONTEXT")
    if sAction == "select-review-subject":
        dictSelection = dictProposal["dictSelection"]
        if len(dictState["listSubjectTransitions"]) >= 256:
            return _fdictMakeDecision("HOLD", "PHASE_HISTORY_BOUND_REACHED")
        if (dictSelection["dictFromSubject"] != dictState["dictSubject"]
                or dictSelection["dictSigner"] != {"sRole": "chair", "iUid": dictState["iChairUid"]}):
            return _fdictMakeDecision("REFUSE", "REVIEW_SELECTION_SUBJECT_OR_SIGNER_MISMATCH")
        if any(dictEffect["sStage"] not in SET_TERMINAL_STAGES
               for dictEffect in dictState["dictEffects"].values()):
            return _fdictMakeDecision("HOLD", "UNRESOLVED_EFFECT")
        return _fdictMakeDecision("ALLOW", "SELECT_REVIEW_SUBJECT")
    if sAction == "advance-phase":
        if len(dictState["listSubjectTransitions"]) >= 256:
            return _fdictMakeDecision("HOLD", "PHASE_HISTORY_BOUND_REACHED")
        iPhase = SA_PHASES.index(sPhase)
        if dictProposal["sNextPhase"] != SA_PHASES[(iPhase + 1) % len(SA_PHASES)]:
            return _fdictMakeDecision("REFUSE", "PHASE_ORDER_MISMATCH")
        if any(dictEffect["sStage"] not in SET_TERMINAL_STAGES
               for dictEffect in dictState["dictEffects"].values()):
            return _fdictMakeDecision("HOLD", "UNRESOLVED_EFFECT")
        dictDecision = _fdictCheckBarrier(dictState, DICT_PHASE_BARRIERS[sPhase])
        if dictDecision["sDecision"] != "ALLOW":
            return dictDecision
        dictDecision = _fdictCheckBarrier(dictState, DICT_EXIT_BARRIERS[sPhase], True)
        if dictDecision["sDecision"] != "ALLOW":
            return dictDecision
        return _fdictMakeDecision("ALLOW", "ADVANCE_PHASE", "", sAction)
    if sAction in ("acquire-lease", "persist-intent", "publish"):
        if dictProposal["dictRequest"]["sTaskClass"] == "activation":
            dictDecision = _fdictCheckActivationAuthority(dictState, dictProposal["dictRequest"])
        else:
            dictDecision = _fdictCheckBarrier(dictState, DICT_PHASE_BARRIERS[sPhase])
        if dictDecision["sDecision"] != "ALLOW":
            return dictDecision
        if dictProposal["dictRequest"]["sKind"] == "task":
            dictDecision = _fdictCheckTaskAuthority(dictState, dictProposal["dictRequest"])
            if dictDecision["sDecision"] != "ALLOW":
                return dictDecision
    if sAction == "acquire-lease":
        if dictProposal["dictRequest"]["sEffectId"] in dictState["dictEffects"]:
            return _fdictMakeDecision("REFUSE", "EFFECT_ID_REUSED")
        return _fdictMakeDecision("ALLOW", "ACQUIRE_LEASE", "", sAction)
    return _fdictCheckEffect(dictState, dictProposal)


def _fdictProposeTransition(dictState, dictProposal, dictDecision):
    dictNextState = deepcopy(dictState)
    dictRequest = deepcopy(dictProposal.get("dictRequest"))
    sAction = dictProposal["sAction"]
    sEffectId = dictRequest["sEffectId"] if dictRequest is not None else ""
    if sAction == "acquire-lease":
        dictNextState["iLeaseGeneration"] = dictRequest["iLeaseGeneration"]
        dictNextState["dictLease"] = {
            "sWorkerId": dictRequest["sWorkerId"],
            "iGeneration": dictRequest["iLeaseGeneration"],
            "iExpiresAt": dictProposal["iExpiresAt"],
        }
    elif sAction == "advance-phase":
        dictNextState["dictSubject"] = _fdictBuildNextPhaseSubject(
            dictState["dictSubject"], dictProposal["sNextPhase"])
        dictExitFact = next(dictFact for dictFact in dictState["listBarrierFacts"]
                            if dictFact["sBarrier"] == DICT_EXIT_BARRIERS[dictState["dictSubject"]["sPhase"]])
        dictNextState["listSubjectTransitions"].append({
            "sTransitionKind": "phase-advance",
            "dictFromSubject": deepcopy(dictState["dictSubject"]),
            "dictToSubject": deepcopy(dictNextState["dictSubject"]),
            "dictExitBarrierFact": deepcopy(dictExitFact),
        })
        if dictProposal["sNextPhase"] == "source-preparation":
            dictNextState["dictLease"] = None
    elif sAction == "bind-execution-context":
        dictBinding = deepcopy(dictProposal["dictBinding"])
        dictNextState["dictSubject"] = deepcopy(dictBinding["dictToSubject"])
        dictNextState["listSubjectTransitions"].append({
            "sTransitionKind": "execution-binding", "dictFromSubject": deepcopy(dictState["dictSubject"]),
            "dictToSubject": deepcopy(dictBinding["dictToSubject"]), "dictBinding": dictBinding})
        dictNextState["dictLease"] = None
        dictNextState["dictActivationPermit"] = None
        dictNextState["listBarrierFacts"] = []
        dictNextState["dictBarrierSubjects"] = {}
    elif sAction == "select-review-subject":
        dictSelection = deepcopy(dictProposal["dictSelection"])
        dictNextState["dictSubject"] = deepcopy(dictSelection["dictToSubject"])
        dictNextState["listSubjectTransitions"].append({
            "sTransitionKind": "review-selection", "dictFromSubject": deepcopy(dictState["dictSubject"]),
            "dictToSubject": deepcopy(dictSelection["dictToSubject"]), "dictSelection": dictSelection})
        dictNextState["dictLease"] = None
        dictNextState["dictActivationPermit"] = None
        dictNextState["listBarrierFacts"] = []
        dictNextState["dictBarrierSubjects"] = {}
    else:
        dictNextState["dictEffects"][sEffectId] = {
            "dictRequest": dictRequest,
            "sStage": {
                "persist-intent": "INTENT", "publish": "PUBLISHED",
                "observe": "OBSERVED", "record-receipt": "RECEIPT",
                "acknowledge": "ACKNOWLEDGED", "reconcile": "RECONCILED",
            }[sAction],
        }
    dictNextState["iRevision"] += 1
    dictDecision["dictNextState"] = dictNextState
    dictDecision["listIntents"] = [deepcopy(dictProposal)]
    return dictDecision


def fdictCheckDecision(dictState, dictProposal):
    """Return a decision and provisional next state/intents without mutation.

    ALLOW authorizes only the named action under the writer's held lock. The
    returned snapshot digest still identifies the input, not committed output;
    the writer must derive the next snapshot from actual durable bytes. Time,
    accepted barriers and observed evidence are verified bridge inputs. Hash
    syntax alone never proves genuine consensus, ownership or settlement.
    State schema 3 separates Council review and chair technical provenance,
    and carries immutable full-subject exit/entry phase edges. Activation is
    one instruction and one Native request under an exact accepted permit.
    dictBarrierSubjects preserves original report subjects. The bridge must
    verify their applicability to current Strategy, Guide/scope, installation
    and quality candidate; phase progress never rewrites an accepted report.
    """
    dictDecision = _fdictEvaluateDecision(dictState, dictProposal)
    if dictDecision["sDecision"] != "ALLOW":
        return dictDecision
    return _fdictProposeTransition(dictState, dictProposal, dictDecision)
