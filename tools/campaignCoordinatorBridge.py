"""Reconstruct authority and commit one decision under the actual journal lock.

Only three fixed, trusted callable bindings cross the effect boundary. Controller
paths and a genuine exact-source promotion are operational DATA, never proposal
fields. Owned fixtures are explicitly synthetic and cannot authorize a campaign.
"""

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time

from tools import campaignCoordinator, campaignJournalWriter

__all__ = ["fdictCheckAndCommit", "fdictReadControllerState"]

SET_CONTROLLER_KEYS = {
    "sMode", "sJournalPath", "sStatePath", "sEvidencePath", "sRequestRoot",
    "sEffectRoot", "saAllowedReadRoots", "saAllowedWriteRoots", "sInstallationPath",
}
SET_ADAPTER_KEYS = {"fnPublishInstruction", "fnPublishTask", "fdictObserveEffect"}
SET_EVIDENCE_KEYS = {
    "sRequestSha256", "sOutcome", "sReceiptSha256", "sReceiptRequestSha256",
    "sAcknowledgementSha256", "sAcknowledgementRequestSha256",
}
T_AUTHORITY_FIELDS = ("sPlanSha256", "sGuideSha256", "sSourceSha256",
                      "sMembershipSha256", "sInstallationId", "sRuntimeScopeSha256")


def _fnRequire(bCondition, sReason):
    if not bCondition:
        raise ValueError(sReason)


def _fdictRejectDuplicateKeys(listPairs):
    dictValue = {}
    for sKey, jsonValue in listPairs:
        _fnRequire(sKey not in dictValue, "duplicate authority JSON key")
        dictValue[sKey] = jsonValue
    return dictValue


def _fnRejectNonfinite(sValue):
    raise ValueError("nonfinite authority JSON")


def _fdictDecode(baContent):
    jsonValue = json.loads(baContent.decode("utf-8"),
                           object_pairs_hook=_fdictRejectDuplicateKeys,
                           parse_constant=_fnRejectNonfinite)
    json.dumps(jsonValue, allow_nan=False)
    _fnRequire(type(jsonValue) is dict, "authority JSON must be an object")
    return jsonValue


def _fsHash(baContent):
    return hashlib.sha256(baContent).hexdigest()


def _fbIsDigest(sValue):
    return type(sValue) is str and re.fullmatch(r"[0-9a-f]{64}", sValue) is not None


def _fpathConfine(dictController, sPath, bWrite=False):
    _fnRequire(type(sPath) is str, "controller path must be text")
    pathFile = Path(sPath)
    _fnRequire(pathFile.is_absolute() and ".." not in pathFile.parts,
               "controller path must be absolute without traversal")
    saRoots = dictController["saAllowedWriteRoots" if bWrite else "saAllowedReadRoots"]
    _fnRequire(any(pathFile == Path(sRoot) or Path(sRoot) in pathFile.parents
                   for sRoot in saRoots), "path is outside its controller roots")
    _fnRequire(pathFile.parent.resolve(strict=True) == pathFile.parent,
               "controller path has an aliased ancestor")
    return pathFile


def _fbaRead(dictController, sPath, iMaximumBytes=33554432, bChairOwned=False):
    pathFile = _fpathConfine(dictController, sPath)
    iDescriptor = os.open(str(pathFile), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(iDescriptor, "rb") as fileInput:
        recordBefore = os.fstat(fileInput.fileno())
        _fnRequire(stat.S_ISREG(recordBefore.st_mode) and recordBefore.st_nlink == 1
                   and recordBefore.st_size <= iMaximumBytes, "invalid authority file type or bound")
        if bChairOwned:
            iSigner = 501 if dictController["sMode"] == "campaign" else os.getuid()
            _fnRequire(recordBefore.st_uid == iSigner and stat.S_IMODE(recordBefore.st_mode) == 0o600,
                       "chair evidence is not privately owned by its actual signer")
        baContent = fileInput.read(iMaximumBytes + 1)
        recordAfter = os.fstat(fileInput.fileno())
    recordFinal = pathFile.lstat()
    _fnRequire(len(baContent) == recordBefore.st_size <= iMaximumBytes
               and all(getattr(recordBefore, sField) == getattr(recordAfter, sField)
                       == getattr(recordFinal, sField) for sField in (
                           "st_dev", "st_ino", "st_uid", "st_gid", "st_mode",
                           "st_nlink", "st_size", "st_mtime_ns", "st_ctime_ns")),
               "authority file changed while reading")
    return baContent


def _fbaReadPin(dictController, dictPin, bChairOwned=False):
    _fnRequire(type(dictPin) is dict and set(dictPin) == {"sPath", "sSha256", "iBytes"}
               and type(dictPin["iBytes"]) is int and 0 <= dictPin["iBytes"] <= 33554432
               and _fbIsDigest(dictPin["sSha256"]), "invalid closed authority pin")
    baContent = _fbaRead(dictController, dictPin["sPath"], dictPin["iBytes"], bChairOwned)
    _fnRequire(len(baContent) == dictPin["iBytes"] and _fsHash(baContent) == dictPin["sSha256"],
               "authority pin does not match actual bytes")
    return baContent


def _fnValidateController(dictController):
    _fnRequire(type(dictController) is dict and set(dictController) == SET_CONTROLLER_KEYS
               and dictController["sMode"] in ("owned-fixture", "campaign"),
               "invalid closed controller schema")
    for sKey in ("saAllowedReadRoots", "saAllowedWriteRoots"):
        _fnRequire(type(dictController[sKey]) is list and bool(dictController[sKey]),
                   "controller roots must be nonempty lists")
        for sRoot in dictController[sKey]:
            _fnRequire(type(sRoot) is str and Path(sRoot).is_absolute()
                       and Path(sRoot).resolve(strict=True) == Path(sRoot)
                       and Path(sRoot).is_dir(), "controller root must be an existing unaliased directory")
    for sKey in ("sJournalPath", "sStatePath", "sEvidencePath", "sRequestRoot", "sEffectRoot", "sInstallationPath"):
        _fpathConfine(dictController, dictController[sKey])
    for sKey in ("sJournalPath", "sEffectRoot"):
        _fpathConfine(dictController, dictController[sKey], True)
    _fnRequire(len({dictController[sKey] for sKey in (
        "sJournalPath", "sStatePath", "sEvidencePath")}) == 3, "controller files must be distinct")


def _fdictReadReviewerMembership(dictMembership):
    saMembers = dictMembership.get("saActiveMembers")
    _fnRequire(type(saMembers) is list and all(type(sRole) is str and sRole for sRole in saMembers)
               and len(saMembers) == len(set(saMembers))
               and "chair" in saMembers, "membership must name unique actual participants")
    _fnRequire(not ("dictActiveReviewers" in dictMembership and "dictActiveReviewer" in dictMembership),
               "membership cannot contain conflicting singular and per-reviewer authorities")
    dictReviewers = dictMembership.get("dictActiveReviewers")
    if dictReviewers is None:
        dictReviewer = dictMembership.get("dictActiveReviewer")
        _fnRequire(type(dictReviewer) is dict and type(dictReviewer.get("sRole")) is str,
                   "original reviewer membership is missing")
        dictReviewers = {dictReviewer["sRole"]: dictReviewer}
    _fnRequire(type(dictReviewers) is dict and set(dictReviewers) == set(saMembers) - {"chair"}
               and bool(dictReviewers), "reviewer map does not cover the actual non-chair membership")
    saConversations = []
    for sRole, dictReviewer in dictReviewers.items():
        _fnRequire(type(dictReviewer) is dict and dictReviewer.get("sRole") == sRole
                   and type(dictReviewer.get("sConversationId")) is str and dictReviewer["sConversationId"],
                   "reviewer has no original role and conversation binding")
        saConversations.append(dictReviewer["sConversationId"])
    _fnRequire(len(saConversations) == len(set(saConversations)),
               "different reviewers cannot share one original conversation")
    return dictReviewers


def _fdictVerifyOriginalReport(dictController, dictPins, sExpectedDigest, dictMembership, sExpectedRole,
                              sExpectedMembershipSha256=None):
    _fnRequire(type(dictPins) is dict and set(dictPins) == {
        "dictReportPin", "dictReceiptPin", "dictOriginalLinePin", "dictInstructionPin", "dictPacketPin"},
        "report provenance has an unexpected schema")
    dictReport = _fdictDecode(_fbaReadPin(dictController, dictPins["dictReportPin"]))
    dictReceipt = _fdictDecode(_fbaReadPin(dictController, dictPins["dictReceiptPin"]))
    baLine = _fbaReadPin(dictController, dictPins["dictOriginalLinePin"])
    dictInstruction = _fdictDecode(_fbaReadPin(dictController, dictPins["dictInstructionPin"]))
    baPacket = _fbaReadPin(dictController, dictPins["dictPacketPin"])
    _fnRequire(baLine.endswith(b"\n") and baLine.count(b"\n") == 1
               and _fdictDecode(baLine) == dictReceipt and dictReceipt.get("sState") == "completed"
               and dictReceipt.get("sOutputDigest") == sExpectedDigest
               == dictPins["dictReportPin"]["sSha256"] and dictReport.get("sVerdict") == "ACCEPT",
               "original report or completion correspondence failed")
    dictReviewers = _fdictReadReviewerMembership(dictMembership)
    _fnRequire(sExpectedRole in dictReviewers, "report slot is not an actual current reviewer")
    dictReviewer = dictReviewers[sExpectedRole]
    if "dictActiveReviewers" in dictMembership:
        _fnRequire(dictInstruction.get("sMembershipDecisionSha256") == sExpectedMembershipSha256
                       == dictReport.get("sMembershipDecisionSha256")
                   and type(sExpectedMembershipSha256) is str
                   and re.fullmatch(r"[0-9a-f]{64}", sExpectedMembershipSha256),
                   "original instruction belongs to another membership decision")
    saTargets = dictInstruction.get("saTargetRoles")
    _fnRequire(type(saTargets) is list and all(type(sRole) is str and sRole for sRole in saTargets)
               and len(saTargets) == len(set(saTargets))
               and sExpectedRole in saTargets and set(saTargets) <= set(dictReviewers)
               and set(dictInstruction.get("dictAssignments", {})) == set(saTargets),
               "original instruction targets do not match its actual reviewer membership")
    for sKey in ("sRole", "sConversationId", "sInstructionId", "iSequence", "sInstructionDigest"):
        _fnRequire(dictReceipt.get(sKey) == dictReport.get(sKey), "report completion envelope differs")
    _fnRequire(dictReport.get("sRole") == dictReviewer["sRole"]
               and dictReport.get("sConversationId") == dictReviewer["sConversationId"]
               and dictReport.get("sInstructionId") == dictInstruction.get("sInstructionId")
               and dictReport.get("sTaskId") == dictInstruction.get("sTaskId")
               and dictReport.get("sPhase") == dictInstruction.get("sPhase")
               and dictReport.get("sRound") == dictInstruction.get("sRound")
               and dictReport.get("sPacketDigest") == _fsHash(baPacket),
               "report is not from the addressed current original reviewer")
    dictHashed = {sKey: jsonValue for sKey, jsonValue in dictInstruction.items()
                  if sKey not in ("iSequence", "sInstructionDigest")}
    sInstructionDigest = _fsHash(json.dumps(dictHashed, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode())
    _fnRequire(sInstructionDigest == dictInstruction.get("sInstructionDigest")
               == dictReport.get("sInstructionDigest"), "original instruction digest differs")
    listCanonical = [_fdictDecode(baLine) for baLine in _fbaRead(
        dictController, dictController["sJournalPath"]).splitlines()]
    _fnRequire(type(dictReport.get("iSequence")) is int
               and any(dictEvent.get("iSequence") == dictReport["iSequence"]
                   and dictEvent.get("sEventKind") == "council-instruction-published"
                   and dictEvent.get("sActorId") == "chair"
                   and dictEvent.get("dictInstruction") == dictInstruction for dictEvent in listCanonical),
               "original report has no genuine addressed canonical instruction")
    dictAssignment = dictInstruction.get("dictAssignments", {}).get(dictReviewer["sRole"], {})
    _fnRequire(dictAssignment.get("sPacketDigest") == _fsHash(baPacket)
               and dictAssignment.get("sExpectedConversationId") == dictReviewer["sConversationId"]
               and dictAssignment.get("sOutputPath") == dictReceipt.get("sOutputPath"),
               "original packet, recipient or output binding differs")
    return dictReport


def _fdictVerifyReviewerReportSet(dictController, dictReviews, dictMembership, sMembershipSha256):
    dictReviewers = _fdictReadReviewerMembership(dictMembership)
    _fnRequire(type(dictReviews) is dict and set(dictReviews) == set(dictReviewers),
               "original review set does not cover every required reviewer")
    dictVerified = {}
    for sRole, dictSlots in dictReviews.items():
        _fnRequire(type(dictSlots) is dict and set(dictSlots) == {"dictIndependent", "dictCrossReview"},
                   "each reviewer requires separate independent and cross-review provenance")
        dictVerified[sRole] = {}
        for sSlot, dictPins in dictSlots.items():
            dictVerified[sRole][sSlot] = _fdictVerifyOriginalReport(dictController, dictPins,
                dictPins["dictReportPin"]["sSha256"], dictMembership, sRole, sMembershipSha256)
        if "dictActiveReviewers" in dictMembership:
            for sSlot, saInstructionTypes in (("dictIndependent", ("review", "independent-review")),
                                               ("dictCrossReview", ("cross-review",))):
                dictReport = dictVerified[sRole][sSlot]
                dictInstruction = _fdictDecode(_fbaReadPin(dictController, dictSlots[sSlot]["dictInstructionPin"]))
                _fnRequire(dictReport.get("sInstructionType") == dictInstruction.get("sInstructionType")
                           and dictInstruction.get("sInstructionType") in saInstructionTypes,
                           "original report does not fill its independent or cross-review stage")
            _fnRequire(dictVerified[sRole]["dictCrossReview"].get("sOriginalIndependentReportSha256")
                           == dictSlots["dictIndependent"]["dictReportPin"]["sSha256"],
                       "cross-review does not bind this reviewer's original independent report")
        _fnRequire(dictSlots["dictIndependent"]["dictReportPin"]["sSha256"]
                       != dictSlots["dictCrossReview"]["dictReportPin"]["sSha256"]
                   and dictVerified[sRole]["dictIndependent"]["sInstructionId"]
                       != dictVerified[sRole]["dictCrossReview"]["sInstructionId"],
                   "one original report or instruction cannot fill both review stages")
    return dictVerified


def _fnVerifyPromotion(dictController, dictCatalog, baInitial, dictMembership, dictAdapters):
    dictPromotion = _fdictDecode(_fbaReadPin(dictController, dictCatalog["dictPromotionPin"]))
    setPromotion = {"sState", "sOperationalRole", "sControllerSha256",
        "sInitialStateSha256", "sAuthoritySchema", "sGuideSha256", "sMembershipSha256",
        "dictSources", "dictAdapterSources", "iChairUid", "dictActivationScopePin"}
    dictReviewers = _fdictReadReviewerMembership(dictMembership)
    bPerReviewer = "dictOriginalReviews" in dictPromotion
    setPromotion.add("dictOriginalReviews" if bPerReviewer else "dictOriginalReview")
    _fnRequire(set(dictPromotion) == setPromotion
        and dictPromotion["sState"] == ("EXACT_COORDINATOR_OPERATIONAL_PROMOTION"
            if dictController["sMode"] == "campaign" else "OWNED_FIXTURE_COORDINATOR_PROMOTION_NOT_OPERATIONAL")
        and dictPromotion["sOperationalRole"] == ("chair501" if dictController["sMode"] == "campaign" else "owned-fixture")
        and dictPromotion["iChairUid"] == (501 if dictController["sMode"] == "campaign" else os.getuid()),
        "genuine exact promotion is missing")
    baController = json.dumps(dictController, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    dictInitial = _fdictDecode(baInitial)
    _fnRequire(dictPromotion["sControllerSha256"] == _fsHash(baController)
               and dictPromotion["sInitialStateSha256"] == _fsHash(baInitial)
               and dictPromotion["sMembershipSha256"] == dictInitial["dictSubject"]["sMembershipSha256"]
               and dictPromotion["sGuideSha256"] == dictInitial["dictSubject"]["sGuideSha256"]
               and dictPromotion["iChairUid"] == dictInitial["iChairUid"]
               and dictPromotion["sAuthoritySchema"] == ("campaign-authorities-v4-split"
                   if dictController["sMode"] == "campaign" else "owned-fixture-authorities-v4")
               and bPerReviewer,
               "promotion does not cover this controller and authority schema")
    _fnRequire(dictAdapters is not None and set(dictPromotion["dictAdapterSources"]) == SET_ADAPTER_KEYS,
               "promoted fixed adapters must be supplied for campaign state reconstruction")
    for sName, fnAdapter in dictAdapters.items():
        dictBinding = dictPromotion["dictAdapterSources"][sName]
        _fnRequire(set(dictBinding) == {"dictSourcePin", "sFunction"}
                   and hasattr(fnAdapter, "__code__")
                   and fnAdapter.__code__.co_filename == dictBinding["dictSourcePin"]["sPath"]
                   and fnAdapter.__code__.co_name == dictBinding["sFunction"],
                   "adapter is not the reviewed fixed callable binding")
        _fbaReadPin(dictController, dictBinding["dictSourcePin"])
    dictModules = {"campaignCoordinator.py": campaignCoordinator,
                   "campaignCoordinatorBridge.py": __file__,
                   "campaignJournalWriter.py": campaignJournalWriter}
    _fnRequire(set(dictPromotion["dictSources"]) == set(dictModules), "promotion source closure differs")
    for sName, moduleSource in dictModules.items():
        sPath = moduleSource if type(moduleSource) is str else moduleSource.__file__
        _fnRequire(_fsHash(_fbaRead(dictController, sPath)) == dictPromotion["dictSources"][sName],
                   "operational source has not been promoted exactly")
    if bPerReviewer:
        dictVerified = _fdictVerifyReviewerReportSet(dictController, dictPromotion["dictOriginalReviews"],
            dictMembership, dictCatalog["dictMembershipPin"]["sSha256"])
        listReports = [dictReport for dictSlots in dictVerified.values() for dictReport in dictSlots.values()]
        _fnRequire(all(all(dictReport.get(sKey) == dictPromotion[sKey] for sKey in (
            "sInitialStateSha256", "sGuideSha256", "sMembershipSha256", "sAuthoritySchema", "iChairUid"))
            and dictReport.get("sActivationScopeSha256") == (dictPromotion["dictActivationScopePin"]["sSha256"]
                if dictPromotion["dictActivationScopePin"] is not None else "")
            for dictReport in listReports), "promotion review does not bind exact initial membership and state")
    else:
        dictPins = dictPromotion["dictOriginalReview"]
        sRole = next(iter(dictReviewers))
        listReports = [_fdictVerifyOriginalReport(dictController, dictPins,
            dictPins["dictReportPin"]["sSha256"], dictMembership, sRole)]
    _fnRequire(all(dictReport.get("bAcceptCoordinatorPromotion") is True
        and dictReport.get("dictPromotedSources") == dictPromotion["dictSources"]
        and dictReport.get("sOperationalRole") == dictPromotion["sOperationalRole"]
        and dictReport.get("sControllerSha256") == dictPromotion["sControllerSha256"]
        and dictReport.get("dictAdapterSources") == dictPromotion["dictAdapterSources"]
        for dictReport in listReports), "not every original review accepts exact operational promotion")


def _fnRequireDocumentSubjectAdoption(dictController, dictRecord):
    dictFact = dictRecord["dictFact"]
    dictPin = dictRecord["dictSubjectAdoptionPin"]
    if not dictFact["sSubjectAdoptionSha256"]:
        _fnRequire(dictPin is None, "fresh Council fact must not substitute document adoption")
        return
    _fnRequire(dictFact["sBarrier"] in ("guide-accepted", "strategy-accepted")
               and dictPin is not None and dictPin["sSha256"] == dictFact["sSubjectAdoptionSha256"],
               "only document ENTRY can use an explicit adoption")
    dictAdoption = _fdictReadSignedPin(dictController, dictPin)
    if "dictOriginalReviews" in dictRecord:
        dictExpected = {
            "sState": "CHAIR_ADOPTS_EXISTING_DOCUMENT_FOR_EXACT_COORDINATOR_SUBJECT",
            "sBarrier": dictFact["sBarrier"], "dictCoordinatorSubject": dictFact["dictSubject"],
            "dictAgreementPin": dictRecord["dictAgreementPin"],
            "dictOriginalMembershipPin": dictRecord["dictMembershipPin"],
            "dictOriginalReviews": dictRecord["dictOriginalReviews"],
            "dictChairPin": dictRecord["dictChairPin"],
            "bEpochRoundAndPhaseAreChairProjection": True,
            "bFreshReviewerAcceptanceOfCoordinatorSubjectClaimed": False}
    else:
        dictExpected = {
            "sState": "CHAIR_ADOPTS_EXISTING_DOCUMENT_FOR_EXACT_COORDINATOR_SUBJECT",
            "sBarrier": dictFact["sBarrier"], "dictCoordinatorSubject": dictFact["dictSubject"],
            "dictAgreementPin": dictRecord["dictAgreementPin"],
            "dictIndependentReportPin": dictRecord["dictOriginalReview"]["dictReportPin"],
            "dictCrossReviewReportPin": dictRecord["dictOriginalCrossReview"]["dictReportPin"],
            "dictOriginalInstructionPin": dictRecord["dictOriginalReview"]["dictInstructionPin"],
            "dictChairPin": dictRecord["dictChairPin"],
            "bEpochRoundAndPhaseAreChairProjection": True,
            "bFreshReviewerAcceptanceOfCoordinatorSubjectClaimed": False}
    _fnRequire(dictAdoption == dictExpected, "document subject adoption differs from exact original provenance")


def _ftReadBarrierProvenance(dictController, dictRecord, dictCurrentMembershipPin):
    setCommon = {"dictFact", "dictAgreementPin", "dictChairPin", "dictSubjectAdoptionPin"}
    if "dictHistoricalAliasPin" in dictRecord:
        setCommon.add("dictHistoricalAliasPin")
    if dictRecord["dictFact"]["sBarrier"] == "quality-accepted":
        setCommon.add("dictCiMatrixPin")
    bPerReviewer = "dictOriginalReviews" in dictRecord
    if bPerReviewer:
        _fnRequire(set(dictRecord) == setCommon | {"dictMembershipPin", "dictOriginalReviews"},
                   "invalid per-reviewer barrier provenance record")
    else:
        setLegacy = setCommon | {"dictOriginalReview", "dictOriginalCrossReview"}
        _fnRequire(set(dictRecord) in (setLegacy, setLegacy | {"dictMembershipPin"}),
                   "invalid original single-reviewer barrier provenance record")
    dictMembershipPin = dictRecord.get("dictMembershipPin", dictCurrentMembershipPin)
    dictMembership = _fdictDecode(_fbaReadPin(dictController, dictMembershipPin))
    dictReviewers = _fdictReadReviewerMembership(dictMembership)
    if bPerReviewer:
        dictReviews = dictRecord["dictOriginalReviews"]
    else:
        _fnRequire(len(dictReviewers) == 1, "legacy single-reviewer record cannot supply restored membership votes")
        dictReviews = {next(iter(dictReviewers)): {
            "dictIndependent": dictRecord["dictOriginalReview"],
            "dictCrossReview": dictRecord["dictOriginalCrossReview"]}}
    dictVerified = _fdictVerifyReviewerReportSet(dictController, dictReviews, dictMembership, dictMembershipPin["sSha256"])
    return dictMembershipPin, dictMembership, dictReviews, dictVerified


def _fdictVerifyCouncilBarrier(dictController, dictRecord, dictCatalog, dictSubject, bCurrent):
    dictFact = dictRecord["dictFact"]
    _fnRequire(campaignCoordinator._fbIsBarrier(dictFact)
               and dictFact["sAuthorityKind"] == "council-review", "invalid Council fact kind")
    dictOriginalMembershipPin, dictOriginalMembership, dictReviews, dictVerified = _ftReadBarrierProvenance(
        dictController, dictRecord, dictCatalog["dictMembershipPin"])
    saOriginalMembers = dictOriginalMembership["saActiveMembers"]
    if bCurrent:
        _fnRequire(dictOriginalMembershipPin == dictCatalog["dictMembershipPin"],
                   "current barrier is not accepted under current membership")
    dictAgreement = _fdictDecode(_fbaReadPin(dictController, dictRecord["dictAgreementPin"]))
    _fnRequire(dictAgreement.get("sVerdict") == "ACCEPT"
               and dictAgreement.get("sResolution") in ("UNANIMOUS_SUPPORT", "DISAGREEMENTS_LOGGED")
                   and (dictAgreement["sResolution"] != "DISAGREEMENTS_LOGGED"
                        or (dictAgreement.get("bAllMembersAcceptAdvancement") is True
                            and dictAgreement.get("bUnresolvedBlockingObjection") is False))
               and dictAgreement.get("dictAuthority", {}).get("sMembershipDecisionSha256")
                   == dictOriginalMembershipPin["sSha256"]
               and dictFact["dictSubject"]["sMembershipSha256"] == dictOriginalMembershipPin["sSha256"]
               and _flistReadAgreementMembers(dictController, dictRecord, dictAgreement, dictOriginalMembership) == saOriginalMembers
               and dictFact["sAgreementSha256"] == dictRecord["dictAgreementPin"]["sSha256"],
               "barrier has no genuine applicable unanimous agreement")
    sFirstReviewer = sorted(dictReviews)[0]
    dictIndependent = dictVerified[sFirstReviewer]["dictIndependent"]
    dictChair = _fdictDecode(_fbaReadPin(dictController, dictRecord["dictChairPin"]))
    _fnRequire(dictChair.get("sVerdict") == "ACCEPT", "chair agreement is missing")
    sBarrier = dictFact["sBarrier"]
    dictOriginalSubject = dictFact["dictSubject"]
    saFields = ["sPlanSha256", "sMembershipSha256"]
    if sBarrier != "strategy-accepted":
        saFields.append("sGuideSha256")
    if sBarrier in ("runtime-accepted", "quality-accepted", "implementation-complete", "settlement-complete"):
        saFields.extend(("sInstallationId", "sRuntimeScopeSha256"))
    if sBarrier in ("quality-accepted", "implementation-complete", "settlement-complete"):
        saFields.append("sSourceSha256")
    if bCurrent:
        _fnRequire(all(dictOriginalSubject[sKey] == dictSubject[sKey] for sKey in saFields),
                   "original accepted subject no longer applies to current authority")
    dictRawSubject = dictAgreement.get("dictSubject", {})
    if sBarrier == "guide-accepted":
        _fnRequire(dictAgreement.get("sState") == "WAYPOINT_IMPLEMENTATION_GUIDE_AGREED"
                   and dictRawSubject.get("sDocumentSha256") == dictOriginalSubject["sGuideSha256"]
                   == dictIndependent.get("sCandidateDocumentSha256")
                   and dictRawSubject.get("sSourceManifestSha256") == dictIndependent.get("sSourceManifestSha256")
                   and dictRawSubject.get("sScopeSha256") == dictIndependent.get("sGuideScopeSha256"),
                   "Guide original document, source or scope differs")
    elif sBarrier == "strategy-accepted":
        _fnRequire(dictAgreement.get("sState") == "CAMPAIGN_STRATEGY_AGREED"
                   and dictRawSubject.get("sDocumentSha256") == dictOriginalSubject["sPlanSha256"],
                   "Strategy original plan differs")
    else:
        _fnRequire(dictRawSubject == dictOriginalSubject,
                   "completion or runtime original subject differs")
    if "dictOriginalReviews" in dictRecord:
        for dictSlots in dictVerified.values():
            for dictReport in dictSlots.values():
                if sBarrier == "guide-accepted":
                    _fnRequire(dictReport.get("sCandidateDocumentSha256") == dictRawSubject.get("sDocumentSha256")
                        and dictReport.get("sSourceManifestSha256") == dictRawSubject.get("sSourceManifestSha256")
                        and dictReport.get("sGuideScopeSha256") == dictRawSubject.get("sScopeSha256"),
                        "one reviewer accepted a different Guide subject")
                elif sBarrier == "strategy-accepted":
                    _fnRequire(dictReport.get("sCandidateDocumentSha256") == dictRawSubject.get("sDocumentSha256"),
                        "one reviewer accepted a different Strategy subject")
                else:
                    _fnRequire(dictReport.get("dictSubject") == dictOriginalSubject,
                        "one reviewer accepted a different complete coordinator subject")
    _fnRequire(dictFact["saMembers"] == saOriginalMembers
               and set(dictFact["dictReports"]) == set(saOriginalMembers)
               and all(dictFact["dictReports"][sRole] == {
                   "sIndependentSha256": dictSlots["dictIndependent"]["dictReportPin"]["sSha256"],
                   "sCrossReviewSha256": dictSlots["dictCrossReview"]["dictReportPin"]["sSha256"]}
                   for sRole, dictSlots in dictReviews.items())
               and dictFact["dictReports"]["chair"] == {
                   "sIndependentSha256": dictRecord["dictChairPin"]["sSha256"],
                   "sCrossReviewSha256": dictRecord["dictChairPin"]["sSha256"]}
               and dictFact["sReceiptSha256"] == dictReviews[sFirstReviewer]["dictIndependent"]["dictReceiptPin"]["sSha256"],
               "barrier projection is not the original report/receipt set")
    if sBarrier == "quality-accepted":
        _fnVerifyCiMatrix(dictController, dictOriginalSubject, dictRecord["dictCiMatrixPin"])
        sCi = dictRecord["dictCiMatrixPin"]["sSha256"]
        _fnRequire(dictAgreement.get("sCiMatrixSha256") == sCi and dictChair.get("sCiMatrixSha256") == sCi
                   and all(dictSlots["dictCrossReview"].get("sCiMatrixSha256") == sCi
                           and dictSlots["dictCrossReview"].get("sAssessmentScope")
                               == "POST_CI_ADVANCEMENT_REAFFIRMATION_OF_UNCHANGED_SOURCE"
                           and dictSlots["dictCrossReview"].get("sOriginalIndependentReportSha256")
                               == dictReviews[sRole]["dictIndependent"]["dictReportPin"]["sSha256"]
                           for sRole, dictSlots in dictVerified.items()),
                   "final quality reaffirmation does not bind CI and original unchanged-source review")
    _fnRequireDocumentSubjectAdoption(dictController, dictRecord)
    if not dictFact["sSubjectAdoptionSha256"]:
        _fnRequire(dictAgreement.get("dictCoordinatorSubject", dictAgreement.get("dictSubject")) == dictOriginalSubject
                   and all(dictReport.get("dictCoordinatorSubject", dictReport.get("dictSubject")) == dictOriginalSubject
                           for dictSlots in dictVerified.values() for dictReport in dictSlots.values()),
                   "fresh Council acceptance does not bind the whole current subject")
    return dictFact


def _fdictReadSignedPin(dictController, dictPin):
    return _fdictDecode(_fbaReadPin(dictController, dictPin, True))


def _flistReadAgreementMembers(dictController, dictRecord, dictAgreement, dictMembership):
    saMembers = dictAgreement.get("dictAuthority", {}).get("saParticipatingMembers")
    dictPin = dictRecord.get("dictHistoricalAliasPin")
    if dictPin is None:
        return saMembers
    _fnRequire("dictActiveReviewers" not in dictMembership
               and dictMembership.get("saActiveMembers") == ["chair", "reviewer-1"],
               "display alias is only for the original two-member historical roster")
    dictAlias = _fdictReadSignedPin(dictController, dictPin)
    _fnRequire(dictAlias == {
        "sState": "HISTORICAL_TWO_MEMBER_DISPLAY_ALIAS_ONLY",
        "dictMembershipPin": dictRecord["dictMembershipPin"],
        "dictAgreementPin": dictRecord["dictAgreementPin"],
        "dictDisplayAliases": {"original-reviewer-1": "reviewer-1"},
        "dictSigner": {"sRole": "chair", "iUid": 501 if dictController["sMode"] == "campaign" else os.getuid()},
        "bCurrentAuthorityClaimed": False, "bReviewer2AssentClaimed": False},
        "historical display alias is not bound to original bytes and identities")
    _fnRequire(saMembers == ["chair", "original-reviewer-1"], "unexpected original display-role vector")
    return ["chair", "reviewer-1"]


def _fsReadOutcome(dictController, dictPin, saPath):
    _fnRequire(type(saPath) is list and 1 <= len(saPath) <= 16
               and all(type(sKey) is str and 0 < len(sKey) <= 256 for sKey in saPath),
               "outcome path must be a bounded list of actual JSON object keys")
    jsonValue = _fdictDecode(_fbaReadPin(dictController, dictPin))
    for sKey in saPath:
        _fnRequire(type(jsonValue) is dict and sKey in jsonValue, "actual outcome field is missing")
        jsonValue = jsonValue[sKey]
    _fnRequire(type(jsonValue) is str, "actual outcome is not a literal result string")
    return jsonValue


def _fdictVerifyTechnicalBarrier(dictController, dictRecord, dictCatalog, dictChair):
    _fnRequire(set(dictRecord) == {"dictFact", "dictDecisionPin", "dictEvidenceManifestPin"},
               "invalid technical provenance record")
    dictFact = dictRecord["dictFact"]
    _fnRequire(campaignCoordinator._fbIsBarrier(dictFact)
               and dictFact["sAuthorityKind"] == "chair-technical"
               and dictFact["dictSigner"] == dictChair,
               "technical fact has the wrong authority or actual signer")
    dictDecision = _fdictReadSignedPin(dictController, dictRecord["dictDecisionPin"])
    _fnRequire(dictDecision == {
        "sState": "CHAIR_TECHNICAL_BARRIER_DECISION", "sBarrier": dictFact["sBarrier"],
        "dictSubject": dictFact["dictSubject"], "dictMembershipPin": dictCatalog["dictMembershipPin"],
        "dictSigner": dictChair, "sResult": dictFact["sResult"],
        "dictEvidenceManifestPin": dictRecord["dictEvidenceManifestPin"],
        "bCouncilVerdictClaimed": False, "bFailureAcceptedAsSuccess": False}
        and dictFact["sDecisionSha256"] == dictRecord["dictDecisionPin"]["sSha256"]
        and dictFact["sEvidenceManifestSha256"] == dictRecord["dictEvidenceManifestPin"]["sSha256"],
        "technical decision does not bind actual evidence and literal classification")
    dictManifest = _fdictReadSignedPin(dictController, dictRecord["dictEvidenceManifestPin"])
    _fnRequire(set(dictManifest) == {"sState", "sBarrier", "dictSubject", "dictEvidencePins",
        "dictConditions", "listObservations", "dictFormalModelRequirement", "bFailureAcceptedAsSuccess"}
        and dictManifest["sState"] == "ACTUAL_CHAIR_TECHNICAL_EVIDENCE"
        and dictManifest["sBarrier"] == dictFact["sBarrier"]
        and dictManifest["dictSubject"] == dictFact["dictSubject"]
        and dictManifest["bFailureAcceptedAsSuccess"] is False, "technical evidence manifest differs")
    dictRequiredPins = {
        "source-preparation-complete": {"source", "strategy", "provenance"},
        "controls-complete": {"controls", "captures", "source", "guide"},
        "runtime-accepted": {"installation", "context", "runtime", "guide"},
        "implementation-complete": {"wave", "captures", "source", "guide"},
        "settlement-complete": {"activation", "captures", "writers", "ci", "source", "guide"}}
    dictRequiredConditions = {
        "source-preparation-complete": {"bRequiredSourcePrepared", "bAcceptedStrategyApplied"},
        "controls-complete": {"bRequiredControlsVerified"},
        "runtime-accepted": {"bInstallationAndContextVerified", "bNativeScopeVerified", "bWithinExistingGrant"},
        "implementation-complete": {"bRequiredWaveEvidenceRetained", "bAllEffectsKnownSettled", "bGuideOutcomeConditionsVerified"},
        "settlement-complete": {"bActivationVerified", "bAllNormalWritersRouted", "bAllEffectsKnownSettled",
            "bLostAckReconciliationVerified", "bOwnedBridgeRestartVerified", "bRequiredCiMatrixPassed"}}
    sBarrier = dictFact["sBarrier"]
    dictPins = dictManifest["dictEvidencePins"]
    dictConditions = dictManifest["dictConditions"]
    _fnRequire(type(dictPins) is dict and set(dictPins) == dictRequiredPins[sBarrier]
               and type(dictConditions) is dict and set(dictConditions) == dictRequiredConditions[sBarrier]
               and all(jsonValue is None or type(jsonValue) is bool for jsonValue in dictConditions.values()),
               "technical gate has the wrong fixed evidence or condition fields")
    bMissing = any(dictPin is None for dictPin in dictPins.values()) or any(
        jsonValue is None for jsonValue in dictConditions.values())
    bUnsatisfied = any(jsonValue is False for jsonValue in dictConditions.values())
    for sName, dictPin in dictPins.items():
        if dictPin is not None:
            _fbaReadPin(dictController, dictPin)
            sAxis = {"source": "sSourceSha256", "strategy": "sPlanSha256", "guide": "sGuideSha256",
                     "installation": "sInstallationId", "context": "sContextSha256", "runtime": "sRuntimeScopeSha256"}.get(sName)
            if sAxis is not None:
                _fnRequire(dictPin["sSha256"] == dictFact["dictSubject"][sAxis],
                           "technical evidence belongs to another exact subject")
    listObservations = dictManifest["listObservations"]
    _fnRequire(type(listObservations) is list and 1 <= len(listObservations) <= 256,
               "technical gate needs bounded actual observations")
    setIdentifiers = set()
    for dictObservation in listObservations:
        _fnRequire(type(dictObservation) is dict and set(dictObservation) == {
            "sObservationId", "sOutcome", "sDisposition", "dictResultPin", "saOutcomePath"}
            and campaignCoordinator._fbIsIdentifier(dictObservation["sObservationId"])
            and dictObservation["sObservationId"] not in setIdentifiers
            and dictObservation["sOutcome"] in ("PASS", "FAIL", "REFUSED", "UNAVAILABLE", "INDETERMINATE", "INCOMPLETE")
            and dictObservation["sDisposition"] in ("REQUIRED_POSITIVE", "EXPECTED_NEGATIVE",
                "PRESERVED_REFERENCE_EXCEPTION", "PRESERVED_FACILITY_LIMITATION", "REPORTED_ONLY"),
            "invalid actual technical observation")
        setIdentifiers.add(dictObservation["sObservationId"])
        sOutcome = _fsReadOutcome(dictController, dictObservation["dictResultPin"], dictObservation["saOutcomePath"])
        _fnRequire(sOutcome == dictObservation["sOutcome"], "observation relabels the actual literal outcome")
        sDisposition = dictObservation["sDisposition"]
        if sDisposition == "REQUIRED_POSITIVE":
            bUnsatisfied |= sOutcome in ("FAIL", "REFUSED")
            bMissing |= sOutcome in ("UNAVAILABLE", "INDETERMINATE", "INCOMPLETE")
        elif sDisposition == "EXPECTED_NEGATIVE":
            bUnsatisfied |= sOutcome not in ("FAIL", "REFUSED")
        elif sDisposition == "PRESERVED_REFERENCE_EXCEPTION":
            _fnRequire(sOutcome in ("FAIL", "REFUSED"), "reference exception is not the recorded nonpass")
        elif sDisposition == "PRESERVED_FACILITY_LIMITATION":
            _fnRequire(sOutcome in ("UNAVAILABLE", "INDETERMINATE", "INCOMPLETE"), "facility limitation is not the recorded limitation")
    dictFormal = dictManifest["dictFormalModelRequirement"]
    _fnRequire(type(dictFormal) is dict and set(dictFormal) == {"bRequired", "dictResultPin", "saOutcomePath"}
               and type(dictFormal["bRequired"]) is bool, "invalid fixed formal completion requirement")
    if dictFormal["bRequired"]:
        if dictFormal["dictResultPin"] is None:
            _fnRequire(dictFormal["saOutcomePath"] == [], "missing formal output has no actual field path")
            bMissing = True
        else:
            sOutcome = _fsReadOutcome(dictController, dictFormal["dictResultPin"], dictFormal["saOutcomePath"])
            _fnRequire(sOutcome in ("PASS", "FAIL", "REFUSED", "UNAVAILABLE", "INDETERMINATE", "INCOMPLETE"), "invalid formal outcome")
            bUnsatisfied |= sOutcome in ("FAIL", "REFUSED")
            bMissing |= sOutcome != "PASS" and sOutcome not in ("FAIL", "REFUSED")
    else:
        _fnRequire(dictFormal["dictResultPin"] is None and dictFormal["saOutcomePath"] == [],
                   "unrequired formal check must not imply a completed run")
    if sBarrier == "settlement-complete" and not bMissing and not bUnsatisfied:
        _fnVerifySettlementSuffix(dictController, dictCatalog, dictFact["dictSubject"], dictPins)
    sResult = "UNSATISFIED" if bUnsatisfied else "INDETERMINATE" if bMissing else "SATISFIED"
    _fnRequire(dictFact["sResult"] == sResult, "technical classification contradicts actual required outcomes")
    return dictFact


def _fnVerifySettlementSuffix(dictController, dictCatalog, dictSubject, dictPins):
    dictPromotion = _fdictDecode(_fbaReadPin(dictController, dictCatalog["dictPromotionPin"]))
    dictClosing = _fdictDecode(_fbaReadPin(dictController, dictPins["activation"]))
    _fnRequire(dictClosing.get("sState") == "ACTUAL_CLOSING_ACTIVATION_AND_RESTART_EVIDENCE"
               and dictClosing.get("dictControllerSources") == dictPromotion["dictSources"]
               and dictClosing.get("dictAdapterSources") == dictPromotion["dictAdapterSources"]
               and all(dictClosing.get(sKey) is True for sKey in (
                   "bActivationVerified", "bLostAckReconciliationVerified", "bOwnedBridgeRestartVerified")),
               "closing evidence is not applicable to this exact controller and adapters")
    _fnVerifyCiMatrix(dictController, dictSubject, dictPins["ci"])


def _fnVerifyCiMatrix(dictController, dictSubject, dictPin):
    dictCi = _fdictDecode(_fbaReadPin(dictController, dictPin))
    _fnRequire(set(dictCi) == {"sState", "sSourceSha256", "sGuideSha256", "sPublicCommitSha",
        "saRequiredCheckNames", "dictCheckPins"}
        and dictCi["sState"] == "ACTUAL_REQUIRED_CI_MATRIX_FOR_EXACT_PUBLIC_SUBJECT"
        and dictCi["sSourceSha256"] == dictSubject["sSourceSha256"]
        and dictCi["sGuideSha256"] == dictSubject["sGuideSha256"]
        and type(dictCi["sPublicCommitSha"]) is str and re.fullmatch(r"[0-9a-f]{40}", dictCi["sPublicCommitSha"])
        and type(dictCi["saRequiredCheckNames"]) is list and bool(dictCi["saRequiredCheckNames"])
        and len(set(dictCi["saRequiredCheckNames"])) == len(dictCi["saRequiredCheckNames"])
        and type(dictCi["dictCheckPins"]) is dict
        and set(dictCi["dictCheckPins"]) == set(dictCi["saRequiredCheckNames"]),
        "settlement CI matrix does not bind the exact public subject and required checks")
    for sName, dictPin in dictCi["dictCheckPins"].items():
        dictCheck = _fdictDecode(_fbaReadPin(dictController, dictPin))
        _fnRequire(dictCheck.get("name") == sName and dictCheck.get("head_sha") == dictCi["sPublicCommitSha"]
                   and dictCheck.get("conclusion") == "success", "required same-candidate CI is not actually successful")


def _fdictVerifyHistoricalEntry(dictController, dictRecord, dictCatalog, dictSubject, dictChair):
    _fnRequire(set(dictRecord) == {"dictFact", "dictOriginalRecord", "dictAdoptionPin", "dictCurrentMembershipPin"},
               "invalid historical document ENTRY provenance")
    dictFact = dictRecord["dictFact"]
    _fnRequire(campaignCoordinator._fbIsBarrier(dictFact)
               and dictFact["sAuthorityKind"] == "historical-document-entry"
               and dictFact["dictSigner"] == dictChair
               and dictRecord["dictCurrentMembershipPin"] == dictCatalog["dictMembershipPin"],
               "historical document ENTRY does not bind the actual current subject and chair")
    dictOriginal = _fdictVerifyCouncilBarrier(dictController, dictRecord["dictOriginalRecord"], dictCatalog, dictSubject, False)
    _fnRequire(dictOriginal == dictFact["dictOriginalFact"], "historical ENTRY rewrites its original accepted fact")
    dictCurrent = _fdictDecode(_fbaReadPin(dictController, dictCatalog["dictMembershipPin"]))
    dictOriginalPin = dictRecord["dictOriginalRecord"]["dictMembershipPin"]
    _fnRequire(dictCurrent.get("dictPreviousDecisionPin") == dictOriginalPin
               and dictFact["sOriginalMembershipSha256"] == dictOriginalPin["sSha256"]
               and dictFact["sCurrentMembershipDecisionSha256"] == dictCatalog["dictMembershipPin"]["sSha256"],
               "historical ENTRY is not the explicitly preserved predecessor roster")
    dictSubject = dictFact["dictSubject"]
    sAxis = "sPlanSha256" if dictFact["sBarrier"] == "strategy-accepted" else "sGuideSha256"
    _fnRequire(dictOriginal["dictSubject"][sAxis] == dictSubject[sAxis], "historical ENTRY changes the accepted document")
    dictAdoption = _fdictReadSignedPin(dictController, dictRecord["dictAdoptionPin"])
    _fnRequire(dictAdoption == {
        "sState": "CHAIR_ADOPTS_HISTORICAL_DOCUMENT_ENTRY_ONLY", "dictCoordinatorSubject": dictSubject,
        "dictOriginalRecord": dictRecord["dictOriginalRecord"],
        "dictCurrentMembershipPin": dictCatalog["dictMembershipPin"], "dictSigner": dictChair,
        "bFreshCouncilAcceptanceClaimed": False, "bReviewer2AssentClaimed": False}
        and dictFact["sAdoptionSha256"] == dictRecord["dictAdoptionPin"]["sSha256"],
        "historical ENTRY adoption relabels old reports or claims new assent")
    return dictFact


def _fnVerifyReviewSelection(dictController, dictSelection, dictChair):
    _fnRequire(campaignCoordinator._fbIsReviewSelection(dictSelection)
               and dictSelection["dictSigner"] == dictChair, "invalid review selection projection")
    dictExpected = {sKey: jsonValue for sKey, jsonValue in dictSelection.items() if sKey != "dictSelectionPin"}
    dictExpected.update(sState="CHAIR_SELECTS_REVIEW_CANDIDATE_NOT_ACCEPTANCE",
                        bAcceptanceClaimed=False, bRuntimeAuthorityChanged=False)
    _fnRequire(_fdictReadSignedPin(dictController, dictSelection["dictSelectionPin"]) == dictExpected,
               "review selection is not the actual signed immutable edge")
    _fbaReadPin(dictController, dictSelection["dictDocumentPin"])
    _fbaReadPin(dictController, dictSelection["dictProvenancePin"])


def _fnVerifyExecutionBinding(dictController, dictBinding, dictChair, bCurrent=False):
    _fnRequire(campaignCoordinator._fbIsExecutionBinding(dictBinding)
               and dictBinding["dictSigner"] == dictChair, "invalid execution-binding projection")
    dictRecord = _fdictReadSignedPin(dictController, dictBinding["dictBindingPin"])
    iObserved = dictRecord.get("iObservedAtEpoch")
    _fnRequire(type(iObserved) is int and 0 <= iObserved <= int(time.time()), "invalid actual execution observation time")
    dictProtectedPin = dictRecord.get("dictProtectedInstallationPin")
    dictIdentity = dictRecord.get("dictProtectedInstallationIdentity")
    _fnRequire(campaignCoordinator._fbIsPin(dictProtectedPin)
               and dictProtectedPin["sPath"] == dictController["sInstallationPath"]
               and dictProtectedPin["sSha256"] == dictBinding["dictInstallationPin"]["sSha256"]
               and dictProtectedPin["iBytes"] == dictBinding["dictInstallationPin"]["iBytes"]
               and dictProtectedPin["sPath"] != dictBinding["dictInstallationPin"]["sPath"],
               "retained installation evidence differs from the originally observed protected bytes")
    _fnRequire(type(dictIdentity) is dict and set(dictIdentity) == {
        "iDevice", "iInode", "iUid", "iGid", "iMode", "iLinks", "iBytes", "iMtimeNs", "iCtimeNs"}
        and all(type(iValue) is int and iValue >= 0 for iValue in dictIdentity.values())
        and stat.S_ISREG(dictIdentity["iMode"]) and dictIdentity["iLinks"] == 1
        and dictIdentity["iUid"] == (0 if dictController["sMode"] == "campaign" else os.getuid())
        and stat.S_IMODE(dictIdentity["iMode"]) == (0o440 if dictController["sMode"] == "campaign" else 0o600)
        and dictIdentity["iBytes"] == dictProtectedPin["iBytes"], "invalid original protected installation identity")
    dictExpected = {sKey: jsonValue for sKey, jsonValue in dictBinding.items() if sKey != "dictBindingPin"}
    dictExpected.update(sState="CHAIR_BINDS_ACTUAL_EXECUTION_CONTEXT", bNewAuthorityGranted=False,
        bCouncilVerdictClaimed=False, iObservedAtEpoch=iObserved,
        dictProtectedInstallationPin=dictProtectedPin, dictProtectedInstallationIdentity=dictIdentity)
    _fnRequire(dictRecord == dictExpected, "execution binding is not the actual signed immutable edge")
    _fnVerifyExecutionPins(dictController, dictBinding["dictToSubject"], dictBinding["dictInstallationPin"],
        dictBinding["dictContextPin"], dictBinding["dictRuntimePin"], iObserved)
    if bCurrent:
        dictInstallation, dictActualIdentity = _ftReadProtectedInstallation(dictController, dictProtectedPin)
        _fnRequire(dictActualIdentity == dictIdentity and dictInstallation["iLeaseDeadlineEpoch"] > int(time.time()),
                   "protected installation changed or its existing execution grant expired")


def _fnVerifyExecutionPins(dictController, dictSubject, dictInstallationPin, dictContextPin, dictRuntimePin, iObserved=0):
    _fnRequire(dictInstallationPin["sPath"] != dictController["sInstallationPath"]
               and dictInstallationPin["sSha256"] == dictSubject["sInstallationId"],
               "bound installation must have immutable retained evidence distinct from the live path")
    dictInstallation = _fdictReadSignedPin(dictController, dictInstallationPin)
    _fnRequire(type(dictInstallation.get("iLeaseDeadlineEpoch")) is int
               and dictInstallation["iLeaseDeadlineEpoch"] > iObserved
               and (dictController["sMode"] == "campaign"
                   or dictInstallation.get("sState") == "OWNED_FIXTURE_INSTALLATION_NOT_OPERATIONAL"),
               "original installation observation was outside its existing grant")
    dictContext = _fdictDecode(_fbaReadPin(dictController, dictContextPin))
    _fnRequire(dictContextPin["sSha256"] == dictSubject["sContextSha256"]
               and dictContext.get("sState") == "ACTUAL_CONTEXT_VERIFIED_BY_CHAIR_UNDER_ACCEPTED_GUIDE"
               and dictContext.get("sInstallationSha256") == dictSubject["sInstallationId"],
               "context belongs to another actual installation")
    if dictSubject["sRuntimeScopeSha256"] is not None:
        dictRuntime = _fdictDecode(_fbaReadPin(dictController, dictRuntimePin))
        _fnRequire(dictRuntimePin["sSha256"] == dictSubject["sRuntimeScopeSha256"]
                   and dictRuntime.get("sState") == "FROZEN_POST_W0_ACTUAL_RUNTIME_SCOPE"
                   and dictRuntime.get("sInstallationSha256") == dictSubject["sInstallationId"],
                   "runtime scope belongs to another actual installation")
    else:
        _fnRequire(dictRuntimePin is None, "unbound runtime cannot borrow a historical scope")


def _ftReadProtectedInstallation(dictController, dictPin):
    _fnRequire(dictPin["sPath"] == dictController["sInstallationPath"], "protected installation path differs")
    pathFile = _fpathConfine(dictController, dictPin["sPath"])
    recordBefore = pathFile.lstat()
    dictInstallation = _fdictDecode(_fbaReadPin(dictController, dictPin))
    recordAfter = pathFile.lstat()
    dictFields = {"iDevice": "st_dev", "iInode": "st_ino", "iUid": "st_uid", "iGid": "st_gid",
        "iMode": "st_mode", "iLinks": "st_nlink", "iBytes": "st_size", "iMtimeNs": "st_mtime_ns", "iCtimeNs": "st_ctime_ns"}
    dictIdentity = {sKey: getattr(recordBefore, sField) for sKey, sField in dictFields.items()}
    _fnRequire(all(getattr(recordBefore, sField) == getattr(recordAfter, sField) for sField in dictFields.values())
               and recordBefore.st_uid == (0 if dictController["sMode"] == "campaign" else os.getuid())
               and stat.S_IMODE(recordBefore.st_mode) == (0o440 if dictController["sMode"] == "campaign" else 0o600),
               "protected installation identity or ownership changed")
    return dictInstallation, dictIdentity


def _fnRequireCurrentExecution(dictController, dictState, iExpiresAt=None):
    dictCatalog = _fdictDecode(_fbaRead(dictController, dictController["sEvidencePath"]))
    if dictController["sMode"] == "owned-fixture" and "bOwnedFixtureOnly" not in dictCatalog:
        return
    baCurrent = _fbaRead(dictController, dictController["sInstallationPath"])
    dictPin = {"sPath": dictController["sInstallationPath"], "sSha256": _fsHash(baCurrent), "iBytes": len(baCurrent)}
    _fnRequire(dictPin["sSha256"] == dictState["dictSubject"]["sInstallationId"],
               "current installation changed; actual execution context must be rebound")
    dictInstallation, _ = _ftReadProtectedInstallation(dictController, dictPin)
    _fnRequire(type(dictInstallation.get("iLeaseDeadlineEpoch")) is int
               and int(time.time()) < dictInstallation["iLeaseDeadlineEpoch"]
               and (iExpiresAt is None or (type(iExpiresAt) is int
                   and int(time.time()) < iExpiresAt <= dictInstallation["iLeaseDeadlineEpoch"])),
               "Native action or lease exceeds the actual existing installation grant")


def _ftLoadCampaignBarriers(dictController, dictCatalog, dictState, baInitial, dictAdapters):
    setKeys = {"dictMembershipPin", "dictPromotionPin", "listBarriers", "saAdmissionRequestPins",
        "dictContextPin", "dictRuntimePin", "listHistoricalBarriers", "dictActivationPermitPin", "dictInstallationPin"}
    if dictController["sMode"] == "owned-fixture":
        setKeys.add("bOwnedFixtureOnly")
    _fnRequire(set(dictCatalog) == setKeys and (dictController["sMode"] == "campaign"
        or dictCatalog["bOwnedFixtureOnly"] is True), "invalid disjoint authority catalog")
    dictMembership = _fdictDecode(_fbaReadPin(dictController, dictCatalog["dictMembershipPin"]))
    _fdictReadReviewerMembership(dictMembership)
    _fnRequire(dictMembership.get("saActiveMembers") == dictState["saMembers"]
               and dictCatalog["dictMembershipPin"]["sSha256"] == dictState["dictSubject"]["sMembershipSha256"],
               "current membership differs from actual ruling")
    _fnVerifyPromotion(dictController, dictCatalog, baInitial, dictMembership, dictAdapters)
    dictSubject = dictState["dictSubject"]
    dictChair = {"sRole": "chair", "iUid": dictState["iChairUid"]}
    if dictSubject["sInstallationId"] is not None:
        _fnVerifyExecutionPins(dictController, dictSubject, dictCatalog["dictInstallationPin"],
            dictCatalog["dictContextPin"], dictCatalog["dictRuntimePin"])
    listFacts = []
    listHistorical = []
    for sName, listTarget in (("listBarriers", listFacts), ("listHistoricalBarriers", listHistorical)):
        _fnRequire(type(dictCatalog[sName]) is list and len(dictCatalog[sName]) <= 256,
                   "invalid bounded authority history")
        for dictRecord in dictCatalog[sName]:
            _fnRequire(type(dictRecord) is dict and type(dictRecord.get("dictFact")) is dict,
                       "authority provenance record is missing its typed fact")
            sKind = dictRecord["dictFact"].get("sAuthorityKind")
            if sKind == "chair-technical":
                dictFact = _fdictVerifyTechnicalBarrier(dictController, dictRecord, dictCatalog, dictChair)
            elif sKind == "historical-document-entry":
                if sName == "listBarriers":
                    _fnRequire(dictRecord["dictFact"]["dictSubject"] == dictSubject,
                               "current historical ENTRY adoption names another target subject")
                dictFact = _fdictVerifyHistoricalEntry(dictController, dictRecord, dictCatalog, dictSubject, dictChair)
            else:
                dictFact = _fdictVerifyCouncilBarrier(dictController, dictRecord, dictCatalog, dictSubject, sName == "listBarriers")
            listTarget.append(dictFact)
    dictState["saAdmissionRequestSha256"] = [_fsHash(_fbaReadPin(dictController, dictPin))
        for dictPin in dictCatalog["saAdmissionRequestPins"]]
    dictState["dictBarrierSubjects"] = {dictFact["sBarrier"]: deepcopy(dictFact["dictSubject"]) for dictFact in listFacts}
    dictState["dictActivationPermit"] = _fdictReadActivationPermit(dictController, dictCatalog, dictState, dictMembership)
    return listFacts, listHistorical


def _fdictReadActivationPermit(dictController, dictCatalog, dictState, dictMembership):
    dictPin = dictCatalog["dictActivationPermitPin"]
    if dictPin is None:
        return None
    dictPermit = _fdictReadSignedPin(dictController, dictPin)
    bCampaign = dictController["sMode"] == "campaign"
    _fnRequire(set(dictPermit) == {"sState", "sPermitId", "dictSubject", "dictQualityExitFact",
        "dictPromotionPin", "dictScopePin", "dictInstructionRequestPin", "dictTaskRequestPin",
        "dictNativeCapsulePin", "dictSigner"}
        and dictPermit["sState"] == ("CHAIR_ISSUED_BOUNDED_ACTIVATION_PERMIT" if bCampaign
            else "OWNED_FIXTURE_ACTIVATION_PERMIT_NOT_OPERATIONAL")
        and dictPermit["dictSigner"] == {"sRole": "chair", "iUid": dictState["iChairUid"]}
        and dictPermit["dictPromotionPin"] == dictCatalog["dictPromotionPin"], "invalid bounded activation permit record")
    dictPromotion = _fdictDecode(_fbaReadPin(dictController, dictCatalog["dictPromotionPin"]))
    _fnRequire(dictPermit["dictScopePin"] == dictPromotion["dictActivationScopePin"],
               "activation scope was not part of exact-source promotion review")
    dictScope = _fdictDecode(_fbaReadPin(dictController, dictPermit["dictScopePin"]))
    _fnRequire(set(dictScope) == {"sState", "dictSubject", "sNativeRoleId", "saNativeArgv", "dictNativeSourcePins",
        "sInstructionType", "saInstructionTargetRoles", "iMaximumNativeTasks", "iMaximumInstructions"}
        and dictScope["sState"] == ("ACCEPTED_BOUNDED_CLOSING_ACTIVATION_SCOPE" if bCampaign else "OWNED_FIXTURE_CLOSING_ACTIVATION_SCOPE")
        and dictScope["dictSubject"] == dictPermit["dictQualityExitFact"]["dictSubject"]
        and dictScope["sInstructionType"] == "receipt-only"
        and dictScope["iMaximumNativeTasks"] == 1 and type(dictScope["iMaximumNativeTasks"]) is int
        and dictScope["iMaximumInstructions"] == 1 and type(dictScope["iMaximumInstructions"]) is int
        and type(dictScope["saInstructionTargetRoles"]) is list and bool(dictScope["saInstructionTargetRoles"])
        and len(set(dictScope["saInstructionTargetRoles"])) == len(dictScope["saInstructionTargetRoles"])
        and set(dictScope["saInstructionTargetRoles"]) <= set(_fdictReadReviewerMembership(dictMembership)),
        "activation scope differs from the genuinely accepted current quality subject")
    dictProjection = {sKey: deepcopy(dictPermit[sKey]) for sKey in ("sPermitId", "dictSubject", "dictQualityExitFact")}
    dictProjection.update(sPromotionSha256=dictPermit["dictPromotionPin"]["sSha256"],
        sScopeSha256=dictPermit["dictScopePin"]["sSha256"], dictPermitPin=deepcopy(dictPin),
        sInstructionRequestSha256=dictPermit["dictInstructionRequestPin"]["sSha256"],
        sTaskRequestSha256=dictPermit["dictTaskRequestPin"]["sSha256"])
    _fnRequire(campaignCoordinator._fbIsActivationPermit(dictProjection)
               and campaignCoordinator._fbHasBarrierAuthority(dictState, dictProjection["dictQualityExitFact"])
               and dictProjection["dictSubject"] == dictState["dictSubject"]
               and any(dictEdge["sTransitionKind"] == "phase-advance"
                   and dictEdge["dictExitBarrierFact"] == dictProjection["dictQualityExitFact"]
                   and dictEdge["dictToSubject"] == dictState["dictSubject"]
                   for dictEdge in dictState["listSubjectTransitions"]),
               "permit has no genuine current-member quality exit and settlement edge")
    dictRequests = {}
    for sKind, sKey in (("instruction", "dictInstructionRequestPin"), ("task", "dictTaskRequestPin")):
        dictPayload = _fdictDecode(_fbaReadPin(dictController, dictPermit[sKey]))
        _fnRequire(dictPayload.get("sKind") == sKind and dictPayload.get("sTaskClass") == "activation"
                   and dictPayload.get("sActivationPermitId") == dictPermit["sPermitId"],
                   "activation request is not the exact permitted kind and one-shot identity")
        dictRequests[sKind] = dictPayload["dictPayload"]
    if not bCampaign:
        _fnRequire(dictScope["sNativeRoleId"] == "owned-counter" and dictScope["saNativeArgv"] == []
                   and dictScope["dictNativeSourcePins"] == {} and dictPermit["dictNativeCapsulePin"] is None
                   and all(dictPayload == {"sFixtureAction": "increment-counter"} for dictPayload in dictRequests.values()),
                   "owned activation can perform only its fixed harmless counter action")
        return dictProjection
    dictInstruction = dictRequests["instruction"].get("dictInstruction", {})
    _fnRequire(set(dictRequests["instruction"]) == {"dictInstruction"}
               and dictInstruction.get("sInstructionType") == "receipt-only"
               and dictInstruction.get("saTargetRoles") == dictScope["saInstructionTargetRoles"],
               "activation instruction is not the accepted receipt-only request")
    dictNativeRequest = dictRequests["task"].get("dictNativeRequest", {})
    dictCapsule = _fdictDecode(_fbaReadPin(dictController, dictPermit["dictNativeCapsulePin"]))
    _fnRequire(set(dictRequests["task"]) == {"dictPublicationInputPin", "dictNativeRequest"}
               and dictScope["sNativeRoleId"] in ("identity-admission-001", "post-w0-admission-001")
               and dictNativeRequest.get("sRoleId") == dictScope["sNativeRoleId"] == dictCapsule.get("sRoleId")
               and dictNativeRequest.get("sRoleSha256") == dictPermit["dictNativeCapsulePin"]["sSha256"]
               and dictCapsule.get("listArgv") == dictScope["saNativeArgv"]
               and type(dictScope["saNativeArgv"]) is list and bool(dictScope["saNativeArgv"])
               and type(dictScope["dictNativeSourcePins"]) is dict and bool(dictScope["dictNativeSourcePins"])
               and type(dictCapsule.get("listInputs")) is list, "activation task is not the fixed accepted harmless Native payload")
    for dictSourcePin in dictScope["dictNativeSourcePins"].values():
        _fbaReadPin(dictController, dictSourcePin)
        _fnRequire(any(all(dictInput.get(sKey) == dictSourcePin[sKey] for sKey in ("sPath", "sSha256", "iBytes"))
                       for dictInput in dictCapsule["listInputs"]), "accepted activation source is absent from the protected capsule")
    return dictProjection


def _fnVerifyHistoricalActivation(dictController, dictState, dictRequest, baInitial, dictAdapters, dictHint=None):
    dictCatalog = _fdictDecode(_fbaRead(dictController, dictController["sEvidencePath"]))
    if dictController["sMode"] == "owned-fixture" and "bOwnedFixtureOnly" not in dictCatalog:
        _fnRequire(dictState["dictActivationPermit"] == dictCatalog["dictActivationPermit"]
                   and campaignCoordinator._fdictCheckActivationAuthority(dictState, dictRequest)["sDecision"] == "ALLOW",
                   "fixed fixture activation differs from its immutable initial permit")
        return
    dictProjection = dictState["dictActivationPermit"] if dictState["dictActivationPermit"] is not None else dictHint
    _fnRequire(campaignCoordinator._fbIsActivationPermit(dictProjection), "historical activation has no exact permit pin")
    dictState = deepcopy(dictState)
    dictState["dictActivationPermit"] = dictProjection
    dictRecord = _fdictReadSignedPin(dictController, dictProjection["dictPermitPin"])
    dictCatalog["dictActivationPermitPin"] = dictProjection["dictPermitPin"]
    dictCatalog["dictPromotionPin"] = dictRecord["dictPromotionPin"]
    dictMembership = _fdictDecode(_fbaReadPin(dictController, dictCatalog["dictMembershipPin"]))
    _fnVerifyPromotion(dictController, dictCatalog, baInitial, dictMembership, dictAdapters)
    _fnRequire(_fdictReadActivationPermit(dictController, dictCatalog, dictState, dictMembership) == dictProjection,
               "historical activation projection differs from its genuine reviewed permit")
    dictDecision = campaignCoordinator._fdictCheckActivationAuthority(dictState, dictRequest)
    _fnRequire(dictDecision["sDecision"] == "ALLOW", "historical activation violates its exact one-shot scope")


def _fnRequireCommittedSubjectLineage(dictController, dictPrevious, dictData, baInitial, dictAdapters):
    dictProposal = dictData["dictProposal"]
    dictNext = dictData["dictNextState"]
    _fnRequire(campaignCoordinator._fbIsState(dictNext)
               and campaignCoordinator._fbIsProposal(dictProposal)
               and dictProposal["dictSubject"] == dictPrevious["dictSubject"],
               "invalid committed coordinator state or proposal")
    sAction = dictProposal["sAction"]
    if sAction in ("observe", "record-receipt", "acknowledge", "reconcile"):
        dictRequest = dictProposal["dictRequest"]
        _fnRequire(dictPrevious["dictEffects"].get(dictRequest["sEffectId"], {}).get("dictRequest") == dictRequest,
                   "reconciliation has no exact previously persisted request")
    if (dictProposal.get("dictRequest", {}).get("sTaskClass") == "activation"
            and sAction in ("acquire-lease", "persist-intent", "publish")):
        _fnVerifyHistoricalActivation(dictController, dictPrevious, dictProposal["dictRequest"], baInitial, dictAdapters,
                                     dictNext["dictActivationPermit"])
    listBefore = dictPrevious["listSubjectTransitions"]
    listAfter = dictNext["listSubjectTransitions"]
    dictForReplay = deepcopy(dictPrevious)
    if sAction in ("advance-phase", "select-review-subject", "bind-execution-context"):
        _fnRequire(len(listAfter) == len(listBefore) + 1 and listAfter[:-1] == listBefore
                   and all(dictEffect["sStage"] in campaignCoordinator.SET_TERMINAL_STAGES
                           for dictEffect in dictPrevious["dictEffects"].values()),
                   "subject lineage was replaced or prior effects remain unsettled")
        dictEdge = listAfter[-1]
        _fnRequire(campaignCoordinator._fbIsSubjectTransition(dictEdge)
                   and dictEdge["dictFromSubject"] == dictPrevious["dictSubject"]
                   and dictEdge["dictToSubject"] == dictNext["dictSubject"], "committed edge differs from its full subjects")
        if sAction == "advance-phase":
            _fnRequire(dictEdge["sTransitionKind"] == "phase-advance"
                       and dictProposal["sNextPhase"] == dictNext["dictSubject"]["sPhase"], "phase edge differs from proposal")
            dictForReplay["listBarrierFacts"] = [dictEdge["dictExitBarrierFact"]]
        elif sAction == "select-review-subject":
            _fnRequire(dictEdge["sTransitionKind"] == "review-selection"
                       and dictEdge["dictSelection"] == dictProposal["dictSelection"], "selection edge differs from proposal")
            _fnVerifyReviewSelection(dictController, dictEdge["dictSelection"], {"sRole": "chair", "iUid": dictPrevious["iChairUid"]})
        else:
            _fnRequire(dictEdge["sTransitionKind"] == "execution-binding"
                       and dictEdge["dictBinding"] == dictProposal["dictBinding"], "execution edge differs from proposal")
            _fnVerifyExecutionBinding(dictController, dictEdge["dictBinding"], {"sRole": "chair", "iUid": dictPrevious["iChairUid"]})
    else:
        _fnRequire(dictNext["dictSubject"] == dictPrevious["dictSubject"] and listAfter == listBefore,
                   "non-phase transition rewrote phase authority")
    dictExpected = campaignCoordinator._fdictProposeTransition(dictForReplay, dictProposal,
        campaignCoordinator._fdictMakeDecision("ALLOW", "REPLAY"))["dictNextState"]
    if sAction == "publish" and dictNext["dictEffects"][dictProposal["dictRequest"]["sEffectId"]]["sStage"] == "INDETERMINATE":
        dictExpected["dictEffects"][dictProposal["dictRequest"]["sEffectId"]]["sStage"] = "INDETERMINATE"
    setObservedFields = {"iRevision", "sSnapshotSha256", "iNow", "listBarrierFacts", "dictBarrierSubjects", "dictEvidence", "dictActivationPermit", "saAdmissionRequestSha256"}
    _fnRequire(all(dictNext[sKey] == dictExpected[sKey] for sKey in dictNext if sKey not in setObservedFields),
               "committed state contains changes not derived from its exact durable proposal")


def _fdictReadHistoricalPrefix(dictController, dictSnapshot, dictInitial):
    iSequence = dictInitial["iRevision"]
    if iSequence == 0:
        return None
    baJournal = _fbaRead(dictController, dictController["sJournalPath"])
    _fnRequire(len(baJournal) == dictSnapshot["iBytes"]
        and _fsHash(baJournal) == dictSnapshot["sJournalSha256"],
        "historical prefix must come from the actual held canonical snapshot")
    listLines = baJournal.splitlines(keepends=True)
    _fnRequire(len(listLines) == len(dictSnapshot["listEvents"])
        and all(baLine.endswith(b"\n") for baLine in listLines),
        "historical canonical prefix has an incomplete line")
    iLines = sum(dictEvent["iSequence"] <= iSequence for dictEvent in dictSnapshot["listEvents"])
    return {"iSequence": iSequence, "sSha256": dictInitial["sSnapshotSha256"],
            "baPrefix": b"".join(listLines[:iLines])}


def _fdictReconstructState(dictController, dictSnapshot, dictAdapters=None):
    baInitial = _fbaRead(dictController, dictController["sStatePath"])
    dictState = _fdictDecode(baInitial)
    _fnRequire(campaignCoordinator._fbIsState(dictState) and dictState["listSubjectTransitions"] == []
               and os.getuid() == os.geteuid() == dictState["iChairUid"]
               and (dictController["sMode"] != "campaign" or dictState["iChairUid"] == 501),
               "initial schema3 state or actual disjoint chair identity is invalid")
    dictState["saAdmissionRequestSha256"] = []
    for dictEvent in dictSnapshot["listEvents"]:
        sKind = dictEvent.get("sEventKind")
        if sKind == "coordinator-transition":
            dictData = dictEvent["dictData"]
            _fnRequire(set(dictData) == {"dictProposal", "dictNextState", "sDecision", "sReason"}
                       and dictData["sDecision"] == "ALLOW", "invalid committed coordinator transition")
            _fnRequireCommittedSubjectLineage(dictController, dictState, dictData, baInitial, dictAdapters)
            dictState = deepcopy(dictData["dictNextState"])
            dictState["saAdmissionRequestSha256"] = []
        elif sKind == "coordinator-dispatch-intent":
            dictData = dictEvent["dictData"]
            _fnRequire(set(dictData) == {"dictProposal", "dictProposedNextState"}
                       and dictData["dictProposal"].get("sAction") == "publish", "invalid dispatch intent")
            dictRequest = dictData["dictProposal"]["dictRequest"]
            _fnRequire(dictState["dictEffects"].get(dictRequest["sEffectId"]) == {
                "dictRequest": dictRequest, "sStage": "INTENT"}, "dispatch intent has no exact original persisted intent")
            _fnRequireCommittedSubjectLineage(dictController, dictState, {
                "dictProposal": dictData["dictProposal"], "dictNextState": dictData["dictProposedNextState"]}, baInitial, dictAdapters)
            _fdictReadImmutableRequest(dictController, dictRequest)
            dictState["dictEffects"][dictRequest["sEffectId"]] = {"dictRequest": dictRequest, "sStage": "INDETERMINATE"}
    dictCatalog = _fdictDecode(_fbaRead(dictController, dictController["sEvidencePath"]))
    if dictController["sMode"] == "owned-fixture" and "bOwnedFixtureOnly" not in dictCatalog:
        _fnRequire(set(dictCatalog) == {"listBarrierFacts", "dictBarrierSubjects", "saAdmissionRequestSha256", "dictActivationPermit"},
                   "invalid fixed synthetic fixture catalog")
        dictInitial = _fdictDecode(baInitial)
        _fnRequire(all(dictCatalog[sKey] == dictInitial[sKey] for sKey in dictCatalog),
                   "fixed fixture catalog differs from initial authority")
        dictState.update(deepcopy(dictCatalog))
        listHistoricalFacts = []
    else:
        dictState["listBarrierFacts"], listHistoricalFacts = _ftLoadCampaignBarriers(
            dictController, dictCatalog, dictState, baInitial, dictAdapters)
    listVerifiedFacts = []
    for dictFact in dictState["listBarrierFacts"] + listHistoricalFacts:
        if dictFact not in listVerifiedFacts:
            listVerifiedFacts.append(dictFact)
    _fnRequire(all(dictEdge["dictExitBarrierFact"] in listVerifiedFacts
        for dictEdge in dictState["listSubjectTransitions"] if dictEdge["sTransitionKind"] == "phase-advance"),
        "committed phase exit has no immutable genuine authority provenance")
    for iEdge, dictEdge in enumerate(dictState["listSubjectTransitions"]):
        if dictEdge["sTransitionKind"] != "phase-advance":
            continue
        dictReplay = deepcopy(dictState)
        dictReplay["dictSubject"] = deepcopy(dictEdge["dictFromSubject"])
        dictReplay["listSubjectTransitions"] = deepcopy(dictState["listSubjectTransitions"][:iEdge])
        sEntry = campaignCoordinator.DICT_PHASE_BARRIERS[dictReplay["dictSubject"]["sPhase"]]
        listEntry = [dictFact for dictFact in listVerifiedFacts if dictFact["sBarrier"] == sEntry
                     and campaignCoordinator._fbHasPhaseAuthority(dictReplay, dictFact)]
        listExact = [dictFact for dictFact in listEntry if dictFact["dictSubject"] == dictReplay["dictSubject"]]
        dictReplay["listBarrierFacts"] = listExact if listExact else listEntry
        dictReplay["dictBarrierSubjects"] = {dictFact["sBarrier"]: dictFact["dictSubject"]
                                             for dictFact in dictReplay["listBarrierFacts"]}
        _fnRequire(campaignCoordinator._fdictCheckBarrier(dictReplay, sEntry)["sDecision"] == "ALLOW",
                   "committed phase has no genuine applicable ENTRY provenance")
    dictState["iRevision"] = dictSnapshot["iSequence"]
    dictState["sSnapshotSha256"] = dictSnapshot["sJournalSha256"]
    dictState["iNow"] = int(time.time())
    dictState["dictEvidence"] = {}
    try:
        dictHistoricalPrefix = _fdictReadHistoricalPrefix(dictController, dictSnapshot, _fdictDecode(baInitial))
        campaignJournalWriter.flistProjectVisibleInstructions(dictSnapshot["listEvents"], dictHistoricalPrefix)
    except (ValueError, KeyError, TypeError):
        dictState["sIntegrity"] = "MALFORMED"
    return dictState


def _fnRequireInstructionRouting(dictController, dictRequest, dictInstruction):
    _fnRequire(dictInstruction.get("sInstructionId") == dictRequest["sIdentity"],
               "instruction identity differs from immutable request")
    dictCatalog = _fdictDecode(_fbaRead(dictController, dictController["sEvidencePath"]))
    dictMembership = _fdictDecode(_fbaReadPin(dictController, dictCatalog["dictMembershipPin"]))
    dictReviewers = _fdictReadReviewerMembership(dictMembership)
    sReviewer = dictRequest["sWorkerId"]
    _fnRequire(sReviewer in dictReviewers, "instruction worker is not an actual reviewer")
    dictReviewer = dictReviewers[sReviewer]
    _fnRequire(dictInstruction.get("sMembershipDecisionSha256") == dictCatalog["dictMembershipPin"]["sSha256"]
               and dictInstruction.get("saTargetRoles") == [sReviewer]
               and set(dictInstruction.get("dictAssignments", {})) == {sReviewer},
               "instruction is not addressed under actual current membership")
    dictAssignment = dictInstruction["dictAssignments"][sReviewer]
    _fnRequire(dictAssignment.get("sExpectedConversationId") == dictReviewer["sConversationId"]
               and _fsHash(_fbaRead(dictController, dictAssignment["sPacketPath"]))
                   == dictAssignment.get("sPacketDigest"), "instruction actual packet/recipient differs")
    _fpathConfine(dictController, dictAssignment["sOutputPath"])


def _fdictReadImmutableRequest(dictController, dictRequest):
    sEffectId = dictRequest.get("sEffectId")
    _fnRequire(type(sEffectId) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,255}", sEffectId),
               "effect ID is not a safe filename component")
    pathRequest = Path(dictController["sRequestRoot"]) / (sEffectId + ".json")
    baRequest = _fbaRead(dictController, str(pathRequest))
    _fnRequire(_fsHash(baRequest) == dictRequest.get("sRequestSha256"), "immutable request digest differs")
    dictPayload = _fdictDecode(baRequest)
    setPayloadKeys = {"sKind", "sIdentity", "sWorkerId", "sTaskClass", "iLeaseGeneration", "dictPayload"}
    if dictRequest.get("sTaskClass") == "activation":
        setPayloadKeys.add("sActivationPermitId")
    _fnRequire(set(dictPayload) == setPayloadKeys
        and all(dictPayload[sKey] == dictRequest.get(sKey) for sKey in dictPayload if sKey != "dictPayload")
        and type(dictPayload["dictPayload"]) is dict, "immutable request metadata differs")
    if dictController["sMode"] == "owned-fixture":
        _fnRequire(dictPayload["dictPayload"] == {"sFixtureAction": "increment-counter"},
                   "fixture payload is not the fixed harmless action")
    elif dictRequest["sKind"] == "instruction":
        _fnRequire(set(dictPayload["dictPayload"]) == {"dictInstruction"}, "unexpected campaign instruction payload")
        _fnRequireInstructionRouting(dictController, dictRequest, dictPayload["dictPayload"]["dictInstruction"])
    else:
        _fnRequire(set(dictPayload["dictPayload"]) == {"dictPublicationInputPin", "dictNativeRequest"},
                   "unexpected campaign task payload")
        dictTaskInput = _fdictDecode(_fbaReadPin(dictController,
            dictPayload["dictPayload"]["dictPublicationInputPin"]))
        dictNativeRequest = dictPayload["dictPayload"]["dictNativeRequest"]
        _fnRequire(type(dictNativeRequest) is dict and set(dictNativeRequest) == {
            "iSequence", "sTaskId", "sNonce", "sRoleId", "sRoleSha256", "sRegistrySha256"}
            and type(dictNativeRequest["iSequence"]) is int and dictNativeRequest["iSequence"] > 0
            and dictNativeRequest["sTaskId"] == dictRequest["sIdentity"]
            and re.fullmatch(r"[0-9a-f]{32}", dictNativeRequest["sNonce"]),
            "actual Native immutable request is malformed or belongs to another task")
        if dictRequest["sTaskClass"] in ("admission", "activation"):
            _fnRequire(dictNativeRequest["sRoleId"] in ("identity-admission-001", "post-w0-admission-001"),
                       "admission task is not a Guide-selected harmless role")
        else:
            _fnRequire(dictNativeRequest["sRoleId"] == "post-w0-validation-001",
                       "application task is not the reviewed application role")
        _fnRequire(dictTaskInput.get("sRoleId") == dictNativeRequest["sRoleId"],
                   "fixed publisher input selects a different role")
    return dictPayload


def _fdictVerifyOwnedEvidence(dictController, dictRequest):
    sEffectId = dictRequest["sEffectId"]
    dictEvidence = {"sRequestSha256": dictRequest["sRequestSha256"], "sOutcome": "absent",
        "sReceiptSha256": "", "sReceiptRequestSha256": "", "sAcknowledgementSha256": "",
        "sAcknowledgementRequestSha256": ""}
    pathStem = Path(dictController["sEffectRoot"]) / sEffectId
    try:
        baEffect = _fbaRead(dictController, str(pathStem) + ".effect.json")
    except FileNotFoundError:
        _fnRequire(not os.path.lexists(str(pathStem) + ".receipt.json")
                   and not os.path.lexists(str(pathStem) + ".ack.json"), "orphan receipt or ACK")
        return dictEvidence
    dictEffect = _fdictDecode(baEffect)
    _fnRequire(dictEffect == {"sState": "OWNED_EFFECT", "sEffectId": sEffectId,
        "sRequestSha256": dictRequest["sRequestSha256"]}, "owned effect identity differs")
    dictEvidence["sOutcome"] = "present"
    try:
        baReceipt = _fbaRead(dictController, str(pathStem) + ".receipt.json")
    except FileNotFoundError:
        return dictEvidence
    dictReceipt = _fdictDecode(baReceipt)
    _fnRequire(dictReceipt == {"sState": "OWNED_RECEIPT", "sEffectId": sEffectId,
        "sRequestSha256": dictRequest["sRequestSha256"], "sEffectSha256": _fsHash(baEffect)},
        "owned receipt does not bind actual effect")
    dictEvidence.update(sReceiptSha256=_fsHash(baReceipt),
                        sReceiptRequestSha256=dictRequest["sRequestSha256"])
    try:
        baAcknowledgement = _fbaRead(dictController, str(pathStem) + ".ack.json")
    except FileNotFoundError:
        return dictEvidence
    _fnRequire(_fdictDecode(baAcknowledgement) == {"sState": "OWNED_ACK", "sEffectId": sEffectId,
        "sRequestSha256": dictRequest["sRequestSha256"], "sReceiptSha256": _fsHash(baReceipt)},
        "owned ACK does not bind actual receipt")
    dictEvidence.update(sAcknowledgementSha256=_fsHash(baAcknowledgement),
                        sAcknowledgementRequestSha256=dictRequest["sRequestSha256"])
    return dictEvidence



def _fdictVerifyCampaignEvidence(dictController, dictRequest):
    """Verify actual canonical/request/capture/ACK bytes, then project six fields."""
    dictPayload = _fdictReadImmutableRequest(dictController, dictRequest)["dictPayload"]
    sEffectId = dictRequest["sEffectId"]
    dictEvidence = {"sRequestSha256": dictRequest["sRequestSha256"], "sOutcome": "unknown",
        "sReceiptSha256": "", "sReceiptRequestSha256": "", "sAcknowledgementSha256": "",
        "sAcknowledgementRequestSha256": ""}
    pathObservation = Path(dictController["sEffectRoot"]) / (sEffectId + ".observation.json")
    try:
        dictPins = _fdictDecode(_fbaRead(dictController, str(pathObservation)))
    except FileNotFoundError:
        # Only the fixed observer can positively report actual absence. Missing
        # reconciliation DATA is not absence and never grants publication.
        return dictEvidence
    _fnRequire(set(dictPins) == {"dictEffectPin", "dictReceiptPin", "dictCapturePin",
        "dictFailurePin", "dictAcknowledgementPin", "dictNextRequestPin"},
        "campaign observation manifest is not closed")
    if dictPins["dictEffectPin"] is None:
        _fnRequire(all(dictPin is None for dictPin in dictPins.values()), "orphan campaign receipt or ACK")
        if dictRequest["sKind"] == "instruction":
            pathJournal = _fpathConfine(dictController, dictController["sJournalPath"])
            listEvents = [_fdictDecode(baLine) for baLine in _fbaRead(dictController, str(pathJournal)).splitlines()]
            _fnRequire(not any(dictEvent.get("dictInstruction", {}).get("sInstructionId")
                == dictRequest["sIdentity"] for dictEvent in listEvents), "claimed instruction absence is false")
        else:
            pathRequest = Path(dictController["sRequestRoot"]) / (
                "request-" + str(dictPayload["dictNativeRequest"]["iSequence"]).zfill(12) + ".json")
            _fpathConfine(dictController, str(pathRequest))
            _fnRequire(not os.path.lexists(pathRequest), "claimed Native request absence is false")
        dictEvidence["sOutcome"] = "absent"
        return dictEvidence
    baEffect = _fbaReadPin(dictController, dictPins["dictEffectPin"])
    dictEffect = _fdictDecode(baEffect)
    dictEvidence["sOutcome"] = "present"
    if dictRequest["sKind"] == "instruction":
        listEvents = [_fdictDecode(baLine) for baLine in _fbaRead(
            dictController, dictController["sJournalPath"]).splitlines()]
        _fnRequire(dictEffect in listEvents and dictEffect.get("sActorId") == "chair"
                   and dictEffect.get("sEventKind") == "council-instruction-published"
                   and dictEffect.get("dictInstruction", {}).get("sInstructionId") == dictRequest["sIdentity"]
                   and dictEffect["dictInstruction"] == campaignJournalWriter.fdictPrepareInstruction(
                       dictPayload["dictInstruction"], [dictEvent for dictEvent in listEvents
                           if dictEvent["iSequence"] < dictEffect["iSequence"]]),
                   "actual canonical instruction is not the immutable requested instruction")
    else:
        _fnRequire(dictEffect == dictPayload["dictNativeRequest"],
                   "actual published Native request differs from immutable proposed request")
    if dictPins["dictReceiptPin"] is None:
        _fnRequire(dictPins["dictAcknowledgementPin"] is None, "ACK exists without actual receipt")
        return dictEvidence
    baReceipt = _fbaReadPin(dictController, dictPins["dictReceiptPin"])
    dictReceipt = _fdictDecode(baReceipt)
    if dictRequest["sKind"] == "instruction":
        dictInstruction = dictEffect["dictInstruction"]
        dictAssignments = dictInstruction["dictAssignments"]
        _fnRequire(len(dictAssignments) == 1, "instruction receipt target is ambiguous")
        sRole = next(iter(dictAssignments))
        dictAssignment = dictAssignments[sRole]
        _fnRequire(dictReceipt.get("sState") == "completed"
                   and dictReceipt.get("sRole") == sRole
                   and dictReceipt.get("sConversationId") == dictAssignment["sExpectedConversationId"]
                   and dictReceipt.get("sInstructionId") == dictInstruction["sInstructionId"]
                   and dictReceipt.get("iSequence") == dictEffect["iSequence"]
                   and dictReceipt.get("sInstructionDigest") == dictInstruction["sInstructionDigest"]
                   and dictReceipt.get("sOutputPath") == dictAssignment["sOutputPath"]
                   and dictReceipt.get("sOutputDigest") == _fsHash(_fbaRead(
                       dictController, dictAssignment["sOutputPath"])),
                   "original addressed instruction receipt does not bind its actual output")
    else:
        _fnRequire(dictReceipt.get("dictRequest") == dictEffect, "task receipt binds another Native request")
        _fnRequire(dictPins["dictCapturePin"] is not None, "task receipt has no actual capture")
        baCapture = _fbaReadPin(dictController, dictPins["dictCapturePin"])
        dictCapture = _fdictDecode(baCapture)
        _fnRequire(type(dictCapture.get("iExitCode")) is int
                   and all(dictCapture.get(sKey) is True for sKey in (
                       "bLeaderReaped", "bPreReapSettled", "bGroupSettled", "bStreamsDrained"))
                   and dictCapture.get("bTimedOut") is False and dictCapture.get("bOutputExceeded") is False
                   and dictCapture.get("sFailure") == ""
                   and dictCapture.get("saCleanupFailures", []) == []
                   and dictCapture.get("saEvidenceWriteFailures") == []
                   and dictCapture.get("iDiscardedObservedBytes") == 0,
                   "actual task capture is not known settled with intact streams")
        if dictPins["dictFailurePin"] is None:
            _fnRequire(dictReceipt.get("sState") == "LOCAL_CAPTURE_FINISHED_REQUIRES_CHAIR_ACTUAL_EVIDENCE_REVIEW"
                       and dictCapture["iExitCode"] == 0 and dictCapture.get("bPassed") is True,
                       "successful task receipt has no matching passing capture")
        else:
            _fnRequire(_fbaReadPin(dictController, dictPins["dictFailurePin"]) == baReceipt
                       and dictReceipt.get("sState") == "SETTLED_TASK_FAILED_AWAITING_CHAIR_ACKNOWLEDGEMENT"
                       and dictReceipt.get("bCleanupAndSettlementComplete") is True
                       and dictReceipt.get("bFailureAcceptedAsSuccess") is False
                       and dictReceipt.get("sCaptureRecordSha256") == _fsHash(baCapture)
                       and dictReceipt.get("iExitCode") == dictCapture["iExitCode"] != 0
                       and dictCapture.get("bPassed") is False, "failed receipt/capture correspondence differs")
    dictEvidence.update(sReceiptSha256=_fsHash(baReceipt), sReceiptRequestSha256=dictRequest["sRequestSha256"])
    if dictPins["dictAcknowledgementPin"] is None:
        return dictEvidence
    baAcknowledgement = _fbaReadPin(dictController, dictPins["dictAcknowledgementPin"])
    dictAcknowledgement = _fdictDecode(baAcknowledgement)
    if dictRequest["sKind"] == "task" and dictPins["dictFailurePin"] is not None:
        _fnRequire(set(dictAcknowledgement) == {"sState", "sRunNonce", "iFailedSequence", "sFailedTaskNonce",
            "sFailureRecordSha256", "sCaptureRecordSha256", "iNextSequence", "sNextRequestSha256", "sNextNonce"}
            and dictAcknowledgement["sState"] == "CHAIR_ACKNOWLEDGES_SETTLED_TASK_FAILURE"
            and dictAcknowledgement["sRunNonce"] == dictReceipt.get("sRunNonce")
            and dictAcknowledgement["iFailedSequence"] == dictEffect["iSequence"]
            and dictAcknowledgement["sFailedTaskNonce"] == dictEffect["sNonce"]
            and dictAcknowledgement["sFailureRecordSha256"] == _fsHash(baReceipt)
            and dictAcknowledgement["sCaptureRecordSha256"] == _fsHash(baCapture)
            and dictPins["dictNextRequestPin"] is not None, "failure ACK is not exact or has no next request")
        baNextRequest = _fbaReadPin(dictController, dictPins["dictNextRequestPin"])
        dictNextRequest = _fdictDecode(baNextRequest)
        _fnRequire(type(dictNextRequest.get("iSequence")) is int
                   and dictNextRequest["iSequence"] == dictEffect["iSequence"] + 1
                       == dictAcknowledgement["iNextSequence"]
                   and dictNextRequest.get("sNonce") == dictAcknowledgement["sNextNonce"]
                   and re.fullmatch(r"[0-9a-f]{32}", dictAcknowledgement["sNextNonce"])
                   and dictAcknowledgement["sNextNonce"] != dictEffect["sNonce"]
                   and _fsHash(baNextRequest) == dictAcknowledgement["sNextRequestSha256"],
                   "failure ACK does not bind actual next immutable request and nonce")
    else:
        _fnRequire(dictAcknowledgement == {"sState": "CHAIR_OBSERVED_EXACT_EFFECT_RECEIPT",
            "sEffectId": sEffectId, "sRequestSha256": dictRequest["sRequestSha256"],
            "sReceiptSha256": _fsHash(baReceipt)}, "success ACK binds another actual receipt")
    dictEvidence.update(sAcknowledgementSha256=_fsHash(baAcknowledgement),
                        sAcknowledgementRequestSha256=dictRequest["sRequestSha256"])
    return dictEvidence

def _fdictObserve(dictController, dictRequest, dictAdapters):
    dictEvidence = dictAdapters["fdictObserveEffect"](dictController, dictRequest)
    _fnRequire(type(dictEvidence) is dict and set(dictEvidence) == SET_EVIDENCE_KEYS,
               "fixed observer returned an unexpected evidence schema")
    if dictController["sMode"] == "owned-fixture":
        _fnRequire(dictEvidence == _fdictVerifyOwnedEvidence(dictController, dictRequest),
                   "fixed observer differs from actual owned files")
    else:
        _fnRequire(dictEvidence == _fdictVerifyCampaignEvidence(dictController, dictRequest),
                   "fixed observer differs from actual canonical/capture/ACK evidence")
    return dictEvidence


def _fdictAppendTransition(fileJournal, dictSnapshot, dictProposal, dictNextState, sReason):
    return campaignJournalWriter.fdictAppendLockedEvent(fileJournal, dictSnapshot, {
        "sActorId": "chair", "sEventKind": "coordinator-transition", "dictData": {
            "dictProposal": dictProposal, "dictNextState": dictNextState,
            "sDecision": "ALLOW", "sReason": sReason}})


def fdictReadControllerState(dictController, dictAdapters=None):
    """Read current DATA under serialization; reading never publishes an effect."""
    _fnValidateController(dictController)
    with campaignJournalWriter.contextLockJournal(dictController["sJournalPath"]) as (fileJournal, dictSnapshot):
        return _fdictReconstructState(dictController, dictSnapshot, dictAdapters)


def fdictCheckAndCommit(dictController, dictProposal, dictAdapters):
    """Revalidate actual evidence, durably record intent, then call a fixed adapter.

    Interrupted dispatch reconstructs INDETERMINATE, never a claimed publication.
    A failed or missing caller ACK cannot authorize a second adapter call. I/O
    errors propagate with durable dispatch evidence retained for reconciliation.
    """
    _fnValidateController(dictController)
    _fnRequire(type(dictAdapters) is dict and set(dictAdapters) == SET_ADAPTER_KEYS
               and all(callable(fnAdapter) for fnAdapter in dictAdapters.values()),
               "only the three fixed trusted adapters may be bound")
    with campaignJournalWriter.contextLockJournal(dictController["sJournalPath"]) as (fileJournal, dictSnapshot):
        dictSnapshot = campaignJournalWriter.fdictReadLockedSnapshot(fileJournal)
        dictState = _fdictReconstructState(dictController, dictSnapshot, dictAdapters)
        if type(dictProposal) is dict and type(dictProposal.get("dictRequest")) is dict:
            dictRequest = dictProposal["dictRequest"]
            _fdictReadImmutableRequest(dictController, dictRequest)
            if dictRequest.get("sEffectId") in dictState["dictEffects"]:
                dictState["dictEvidence"][dictRequest["sEffectId"]] = _fdictObserve(
                    dictController, dictRequest, dictAdapters)
        if type(dictProposal) is dict and dictProposal.get("sAction") == "select-review-subject":
            _fnVerifyReviewSelection(dictController, dictProposal["dictSelection"], {"sRole": "chair", "iUid": dictState["iChairUid"]})
        if type(dictProposal) is dict and dictProposal.get("sAction") == "bind-execution-context":
            _fnVerifyExecutionBinding(dictController, dictProposal["dictBinding"], {"sRole": "chair", "iUid": dictState["iChairUid"]}, True)
        if (type(dictProposal) is dict and dictProposal.get("sAction") in ("acquire-lease", "persist-intent", "publish")
                and dictProposal.get("dictRequest", {}).get("sKind") == "task"):
            _fnRequireCurrentExecution(dictController, dictState,
                dictProposal.get("iExpiresAt") if dictProposal["sAction"] == "acquire-lease" else None)
        dictDecision = campaignCoordinator.fdictCheckDecision(dictState, dictProposal)
        if dictDecision["sDecision"] != "ALLOW":
            return dictDecision
        dictNextState = deepcopy(dictDecision["dictNextState"])
        if dictProposal["sAction"] == "publish":
            dictSnapshot = campaignJournalWriter.fdictAppendLockedEvent(fileJournal, dictSnapshot, {
                "sActorId": "chair", "sEventKind": "coordinator-dispatch-intent", "dictData": {
                    "dictProposal": dictProposal, "dictProposedNextState": dictNextState}})
            sAdapter = "fnPublishInstruction" if dictRequest["sKind"] == "instruction" else "fnPublishTask"
            dictAdapters[sAdapter](dictController, dictRequest, fileJournal)
            dictSnapshot = campaignJournalWriter.fdictReadLockedSnapshot(fileJournal)
            dictEvidence = _fdictObserve(dictController, dictRequest, dictAdapters)
            dictSnapshot = campaignJournalWriter.fdictAppendLockedEvent(fileJournal, dictSnapshot, {
                "sActorId": "chair", "sEventKind": "coordinator-observation", "dictData": {
                    "sEffectId": dictRequest["sEffectId"], "dictEvidence": dictEvidence}})
            dictNextState["dictEvidence"][dictRequest["sEffectId"]] = dictEvidence
            if dictEvidence["sOutcome"] != "present":
                dictNextState["dictEffects"][dictRequest["sEffectId"]]["sStage"] = "INDETERMINATE"
                dictDecision.update(sDecision="HOLD", sReason="PUBLICATION_NOT_OBSERVED", sNextAction="reconcile")
        dictSnapshot = _fdictAppendTransition(fileJournal, dictSnapshot, dictProposal,
            dictNextState, dictDecision["sReason"])
        dictNextState["iRevision"] = dictSnapshot["iSequence"]
        dictNextState["sSnapshotSha256"] = dictSnapshot["sJournalSha256"]
        dictDecision["dictNextState"] = dictNextState
        return dictDecision
