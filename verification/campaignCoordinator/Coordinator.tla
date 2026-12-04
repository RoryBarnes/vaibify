--------------------------- MODULE Coordinator ---------------------------
EXTENDS Naturals, FiniteSets, Sequences, TLC

CONSTANTS Workers, Tasks, Members, Chair, AcceptedStrategyEntry, NoValue, MaxClock, MaxCrashes, MaxRevision

ASSUME /\ Cardinality(Workers) = 2
       /\ Cardinality(Tasks) = 2
       /\ Cardinality(Members) = 2
       /\ Chair \in Members
       /\ AcceptedStrategyEntry \in BOOLEAN
       /\ Workers \cap Tasks = {}
       /\ Workers \cap Members = {}
       /\ Tasks \cap Members = {}
       /\ NoValue \notin (Workers \cup Tasks \cup Members)
       /\ MaxClock = 2
       /\ MaxCrashes = 1
       /\ MaxRevision = 40

IndependentSymmetry ==
    Permutations(Workers) \cup Permutations(Tasks) \cup Permutations(Members \ {Chair})

Generations == 1..2
Phases == <<"source-preparation", "guide-review", "admission-controls",
            "runtime-review", "implementation", "quality-review",
            "settlement", "strategy-review">>
ReviewPhases == {2, 6}
TechnicalPhases == {1, 3, 4, 5, 7}

Subject(iPhase, sSource) ==
    IF iPhase \in DOMAIN Phases THEN
        [iEpoch |-> 1, sPlanSha256 |-> "plan-current",
         sGuideSha256 |-> "guide-current", sSourceSha256 |-> sSource,
         sMembershipSha256 |-> "membership-current", sPhase |-> Phases[iPhase],
         iRound |-> 1, sInstallationId |-> "installation-current",
         sContextSha256 |-> "context-current", sRuntimeScopeSha256 |-> "runtime-current"]
    ELSE NoValue

BaseSubjects == {Subject(iPhase, sSource) :
    iPhase \in 1..Len(Phases), sSource \in {"source-current", "source-other"}}
Subjects == BaseSubjects \cup
    {[dictSubject EXCEPT !.iEpoch = 0] : dictSubject \in BaseSubjects} \cup
    {[dictSubject EXCEPT !.iRound = 0] : dictSubject \in BaseSubjects}

Request(sTask, sWorker, iGeneration, dictSubject) ==
    IF dictSubject.sPhase = "settlement" THEN
        [sEffectId |-> sTask, sKind |-> "task", sTaskClass |-> "activation",
         sIdentity |-> "fixed-activation-task", sActivationPermitId |-> "permit-current",
         sWorkerId |-> sWorker, iLeaseGeneration |-> iGeneration,
         dictSubject |-> dictSubject]
    ELSE
        [sEffectId |-> sTask, sKind |-> "task", sTaskClass |-> "application",
         sIdentity |-> <<sTask>>,
         sWorkerId |-> sWorker, iLeaseGeneration |-> iGeneration,
         dictSubject |-> dictSubject]

Requests == {Request(sTask, sWorker, iGeneration, dictSubject) :
    sTask \in Tasks, sWorker \in Workers, iGeneration \in Generations,
    dictSubject \in Subjects}

Fact(dictSubject, sVerdict) ==
    [dictSubject |-> dictSubject, sVerdict |-> sVerdict,
     bIndependentReport |-> TRUE, bCrossReview |-> TRUE,
     bCompletedReceipt |-> TRUE, bAgreement |-> TRUE]

Facts == {Fact(dictSubject, sVerdict) :
    dictSubject \in Subjects, sVerdict \in {"ACCEPT", "NO_CONSENSUS"}}

TechnicalFact(dictSubject, sResult, bAuthenticated) ==
    [dictSubject |-> dictSubject, sAuthorityKind |-> "chair-technical",
     sSigner |-> Chair, sResult |-> sResult,
     bDecisionAuthenticated |-> bAuthenticated,
     bEvidenceAuthenticated |-> bAuthenticated]

TechnicalFacts == {TechnicalFact(dictSubject, sResult, bAuthenticated) :
    dictSubject \in Subjects,
    sResult \in {"SATISFIED", "UNSATISFIED", "INDETERMINATE"},
    bAuthenticated \in BOOLEAN}

ActivationPermit(dictSubject, bAuthenticated) ==
    [dictSubject |-> dictSubject, sPermitId |-> "permit-current",
     dictQualitySubject |-> Subject(6, "source-current"),
     bPromotionAuthenticated |-> bAuthenticated,
     bScopeHarmless |-> bAuthenticated, bExactTaskPayload |-> bAuthenticated]

ActivationPermits == {ActivationPermit(dictSubject, bAuthenticated) :
    dictSubject \in Subjects, bAuthenticated \in BOOLEAN}

VARIABLE dictState
vars == <<dictState>>
CurrentSubject == Subject(dictState.iPhase, "source-current")

ActiveLease(sWorker) ==
    IF sWorker \in Workers THEN
        /\ dictState.dictLeaseGeneration[sWorker] \in Generations
        /\ dictState.iClock < dictState.dictLeaseExpiry[sWorker]
    ELSE FALSE

HasLockRequest ==
    IF dictState.sLockWorker \notin Workers THEN FALSE
    ELSE IF dictState.sLockTask \notin Tasks THEN FALSE
    ELSE dictState.dictProposal[dictState.sLockWorker] # NoValue

AllEffectsSettled ==
    \A sTask \in Tasks :
        dictState.dictIntent[sTask] = NoValue \/ dictState.dictReconciled[sTask]

OtherEffectsSettled(sTask) ==
    \A sOther \in Tasks \ {sTask} :
        dictState.dictIntent[sOther] = NoValue \/ dictState.dictReconciled[sOther]

ExactFacts(dictFacts, dictSubject) ==
    IF dictFacts = NoValue THEN FALSE
    ELSE \A sMember \in Members :
        LET dictFact == dictFacts[sMember]
        IN IF dictFact = NoValue THEN FALSE
           ELSE /\ dictFact.dictSubject = dictSubject
                /\ dictFact.sVerdict = "ACCEPT"
                /\ dictFact.bIndependentReport
                /\ dictFact.bCrossReview
                /\ dictFact.bCompletedReceipt
                /\ dictFact.bAgreement

CompleteAcceptedFacts(dictFacts) ==
    IF dictFacts = NoValue THEN FALSE
    ELSE \A sMember \in Members :
        LET dictFact == dictFacts[sMember]
        IN IF dictFact = NoValue THEN FALSE
           ELSE /\ dictFact.sVerdict = "ACCEPT"
                /\ dictFact.bIndependentReport
                /\ dictFact.bCrossReview
                /\ dictFact.bCompletedReceipt
                /\ dictFact.bAgreement

ExactFactSubjects(dictFacts, dictSubject) ==
    IF dictFacts = NoValue THEN FALSE
    ELSE \A sMember \in Members :
        LET dictFact == dictFacts[sMember]
        IN IF dictFact = NoValue THEN FALSE
           ELSE dictFact.dictSubject = dictSubject

RequiredReview(iPhase) ==
    IF iPhase \in {3, 4} THEN 2
    ELSE IF iPhase \in {5, 6} THEN 4
    ELSE IF iPhase = 7 THEN 6
    ELSE IF iPhase = 8 THEN 7
    ELSE 0

CompleteTechnicalFact(dictFact) ==
    IF dictFact = NoValue THEN FALSE
    ELSE /\ dictFact.sAuthorityKind = "chair-technical"
         /\ dictFact.sSigner = Chair
         /\ dictFact.sResult = "SATISFIED"
         /\ dictFact.bDecisionAuthenticated
         /\ dictFact.bEvidenceAuthenticated

ExactTechnicalFact(dictFact, dictSubject) ==
    IF dictFact = NoValue THEN FALSE
    ELSE /\ CompleteTechnicalFact(dictFact)
         /\ dictFact.dictSubject = dictSubject

ExactExitFacts(dictFacts, dictTechnicalFact, dictSubject) ==
    IF dictSubject.sPhase \in {Phases[i] : i \in ReviewPhases}
    THEN ExactFacts(dictFacts, dictSubject)
    ELSE ExactTechnicalFact(dictTechnicalFact, dictSubject)

PhaseLineageSound ==
    /\ Len(dictState.listPhaseTransitions) = dictState.iPhase - 1
    /\ \A iEdge \in DOMAIN dictState.listPhaseTransitions :
         LET dictEdge == dictState.listPhaseTransitions[iEdge]
         IN /\ dictEdge.dictFromSubject = Subject(iEdge, "source-current")
            /\ dictEdge.dictToSubject = Subject(iEdge + 1, "source-current")
            /\ ExactExitFacts(dictEdge.dictExitFacts, dictEdge.dictTechnicalExitFact,
                              dictEdge.dictFromSubject)

HasEntryAuthority ==
    /\ PhaseLineageSound
    /\ LET iReview == RequiredReview(dictState.iPhase)
       IN IF iReview = 0 THEN AcceptedStrategyEntry
          ELSE \E iBarrier \in DOMAIN dictState.listBarrierHistory :
              /\ dictState.listBarrierHistory[iBarrier].dictExpectedSubject =
                   Subject(iReview, "source-current")
              /\ ExactExitFacts(dictState.listBarrierHistory[iBarrier].dictObservedFacts,
                                dictState.listBarrierHistory[iBarrier].dictTechnicalFact,
                                Subject(iReview, "source-current"))

ExactActivationPermit ==
    IF dictState.dictActivationPermit = NoValue THEN FALSE
    ELSE LET dictPermit == dictState.dictActivationPermit
         IN /\ dictState.iPhase = 7
            /\ HasEntryAuthority
            /\ dictPermit.dictSubject = CurrentSubject
            /\ dictPermit.dictQualitySubject = Subject(6, "source-current")
            /\ dictPermit.sPermitId = "permit-current"
            /\ dictPermit.bPromotionAuthenticated
            /\ dictPermit.bScopeHarmless
            /\ dictPermit.bExactTaskPayload

ActivationSlotUnused(sTask) ==
    \A sOther \in Tasks \ {sTask} :
        IF dictState.dictIntent[sOther] = NoValue THEN TRUE
        ELSE dictState.dictIntent[sOther].sTaskClass # "activation"

RequestPhaseAuthority(sTask) ==
    IF dictState.iPhase = 5 THEN HasEntryAuthority
    ELSE /\ ExactActivationPermit
         /\ ActivationSlotUnused(sTask)

InvalidateProposals(dictProposals) ==
    [sWorker \in Workers |->
        IF dictProposals[sWorker] = NoValue THEN NoValue
        ELSE [dictProposals[sWorker] EXCEPT !.bSnapshotCurrent = FALSE]]

Init ==
    dictState =
      [iClock |-> 0, iCrashes |-> 0, bRunning |-> TRUE,
       iPhase |-> 1, iLastGeneration |-> 0,
       dictLeaseGeneration |-> [sWorker \in Workers |-> 0],
       dictLeaseExpiry |-> [sWorker \in Workers |-> 0],
       dictProposal |-> [sWorker \in Workers |-> NoValue],
       dictIntent |-> [sTask \in Tasks |-> NoValue],
       dictPublished |-> [sTask \in Tasks |-> FALSE],
       dictPublicationCount |-> [sTask \in Tasks |-> 0],
       dictEffectCount |-> [sTask \in Tasks |-> 0],
       dictEvidence |-> [sTask \in Tasks |-> "unknown"],
       dictReceipt |-> [sTask \in Tasks |-> FALSE],
       dictAcknowledgement |-> [sTask \in Tasks |-> FALSE],
       dictHold |-> [sTask \in Tasks |-> FALSE],
       dictReconciled |-> [sTask \in Tasks |-> FALSE],
       dictPublishWitness |-> [sTask \in Tasks |-> NoValue],
       dictBarrierFacts |-> [sMember \in Members |-> NoValue],
       dictTechnicalFact |-> NoValue, dictActivationPermit |-> NoValue,
       listBarrierHistory |-> <<>>, listPhaseTransitions |-> <<>>,
       bObservationAppended |-> FALSE,
       sLockWorker |-> NoValue, sLockTask |-> NoValue,
       sLockStage |-> "idle", bValidationCurrent |-> FALSE,
       bValidationFromFreshProposal |-> FALSE]

AcquireLease(sWorker) ==
    /\ dictState.bRunning
    /\ HasEntryAuthority
    /\ dictState.iPhase \in {5, 7}
    /\ (dictState.iPhase = 5 \/ ExactActivationPermit)
    /\ dictState.sLockStage = "idle"
    /\ dictState.iClock < MaxClock
    /\ dictState.iLastGeneration < 2
    /\ AllEffectsSettled
    /\ ~\E sOther \in Workers : ActiveLease(sOther)
    /\ dictState' = [dictState EXCEPT
         !.iLastGeneration = @ + 1,
         !.dictProposal = InvalidateProposals(dictState.dictProposal),
         !.bValidationCurrent = FALSE, !.bValidationFromFreshProposal = FALSE,
         !.dictLeaseGeneration[sWorker] = dictState.iLastGeneration + 1,
         !.dictLeaseExpiry[sWorker] = dictState.iClock + 1]

PrepareProposal(sWorker, sTask) ==
    /\ dictState.bRunning
    /\ HasEntryAuthority
    /\ dictState.iPhase \in {5, 7}
    /\ RequestPhaseAuthority(sTask)
    /\ ActiveLease(sWorker)
    /\ OtherEffectsSettled(sTask)
    /\ ~dictState.dictReconciled[sTask]
    /\ dictState.dictProposal[sWorker] = NoValue
    /\ LET dictRequest == Request(sTask, sWorker,
                 dictState.dictLeaseGeneration[sWorker], CurrentSubject)
       IN /\ dictState.dictIntent[sTask] \in {NoValue, dictRequest}
          /\ dictState' = [dictState EXCEPT
               !.dictProposal[sWorker] =
                 [dictRequest |-> dictRequest,
                  bSnapshotCurrent |-> TRUE]]

AcquireSerialization(sWorker) ==
    /\ dictState.bRunning
    /\ dictState.sLockStage = "idle"
    /\ IF dictState.dictProposal[sWorker] = NoValue THEN FALSE
       ELSE dictState' = [dictState EXCEPT
            !.sLockWorker = sWorker,
            !.sLockTask = dictState.dictProposal[sWorker].dictRequest.sEffectId,
            !.sLockStage = "locked"]

ValidateDecision ==
    IF HasLockRequest THEN (
    /\ dictState.bRunning
    /\ HasEntryAuthority
    /\ RequestPhaseAuthority(dictState.sLockTask)
    /\ dictState.sLockStage = "locked"
    /\ LET dictProposal == dictState.dictProposal[dictState.sLockWorker]
       IN /\ dictProposal.bSnapshotCurrent
          /\ dictProposal.dictRequest.dictSubject = CurrentSubject
          /\ ActiveLease(dictState.sLockWorker)
          /\ dictProposal.dictRequest.iLeaseGeneration =
                 dictState.dictLeaseGeneration[dictState.sLockWorker]
          /\ OtherEffectsSettled(dictState.sLockTask)
          /\ dictState' = [dictState EXCEPT
               !.sLockStage = "checked",
               !.bValidationCurrent = TRUE,
               !.bValidationFromFreshProposal = dictProposal.bSnapshotCurrent]
    ) ELSE FALSE

WriteIntent ==
    /\ dictState.bRunning
    /\ dictState.sLockStage = "checked"
    /\ dictState.bValidationCurrent
    /\ dictState' = [dictState EXCEPT !.sLockStage = "intent-written"]

PersistIntent ==
    IF HasLockRequest THEN (
    /\ dictState.bRunning
    /\ dictState.sLockStage = "intent-written"
    /\ dictState.bValidationCurrent
    /\ LET sTask == dictState.sLockTask
           dictRequest == dictState.dictProposal[dictState.sLockWorker].dictRequest
           iIncrement == IF dictState.dictIntent[sTask] = NoValue THEN 1 ELSE 0
       IN /\ dictState.dictIntent[sTask] \in {NoValue, dictRequest}
          /\ dictState' = [dictState EXCEPT
               !.dictIntent[sTask] = dictRequest,
               !.dictProposal = IF iIncrement = 1
                   THEN InvalidateProposals(dictState.dictProposal) ELSE dictState.dictProposal,
               !.bValidationCurrent = TRUE,
               !.sLockStage = "intent"]
    ) ELSE FALSE

ReadExternalEvidence(sTask) ==
    /\ dictState.bRunning
    /\ dictState.dictPublished[sTask] \/
          (dictState.sLockTask = sTask /\
           dictState.sLockStage \in {"checked", "intent-written", "intent"})
    /\ LET sOutcome == IF dictState.dictEffectCount[sTask] > 0
                       THEN "present" ELSE "absent"
       IN /\ dictState.dictEvidence[sTask] # sOutcome
          /\ dictState' = [dictState EXCEPT !.dictEvidence[sTask] = sOutcome]

PublishRequest ==
    IF HasLockRequest THEN (
    /\ dictState.bRunning
    /\ HasEntryAuthority
    /\ RequestPhaseAuthority(dictState.sLockTask)
    /\ dictState.sLockStage \in {"checked", "intent-written", "intent"}
    /\ dictState.bValidationCurrent
    /\ ActiveLease(dictState.sLockWorker)
    /\ LET sTask == dictState.sLockTask
           dictRequest == dictState.dictProposal[dictState.sLockWorker].dictRequest
       IN /\ dictState.dictIntent[sTask] # NoValue
          /\ (~dictState.dictPublished[sTask] /\ dictState.dictEvidence[sTask] = "absent")
          /\ dictState.dictPublicationCount[sTask] < 2
          /\ dictState' = [dictState EXCEPT
               !.dictPublished[sTask] = TRUE,
               !.dictPublicationCount[sTask] = @ + 1,
               !.dictHold[sTask] = FALSE,
               !.dictPublishWitness[sTask] =
                 [bSnapshotWasFresh |-> dictState.bValidationFromFreshProposal,
                  bActivationAuthority |-> (dictState.iPhase = 5 \/ ExactActivationPermit),
                  bIntentWasDurable |-> dictState.dictIntent[sTask] # NoValue,
                  dictRequest |-> dictRequest,
                  dictCurrentSubject |-> CurrentSubject,
                  iGeneration |-> dictState.dictLeaseGeneration[dictState.sLockWorker]],
               !.dictProposal = InvalidateProposals(dictState.dictProposal),
               !.bValidationCurrent = FALSE, !.bValidationFromFreshProposal = FALSE,
               !.sLockStage = "published"]
    ) ELSE FALSE

SyncPublication ==
    /\ dictState.bRunning
    /\ dictState.sLockStage = "published"
    /\ dictState' = [dictState EXCEPT !.sLockStage = "flushed"]

ReleaseSerialization ==
    IF dictState.sLockWorker \in Workers THEN (
    /\ dictState.bRunning
    /\ dictState.sLockStage = "flushed"
    /\ dictState' = [dictState EXCEPT
         !.dictProposal[dictState.sLockWorker] = NoValue,
         !.sLockWorker = NoValue, !.sLockTask = NoValue,
         !.sLockStage = "idle",
         !.bValidationCurrent = FALSE, !.bValidationFromFreshProposal = FALSE]
    ) ELSE FALSE

RefuseOrHoldProposal ==
    IF dictState.sLockWorker \in Workers THEN (
    /\ dictState.bRunning
    /\ dictState.sLockStage \in {"locked", "checked", "intent-written", "intent"}
    /\ dictState' = [dictState EXCEPT
         !.dictProposal[dictState.sLockWorker] = NoValue,
         !.sLockWorker = NoValue, !.sLockTask = NoValue,
         !.sLockStage = "idle",
         !.bValidationCurrent = FALSE, !.bValidationFromFreshProposal = FALSE]
    ) ELSE FALSE

ExternalEffect(sTask) ==
    /\ dictState.dictPublished[sTask]
    /\ dictState.dictEffectCount[sTask] < dictState.dictPublicationCount[sTask]
    /\ dictState' = [dictState EXCEPT !.dictEffectCount[sTask] = @ + 1]

RecordReceipt(sTask) ==
    /\ dictState.bRunning
    /\ dictState.sLockStage = "idle"
    /\ dictState.dictEvidence[sTask] = "present"
    /\ ~dictState.dictReceipt[sTask]
    /\ dictState' = [dictState EXCEPT
         !.dictReceipt[sTask] = TRUE, !.dictProposal = InvalidateProposals(dictState.dictProposal),
         !.bValidationCurrent = FALSE, !.bValidationFromFreshProposal = FALSE]

Acknowledge(sTask) ==
    /\ dictState.bRunning
    /\ dictState.sLockStage = "idle"
    /\ dictState.dictReceipt[sTask]
    /\ ~dictState.dictAcknowledgement[sTask]
    /\ dictState' = [dictState EXCEPT
         !.dictAcknowledgement[sTask] = TRUE, !.dictProposal = InvalidateProposals(dictState.dictProposal),
         !.bValidationCurrent = FALSE, !.bValidationFromFreshProposal = FALSE]

EnterHold(sTask) ==
    /\ dictState.bRunning
    /\ dictState.sLockStage = "idle"
    /\ dictState.dictPublished[sTask]
    /\ ~dictState.dictReconciled[sTask]
    /\ ~dictState.dictHold[sTask]
    /\ dictState' = [dictState EXCEPT
         !.dictHold[sTask] = TRUE, !.dictProposal = InvalidateProposals(dictState.dictProposal),
         !.bValidationCurrent = FALSE, !.bValidationFromFreshProposal = FALSE]

Reconcile(sTask) ==
    /\ dictState.bRunning
    /\ dictState.sLockStage = "idle"
    /\ dictState.dictPublished[sTask]
    /\ dictState.dictEvidence[sTask] = "present"
    /\ dictState.dictReceipt[sTask]
    /\ dictState.dictAcknowledgement[sTask]
    /\ ~dictState.dictReconciled[sTask]
    /\ dictState' = [dictState EXCEPT
         !.dictReconciled[sTask] = TRUE, !.dictHold[sTask] = FALSE,
         !.dictProposal = InvalidateProposals(dictState.dictProposal),
         !.bValidationCurrent = FALSE, !.bValidationFromFreshProposal = FALSE]

AppendObservation ==
    /\ dictState.bRunning
    /\ dictState.sLockStage = "idle"
    /\ ~dictState.bObservationAppended
    /\ dictState' = [dictState EXCEPT
         !.bObservationAppended = TRUE, !.dictProposal = InvalidateProposals(dictState.dictProposal),
         !.bValidationCurrent = FALSE, !.bValidationFromFreshProposal = FALSE]

ReceiveBarrierFact(sMember, sKind) ==
    /\ dictState.bRunning
    /\ dictState.iPhase \in ReviewPhases
    /\ dictState.sLockStage = "idle"
    /\ dictState.dictBarrierFacts[sMember] = NoValue
    /\ LET dictSubject == CASE sKind = "wrong-subject" -> Subject(dictState.iPhase, "source-other")
                            [] sKind = "stale-epoch" -> [CurrentSubject EXCEPT !.iEpoch = 0]
                            [] sKind = "stale-round" -> [CurrentSubject EXCEPT !.iRound = 0]
                            [] OTHER -> CurrentSubject
           sVerdict == IF sKind = "no-consensus" THEN "NO_CONSENSUS" ELSE "ACCEPT"
       IN dictState' = [dictState EXCEPT
            !.dictBarrierFacts[sMember] = Fact(dictSubject, sVerdict),
            !.dictProposal = InvalidateProposals(dictState.dictProposal),
         !.bValidationCurrent = FALSE, !.bValidationFromFreshProposal = FALSE]

ReceiveTechnicalFact(sKind) ==
    /\ dictState.bRunning
    /\ dictState.iPhase \in TechnicalPhases
    /\ dictState.sLockStage = "idle"
    /\ dictState.dictTechnicalFact = NoValue
    /\ LET dictSubject == CASE sKind = "wrong-subject" -> Subject(dictState.iPhase, "source-other")
                            [] sKind = "stale-epoch" -> [CurrentSubject EXCEPT !.iEpoch = 0]
                            [] sKind = "stale-round" -> [CurrentSubject EXCEPT !.iRound = 0]
                            [] OTHER -> CurrentSubject
           sResult == CASE sKind = "unsatisfied" -> "UNSATISFIED"
                           [] sKind = "indeterminate" -> "INDETERMINATE"
                           [] OTHER -> "SATISFIED"
       IN dictState' = [dictState EXCEPT
            !.dictTechnicalFact = TechnicalFact(dictSubject, sResult, sKind # "unauthenticated"),
            !.dictProposal = InvalidateProposals(dictState.dictProposal),
         !.bValidationCurrent = FALSE, !.bValidationFromFreshProposal = FALSE]

ReceiveActivationPermit(sKind) ==
    /\ dictState.bRunning
    /\ dictState.iPhase = 7
    /\ HasEntryAuthority
    /\ dictState.sLockStage = "idle"
    /\ dictState.dictActivationPermit = NoValue
    /\ LET dictSubject == IF sKind = "wrong-subject"
                           THEN Subject(7, "source-other") ELSE CurrentSubject
       IN dictState' = [dictState EXCEPT
            !.dictActivationPermit = ActivationPermit(dictSubject, sKind # "unauthenticated"),
            !.dictProposal = InvalidateProposals(dictState.dictProposal),
         !.bValidationCurrent = FALSE, !.bValidationFromFreshProposal = FALSE]

AdvancePhase ==
    /\ dictState.bRunning
    /\ dictState.iPhase < Len(Phases)
    /\ dictState.sLockStage = "idle"
    /\ AllEffectsSettled
    /\ (dictState.iPhase # 1 \/ AcceptedStrategyEntry)
    /\ \A sWorker \in Workers : dictState.dictProposal[sWorker] = NoValue
    /\ (dictState.iPhase \notin ReviewPhases \/ CompleteAcceptedFacts(dictState.dictBarrierFacts))
    /\ (dictState.iPhase \notin ReviewPhases \/ ExactFactSubjects(dictState.dictBarrierFacts, CurrentSubject))
    /\ (dictState.iPhase \notin TechnicalPhases \/ ExactTechnicalFact(dictState.dictTechnicalFact, CurrentSubject))
    /\ LET listHistory == Append(dictState.listBarrierHistory,
                [dictExpectedSubject |-> CurrentSubject,
                 dictObservedFacts |-> dictState.dictBarrierFacts,
                 dictTechnicalFact |-> dictState.dictTechnicalFact])
       IN dictState' = [dictState EXCEPT
            !.iPhase = @ + 1, !.dictProposal = InvalidateProposals(dictState.dictProposal),
         !.bValidationCurrent = FALSE, !.bValidationFromFreshProposal = FALSE,
            !.dictBarrierFacts = [sMember \in Members |-> NoValue],
            !.dictTechnicalFact = NoValue, !.dictActivationPermit = NoValue,
            !.listBarrierHistory = listHistory,
            !.listPhaseTransitions = Append(@,
                [dictFromSubject |-> CurrentSubject,
                 dictToSubject |-> Subject(dictState.iPhase + 1, "source-current"),
                 dictExitFacts |-> IF dictState.iPhase \in ReviewPhases
                                  THEN dictState.dictBarrierFacts ELSE NoValue,
                 dictTechnicalExitFact |-> dictState.dictTechnicalFact])]

Tick ==
    /\ dictState.iClock < MaxClock
    /\ dictState' = [dictState EXCEPT !.iClock = @ + 1]

Crash ==
    /\ dictState.bRunning
    /\ dictState.iCrashes < MaxCrashes
    /\ dictState' = [dictState EXCEPT
         !.bRunning = FALSE, !.iCrashes = @ + 1,
         !.dictProposal = [sWorker \in Workers |-> NoValue],
         !.dictHold = [sTask \in Tasks |->
              dictState.dictIntent[sTask] # NoValue /\ ~dictState.dictReconciled[sTask]],
         !.sLockWorker = NoValue, !.sLockTask = NoValue,
         !.sLockStage = "idle",
         !.bValidationCurrent = FALSE, !.bValidationFromFreshProposal = FALSE]

Restart ==
    /\ ~dictState.bRunning
    /\ dictState' = [dictState EXCEPT !.bRunning = TRUE]

Next ==
    \/ \E sWorker \in Workers : AcquireLease(sWorker)
    \/ \E sWorker \in Workers, sTask \in Tasks : PrepareProposal(sWorker, sTask)
    \/ \E sWorker \in Workers : AcquireSerialization(sWorker)
    \/ ValidateDecision \/ WriteIntent \/ PersistIntent \/ PublishRequest
    \/ SyncPublication \/ ReleaseSerialization
    \/ RefuseOrHoldProposal
    \/ \E sTask \in Tasks : (ReadExternalEvidence(sTask) \/ ExternalEffect(sTask)
         \/ RecordReceipt(sTask) \/ Acknowledge(sTask) \/ EnterHold(sTask) \/ Reconcile(sTask))
    \/ \E sMember \in Members,
          sKind \in {"exact", "wrong-subject", "stale-epoch", "stale-round", "no-consensus"} :
            ReceiveBarrierFact(sMember, sKind)
    \/ \E sKind \in {"exact", "wrong-subject", "stale-epoch", "stale-round",
                      "unauthenticated", "unsatisfied", "indeterminate"} : ReceiveTechnicalFact(sKind)
    \/ \E sKind \in {"exact", "wrong-subject", "unauthenticated"} : ReceiveActivationPermit(sKind)
    \/ AppendObservation \/ AdvancePhase \/ Tick \/ Crash \/ Restart

TypeOK ==
    /\ dictState.iClock \in 0..MaxClock
    /\ dictState.iCrashes \in 0..MaxCrashes
    /\ dictState.bRunning \in BOOLEAN
    /\ dictState.iPhase \in 1..Len(Phases)
    /\ dictState.iLastGeneration \in 0..2
    /\ dictState.dictLeaseGeneration \in [Workers -> 0..2]
    /\ dictState.dictLeaseExpiry \in [Workers -> 0..MaxClock]
    /\ dictState.dictProposal \in [Workers -> {NoValue} \cup
          [dictRequest : Requests, bSnapshotCurrent : BOOLEAN]]
    /\ dictState.dictIntent \in [Tasks -> {NoValue} \cup Requests]
    /\ dictState.dictPublished \in [Tasks -> BOOLEAN]
    /\ dictState.dictPublicationCount \in [Tasks -> 0..2]
    /\ dictState.dictEffectCount \in [Tasks -> 0..2]
    /\ dictState.dictEvidence \in [Tasks -> {"unknown", "absent", "present"}]
    /\ dictState.dictReceipt \in [Tasks -> BOOLEAN]
    /\ dictState.dictAcknowledgement \in [Tasks -> BOOLEAN]
    /\ dictState.dictHold \in [Tasks -> BOOLEAN]
    /\ dictState.dictReconciled \in [Tasks -> BOOLEAN]
    /\ dictState.dictPublishWitness \in [Tasks -> {NoValue} \cup
          [bSnapshotWasFresh : BOOLEAN, bActivationAuthority : BOOLEAN, bIntentWasDurable : BOOLEAN, dictRequest : Requests,
           dictCurrentSubject : Subjects, iGeneration : Generations]]
    /\ dictState.dictBarrierFacts \in [Members -> {NoValue} \cup Facts]
    /\ dictState.dictTechnicalFact \in {NoValue} \cup TechnicalFacts
    /\ dictState.dictActivationPermit \in {NoValue} \cup ActivationPermits
    /\ Len(dictState.listBarrierHistory) <= Len(Phases) - 1
    /\ dictState.listBarrierHistory \in Seq(
          [dictExpectedSubject : Subjects,
           dictObservedFacts : [Members -> {NoValue} \cup Facts],
           dictTechnicalFact : {NoValue} \cup TechnicalFacts])
    /\ Len(dictState.listPhaseTransitions) <= Len(Phases) - 1
    /\ dictState.listPhaseTransitions \in Seq(
          [dictFromSubject : Subjects, dictToSubject : Subjects,
           dictExitFacts : {NoValue} \cup [Members -> {NoValue} \cup Facts],
           dictTechnicalExitFact : {NoValue} \cup TechnicalFacts])
    /\ dictState.bObservationAppended \in BOOLEAN
    /\ dictState.sLockWorker \in Workers \cup {NoValue}
    /\ dictState.sLockTask \in Tasks \cup {NoValue}
    /\ dictState.sLockStage \in {"idle", "locked", "checked", "intent-written", "intent", "published", "flushed"}
    /\ dictState.bValidationCurrent \in BOOLEAN
    /\ dictState.bValidationFromFreshProposal \in BOOLEAN
    /\ (dictState.sLockStage = "idle" <=>
          dictState.sLockWorker = NoValue /\ dictState.sLockTask = NoValue)

LeaseExclusive ==
    Cardinality({sWorker \in Workers : ActiveLease(sWorker)}) <= 1

IntentBeforeEffect ==
    \A sTask \in Tasks :
      /\ IF dictState.dictPublicationCount[sTask] > 0
         THEN IF dictState.dictPublishWitness[sTask] = NoValue THEN FALSE
              ELSE dictState.dictPublishWitness[sTask].bIntentWasDurable
         ELSE TRUE
      /\ (dictState.dictEffectCount[sTask] > 0 => dictState.dictIntent[sTask] # NoValue)

NoBlindReplay ==
    \A sTask \in Tasks :
      /\ dictState.dictPublicationCount[sTask] <= 1
      /\ dictState.dictEffectCount[sTask] <= 1
      /\ dictState.dictEffectCount[sTask] <= dictState.dictPublicationCount[sTask]

ExactPhaseBarrier ==
    /\ \A iBarrier \in DOMAIN dictState.listBarrierHistory :
         ExactExitFacts(dictState.listBarrierHistory[iBarrier].dictObservedFacts,
                        dictState.listBarrierHistory[iBarrier].dictTechnicalFact,
                        dictState.listBarrierHistory[iBarrier].dictExpectedSubject)
    /\ \A sTask \in Tasks :
         IF dictState.dictPublicationCount[sTask] > 0
         THEN LET dictWitness == dictState.dictPublishWitness[sTask]
              IN IF dictWitness = NoValue THEN FALSE
                 ELSE /\ dictWitness.dictRequest.dictSubject = dictWitness.dictCurrentSubject
                      /\ IF dictWitness.dictRequest.sTaskClass = "activation"
                         THEN /\ dictWitness.dictCurrentSubject.sPhase = "settlement"
                              /\ dictWitness.bActivationAuthority
                         ELSE dictWitness.dictCurrentSubject.sPhase = "implementation"
                      /\ dictWitness.dictRequest.iLeaseGeneration = dictWitness.iGeneration
         ELSE TRUE

ActivationOneShot ==
    Cardinality({sTask \in Tasks :
        IF dictState.dictIntent[sTask] = NoValue THEN FALSE
        ELSE dictState.dictIntent[sTask].sTaskClass = "activation"}) <= 1

FreshDecision ==
    \A sTask \in Tasks :
        IF dictState.dictPublicationCount[sTask] = 0 THEN TRUE
        ELSE IF dictState.dictPublishWitness[sTask] = NoValue THEN FALSE
             ELSE dictState.dictPublishWitness[sTask].bSnapshotWasFresh

Spec == Init /\ [][Next]_vars

=============================================================================
