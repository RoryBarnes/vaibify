"""Context-scoped admission gate for container-mutating primitives.

The commit-guard carrier (design §8, ``vaibify/gui/commitCarrier.py``)
is the only minter of :class:`MutationAdmission` objects — the
constructor refuses any caller that does not present the module-private
mint key, so a route cannot forge one. The real irreversible primitives
(``DockerConnection.fnWriteFileViaTar``, the streamed exec split)
consult this module before acting: inside an ENFORCED lane (an HTTP
request served by ``routeScope.ContainerAwareRoute``, or a
carrier-launched durable task) a container mutation without a live,
still-current admission raises :class:`MutationNotAdmittedError`.

Lanes that are not yet marked — background threads (the pipeline
heartbeat, the state-writer thread), CLI paths, and direct library use
— pass unexamined. That is a deliberate, named remainder: enforcement
fails closed only where the admission plumbing is wired and verified,
never silently pretending coverage it does not have.

This module lives in ``vaibify/config`` because ``vaibify/docker`` may
not import ``vaibify/gui``; it depends only on the standard library and
the operation journal (also ``vaibify/config``).
"""

__all__ = [
    "S_ADMISSION_MODE_REQUEST",
    "S_ADMISSION_MODE_ESTABLISHING",
    "S_ADMISSION_MODE_SYNCHRONOUS",
    "S_ADMISSION_MODE_LOCK_HELD",
    "S_ADMISSION_MODE_DURABLE_TASK",
    "S_ADMISSION_MODE_DISPOSABLE",
    "ControlPlaneRefusalError",
    "MutationNotAdmittedError",
    "MutationAdmission",
    "fnReRaiseControlPlaneRefusal",
    "ftokenMarkEnforcedLane",
    "fnResetEnforcedLane",
    "fbLaneEnforced",
    "ftokenActivateAdmission",
    "fnDeactivateAdmission",
    "fadmissionActiveForContainerId",
    "fnAssertContainerWriteAdmitted",
    "fnAssertContainerCommandAdmitted",
    "ftokenEnterAuditedRead",
    "fnExitAuditedRead",
    "fbInsideAuditedRead",
    "fnAssertDurableExecAdmitted",
    "fnAssertOperationAdmittedByIdentity",
    "fdictBeginJournaledExec",
    "fdictBeginJournaledCommandExec",
    "fadmissionFindCommandJournaling",
    "fdictBeginJournaledHostExec",
    "fnPromoteJournaledHostExec",
    "fnSettleJournaledHostExec",
    "fnPromoteJournaledExec",
    "fnSettleJournaledExec",
    "fsetActiveExecOperationIds",
    "S_SHUTTING_DOWN_REFUSAL",
    "AdmissionsClosedError",
    "fsCloseAdmissions",
    "fbRenewAdmissions",
    "fnReopenAdmissions",
    "fbAdmissionGateClosed",
    "fbOwnsClosedAdmissions",
    "fbAdmissionGateClosedForNewWork",
    "fnAssertAdmissionGateOpen",
]

import contextvars
import logging
import secrets
import threading
import time

from vaibify.config import operationJournal

logger = logging.getLogger("vaibify")

S_ADMISSION_MODE_REQUEST = "request"
S_ADMISSION_MODE_ESTABLISHING = "ownerEstablishing"
S_ADMISSION_MODE_SYNCHRONOUS = "synchronousCommit"
S_ADMISSION_MODE_LOCK_HELD = "lockHeldAsync"
S_ADMISSION_MODE_DURABLE_TASK = "durableTask"
# A container vaibify created for one bounded job, owns for its whole
# lifetime, and destroys with proof. It has no owner record, no lease
# and no journal, so no revalidator could be written for it -- there is
# no second party whose claim could change. What bounds it instead is
# that the admission names ONE container id, minted from a handle the
# disposable gateway just created: an admission for a shadow container
# authorizes nothing against the researcher's project container, which
# is the only thing the lease machinery would have been protecting.
S_ADMISSION_MODE_DISPOSABLE = "disposableContainer"

# The carrier modes whose every container command gets its own journal
# record (see :func:`fdictBeginJournaledCommandExec`).
_T_MODES_JOURNALING_EACH_COMMAND = (
    S_ADMISSION_MODE_SYNCHRONOUS,
    S_ADMISSION_MODE_LOCK_HELD,
    S_ADMISSION_MODE_DURABLE_TASK,
)

_OBJECT_MINT_KEY = object()

# Set only by an audited read adapter, around its own exec. See
# ftokenEnterAuditedRead.
_contextAuditedRead = contextvars.ContextVar(
    "vaibifyAuditedRead", default=False,
)

_contextEnforcedLane = contextvars.ContextVar(
    "vaibifyEnforcedMutationLane", default=False,
)
_contextActiveAdmissions = contextvars.ContextVar(
    "vaibifyActiveMutationAdmissions", default=(),
)


class ControlPlaneRefusalError(Exception):
    """Base for "I declined to act", as distinct from "the I/O failed".

    Both refusals below used to subclass ``PermissionError``, which
    reads well and was wrong in the way that matters. A
    ``PermissionError`` IS an ``OSError``, so all 85 ``except OSError``
    and ``except PermissionError`` clauses under ``vaibify/`` caught
    them — including a dozen written to answer conservatively when a
    file cannot be read. A refusal delivered to one of those handlers
    does not surface as an error at all: it becomes "not verified",
    "hash unavailable", ``None``. That is how a carrier refusal came to
    silently DOWNGRADE a workflow's reproducibility badge (fixed at the
    twelve call sites in 8dcb07c; fixed at the type here).

    Deliberately NOT plain ``Exception`` on each class separately. The
    predicate that re-raises these has to name something, and naming
    two unrelated classes is a list that goes stale the moment a third
    refusal is added — the shape that produced this bug twice already.
    One base means one ``isinstance`` check that is right by default,
    and it also closed a live gap: the guard checked only
    ``MutationNotAdmittedError``, so ``CommitRefusedError`` was never
    re-raised by it.

    Nothing in production catches either class by name, and nothing
    depended on the ``OSError`` ancestry; the two host-filesystem
    handlers that catch ``PermissionError``
    (``registryRoutes._fsCreateHostFolder``, ``flistQueryHostDirectory``)
    guard ``os.makedirs`` and ``os.scandir``, which cannot reach a
    container.
    """


class MutationNotAdmittedError(ControlPlaneRefusalError):
    """A container mutation was attempted without a carrier admission."""


def fnReRaiseControlPlaneRefusal(error):
    """Re-raise ``error`` if it is a refusal rather than an I/O outcome.

    The refusals once subclassed ``PermissionError`` and were therefore
    ``OSError``, so EVERY ``except OSError`` in the codebase caught them;
    today only a broad handler (``except Exception``, a bare ``except:``)
    can. The hazard is the same either way: a caller written to answer
    conservatively when a file cannot be read ("not verified", "hash
    unavailable") gives exactly that answer to a refusal, and the
    refusal disappears. No exception, no log line, a wrong answer on the
    dashboard.

    It has bitten twice already in different shapes. ``fileRoutes`` and
    ``draftRoutes`` each hand-wrote ``except PermissionError: raise``
    ahead of their generic handler, and :mod:`levelGates` swallowed it
    at nine sites while three more sat in its callees
    (``scheduledReverify``, ``environmentSnapshot``, ``attributionLog``)
    — where a swallowed refusal downgraded a workflow's reproducibility
    level silently.

    Call this FIRST in any handler that catches ``OSError`` or broader
    around a call that can reach a container primitive::

        except (OSError, ValueError) as error:
            fnReRaiseControlPlaneRefusal(error)
            return None

    KEPT AS DEFENCE IN DEPTH, not because it is load-bearing. Since
    :class:`ControlPlaneRefusalError` no longer descends from
    ``OSError``, an ``except OSError`` clause does not catch a refusal
    at all and these calls are redundant for the handlers that catch
    ``OSError``/``ValueError``. They stay because they still bite on a
    genuinely broad handler — ``except Exception``, or a bare
    ``except:`` — which the type change cannot help with, and because
    they document at each site that a refusal must not be absorbed
    there. ``tests/testTypeAloneStopsTheSwallow.py`` proves the TYPE
    closes the ``except OSError`` case on its own, so nobody has to
    trust that these calls are doing it.
    """
    if isinstance(error, ControlPlaneRefusalError):
        raise error


# ---------------------------------------------------------------------
# The Quit gate: one per process, closed while a Quit settles.
# ---------------------------------------------------------------------

S_SHUTTING_DOWN_REFUSAL = (
    "vaibify is shutting down and admits no new work; if the Quit is "
    "refused, try again in a moment"
)

# The current gate: its id, and when its lease ends. A gate closed for
# this hub's OWN Quit carries no lease (``fExpiresMonotonic`` None): it
# stays closed until that Quit reopens it or the process exits. A gate
# closed by a PARENT hub on this child carries one, as a backstop
# against a parent that dies after closing it; the parent renews it for
# as long as its Quit runs.
_dictAdmissionGate = {"sGateId": "", "fExpiresMonotonic": None}
_lockAdmissionGate = threading.Lock()

# Admissions minted at the entry of a request are not "work already
# granted": every request mints one, including those that arrive after
# the gate closed.
_SET_ENTRY_ADMISSION_MODES = frozenset({
    S_ADMISSION_MODE_REQUEST, S_ADMISSION_MODE_ESTABLISHING,
})


class AdmissionsClosedError(ControlPlaneRefusalError):
    """New work was refused because a Quit has closed the gate."""


def _fbGateClosedLocked():
    """Return True while a gate is set and its lease has not ended."""
    if not _dictAdmissionGate["sGateId"]:
        return False
    fExpires = _dictAdmissionGate["fExpiresMonotonic"]
    return fExpires is None or time.monotonic() < fExpires


def _ffExpiryFor(fLeaseSeconds):
    """Return the monotonic expiry for a lease, or None for no lease."""
    if fLeaseSeconds is None:
        return None
    return time.monotonic() + float(fLeaseSeconds)


def fsCloseAdmissions(fLeaseSeconds=None):
    """Close the gate to new work and return its gate id.

    ``fLeaseSeconds`` is set only when a parent hub closes this child's
    gate; this hub's own Quit passes None. A gate that is already
    closed refuses a second close, because two Quits running at once
    would each believe they hold the only gate.
    """
    with _lockAdmissionGate:
        if _fbGateClosedLocked():
            raise AdmissionsClosedError(
                "a Quit of vaibify is already in progress"
            )
        sGateId = secrets.token_hex(16)
        _dictAdmissionGate["sGateId"] = sGateId
        _dictAdmissionGate["fExpiresMonotonic"] = _ffExpiryFor(fLeaseSeconds)
        return sGateId


def fbRenewAdmissions(sGateId, fLeaseSeconds):
    """Extend a still-closed gate's lease; False when it is not that gate.

    A gate whose lease already ran out is NOT renewed: new work may
    have been admitted in the gap, so the Quit that held it must fail
    rather than carry on as though the gate had held.
    """
    with _lockAdmissionGate:
        if not sGateId or _dictAdmissionGate["sGateId"] != sGateId:
            return False
        if not _fbGateClosedLocked():
            return False
        _dictAdmissionGate["fExpiresMonotonic"] = _ffExpiryFor(fLeaseSeconds)
        return True


def fnReopenAdmissions(sGateId):
    """Reopen the gate, but only when it is the one ``sGateId`` names.

    The id is the ABA guard: a late reopen from a Quit whose child lease
    already lapsed must not reopen a newer Quit's gate.
    """
    with _lockAdmissionGate:
        if not sGateId or _dictAdmissionGate["sGateId"] != sGateId:
            return
        _dictAdmissionGate["sGateId"] = ""
        _dictAdmissionGate["fExpiresMonotonic"] = None


def fbAdmissionGateClosed():
    """Return True while a Quit holds the gate closed."""
    with _lockAdmissionGate:
        return _fbGateClosedLocked()


def fbOwnsClosedAdmissions(sGateId):
    """Return whether this id owns the hub's nonexpiring admission closure."""
    with _lockAdmissionGate:
        return bool(sGateId) and _dictAdmissionGate["sGateId"] == sGateId and (
            _dictAdmissionGate["fExpiresMonotonic"] is None
            and _fbGateClosedLocked())


def _fbInsideGrantedWork():
    """Return True when the context already runs admitted carrier work.

    A running durable task, a lock-held worker or a synchronous commit
    carries its admission in the context, and work it starts is part of
    work already granted, which the gate lets finish.
    """
    return any(
        admission.sMode not in _SET_ENTRY_ADMISSION_MODES
        for admission in _contextActiveAdmissions.get()
    )


def fbAdmissionGateClosedForNewWork():
    """Return True when the gate refuses work started in this context."""
    return fbAdmissionGateClosed() and not _fbInsideGrantedWork()


def fnAssertAdmissionGateOpen(sWhat):
    """Refuse to start ``sWhat`` while a Quit holds the gate closed."""
    if fbAdmissionGateClosedForNewWork():
        raise AdmissionsClosedError(
            f"{sWhat} was not started: {S_SHUTTING_DOWN_REFUSAL}."
        )


class MutationAdmission:
    """One carrier-minted permission to mutate a single container.

    ``fnRevalidate`` is the commit-time currency check: it is invoked
    again at the mutation funnel, synchronously, immediately before the
    effect — so an admission whose owner record was released, rotated
    to a new generation, or rebound to another session refuses the
    write even though the request that minted it was authorized.
    ``dictLiveState`` is shared mutable state (e.g. the durable task's
    active exec operation id) readable by the carrier's cancel plane.
    """

    __slots__ = (
        "sContainerName", "sContainerId", "sMode", "dictLaneTuple",
        "fnRevalidate", "bDurable", "dictLiveState",
    )

    def __init__(
        self, objectMintKey, sContainerName, sContainerId, sMode,
        dictLaneTuple=None, fnRevalidate=None, bDurable=False,
    ):
        if objectMintKey is not _OBJECT_MINT_KEY:
            raise MutationNotAdmittedError(
                "A MutationAdmission can only be minted by the "
                "commit-guard carrier (vaibify.gui.commitCarrier); "
                "routes must request one, never construct one."
            )
        self.sContainerName = sContainerName
        self.sContainerId = sContainerId
        self.sMode = sMode
        self.dictLaneTuple = dict(dictLaneTuple or {})
        self.fnRevalidate = fnRevalidate
        self.bDurable = bDurable
        # The exec records this admission's work has in flight. One at a
        # time for most durable work; several when pipeline runs of
        # different projects share one durable record, each running its
        # own command. ``sActiveExecOperationId`` is the one record a
        # start reservation publishes for itself; an exec never
        # overwrites it, or a start's record would drop out of the set
        # a transfer may adopt.
        self.dictLiveState = {
            "sActiveExecOperationId": "", "setActiveExecOperationIds": set(),
        }


def _fadmissionMintForCommitCarrier(
    sContainerName, sContainerId, sMode, dictLaneTuple=None,
    fnRevalidate=None, bDurable=False,
):
    """Mint an admission — importable ONLY by the commit-guard carrier.

    The leading underscore is the contract: a structural test fails if
    any module other than ``commitCarrier`` (and this one) references
    this name, which is what makes the admission unforgeable in
    practice rather than by convention alone.
    """
    return MutationAdmission(
        _OBJECT_MINT_KEY, sContainerName, sContainerId, sMode,
        dictLaneTuple=dictLaneTuple, fnRevalidate=fnRevalidate,
        bDurable=bDurable,
    )


def ftokenMarkEnforcedLane():
    """Mark the current context as an enforced lane; return the token."""
    return _contextEnforcedLane.set(True)


def fnResetEnforcedLane(token):
    """Restore the enforced-lane flag to its pre-mark value."""
    _contextEnforcedLane.reset(token)


def fbLaneEnforced():
    """Return True inside an enforced (request or durable-task) lane."""
    return _contextEnforcedLane.get()


def ftokenEnterAuditedRead():
    """Mark the calling context as serving an AUDITED READ.

    A typed read may use the raw executor internally -- fetching a file
    means running a program in the container -- but only an audited
    adapter may CONSTRUCT that program, and an adapter's exec is not a
    mutation. Without this distinction, guarding the exec primitive
    would refuse every read that happens to be implemented with one,
    and the reflex fix would be to stop guarding the primitive.

    The flag is set by the adapter, immediately around its own exec,
    never by a caller: an adapter that wrapped its whole body would let
    anything it called in between inherit the exemption.
    """
    return _contextAuditedRead.set(True)


def fnExitAuditedRead(token):
    """Leave the audited-read context."""
    _contextAuditedRead.reset(token)


def fbInsideAuditedRead():
    """Return True while an audited read adapter is running its exec."""
    return _contextAuditedRead.get()


def fnAssertContainerCommandAdmitted(sContainerId, sPrimitiveName):
    """Refuse arbitrary command execution without a carrier admission.

    Arbitrary command execution is ALWAYS mutating: the primitive
    cannot know whether the text it is handed reads or deletes, so it
    must assume the worse. The audited-read exemption is the one
    carve-out, and it is narrow by construction -- an adapter marks the
    context around its own exec, having built the command itself.

    Outside an enforced lane (background threads, CLI, direct library
    use) this is a no-op, the same deliberate remainder the write gate
    carries.
    """
    if fbInsideAuditedRead():
        return
    fnAssertContainerWriteAdmitted(sContainerId, sPrimitiveName)


def ftokenActivateAdmission(admission):
    """Push a minted admission onto the context; return the token."""
    if not isinstance(admission, MutationAdmission):
        raise MutationNotAdmittedError(
            "Only a carrier-minted MutationAdmission can be activated; "
            f"got {type(admission).__name__}."
        )
    return _contextActiveAdmissions.set(
        _contextActiveAdmissions.get() + (admission,),
    )


def fnDeactivateAdmission(token):
    """Pop an activated admission by restoring the context token."""
    _contextActiveAdmissions.reset(token)


def fadmissionActiveForContainerId(sContainerId, bRequireDurable=False):
    """Return the innermost live admission for a container id, or None."""
    for admission in reversed(_contextActiveAdmissions.get()):
        if admission.sContainerId != sContainerId:
            continue
        if bRequireDurable and not admission.bDurable:
            continue
        return admission
    return None


def _fnAssertAdmissionCurrent(admission, sContainerId, sPrimitiveName):
    """Raise when an admission's commit-time revalidation refuses it."""
    if admission.fnRevalidate is None:
        return
    if admission.fnRevalidate():
        return
    raise MutationNotAdmittedError(
        f"The admission for container '{sContainerId}' is stale at the "
        f"commit point of {sPrimitiveName}: its owner record was "
        "released, rebound, or rotated to a new generation after the "
        "request was authorized. Nothing was written."
    )


def fnAssertContainerWriteAdmitted(sContainerId, sPrimitiveName):
    """Refuse a container write in an enforced lane without admission.

    Outside an enforced lane (background threads, CLI, direct library
    use) this is a no-op — the deliberate, documented remainder.
    """
    if not fbLaneEnforced():
        return
    admission = fadmissionActiveForContainerId(sContainerId)
    if admission is None:
        raise MutationNotAdmittedError(
            f"{sPrimitiveName} on container '{sContainerId}' was "
            "attempted from a request lane without a commit-guard "
            "admission. Container mutations must go through the "
            "commit-guard carrier (design §8), never directly from a "
            "route."
        )
    _fnAssertAdmissionCurrent(admission, sContainerId, sPrimitiveName)


def fnAssertDurableExecAdmitted(sContainerId, sPrimitiveName):
    """Refuse a durable-task exec launch without a mode-(c) guard."""
    if not fbLaneEnforced():
        return
    admission = fadmissionActiveForContainerId(
        sContainerId, bRequireDurable=True,
    )
    if admission is None:
        raise MutationNotAdmittedError(
            f"{sPrimitiveName} on container '{sContainerId}' launches a "
            "durable container-side execution and was attempted without "
            "a carrier-minted mode-(c) durable-task guard (design §8)."
        )
    _fnAssertAdmissionCurrent(admission, sContainerId, sPrimitiveName)


def _fsDescribeQuarantiningRecord(sContainerName, sRecordId, dictRecord):
    """Return a refusal that names the operation that caused it.

    This used to say only that a record with some hash needed
    reconciliation. That sentence is the loudest thing in the log when
    a container is quarantined — it repeats once per refused request —
    and it pointed at nothing: the reader learned that something had
    failed earlier, not what.

    It cost an hour of a real investigation. One failed rename of
    ``state.json`` poisoned its record, and the twelve copies of this
    message that followed read as the primary failure, so the
    diagnosis started at the quarantine and worked outwards. The
    record already held the kind, the target and the timestamp; only
    the message was silent about them.

    The three fields are journal-native — an allowlisted kind, a
    bounded target string, an ISO stamp — so naming them leaks nothing
    the caller could not already ask the journal for, and the journal
    contract's ban on raw command text is untouched because no command
    text is stored to begin with.
    """
    sKind = dictRecord.get("sKind") or "unknown"
    sTarget = dictRecord.get("sTarget") or "an unrecorded target"
    sWhen = (
        dictRecord.get("sInFlightIso")
        or dictRecord.get("sPreparedIso")
        or ""
    )
    sSince = f", last recorded {sWhen}" if sWhen else ""
    return (
        f"Container '{sContainerName}' has a quarantined journal record "
        f"({sRecordId}): a '{sKind}' operation on '{sTarget}'"
        f"{sSince} was left unfinished, so no new operation may commit "
        "until it is reconciled. That operation is where the original "
        "failure is, not here. The researcher clears it by running "
        f"'vaibify reconcile {sContainerName}' on the host."
    )


def fnAssertOperationAdmittedByIdentity(
    sContainerName, sOperationId, dictHolderIdentity,
):
    """Gate one operation by IDENTITY against its own journal record.

    The rule (design §8, v10/v13): an operation proceeds iff its OWN
    operation id and holder identity match its record in the
    per-container set AND no record in the set is
    ``NEEDS_RECONCILIATION``. A different operation or holder, a
    malformed journal, or any poisoned record refuses it; the mere
    presence of OTHER records never refuses the operation's own record,
    so the carrier cannot deadlock on the record it just created — but
    a sitting owner cannot resume past a quarantined operation either.
    """
    dictOutcomeRead = operationJournal.fdictReadJournalOutcome(
        sContainerName,
    )
    if dictOutcomeRead["sReadState"] != "valid":
        raise MutationNotAdmittedError(
            f"The operation journal for container '{sContainerName}' is "
            f"{dictOutcomeRead['sReadState']} at the commit point "
            f"({dictOutcomeRead['sDetail'] or 'no record set exists'}); "
            "the operation refuses to proceed."
        )
    dictOperations = dictOutcomeRead["dictOperations"]
    for sRecordId, dictRecord in dictOperations.items():
        if dictRecord["sState"] == (
            operationJournal.S_OPERATION_STATE_NEEDS_RECONCILIATION
        ):
            raise MutationNotAdmittedError(
                _fsDescribeQuarantiningRecord(
                    sContainerName, sRecordId, dictRecord,
                )
            )
    dictOwnRecord = dictOperations.get(sOperationId)
    if dictOwnRecord is None:
        raise MutationNotAdmittedError(
            f"Operation {sOperationId} has no journal record in "
            f"container '{sContainerName}'; the commit point refuses an "
            "operation whose write-ahead record is missing."
        )
    for sIdentityKey, valueExpected in (dictHolderIdentity or {}).items():
        if dictOwnRecord.get(sIdentityKey) != valueExpected:
            raise MutationNotAdmittedError(
                f"Operation {sOperationId} presented a holder identity "
                f"({sIdentityKey}) that does not match its journal "
                f"record in container '{sContainerName}'; a different "
                "holder may not commit under this record."
            )


# ---------------------------------------------------------------------
# Journaled Docker exec glue for the create -> journal -> start split.
# ---------------------------------------------------------------------

def fdictBeginJournaledHostExec(sResourceName, sOperationLabel):
    """Prepare a ``host-exec`` journal record before any host launch.

    Unlike the Docker exec trio below, this does NOT require a durable
    admission: on the host there is no container to act as a backstop,
    so EVERY launch gets a write-ahead record — the quiescence claim
    ("every process vaibify started has exited") rests on the journal
    alone. ``sOperationLabel`` is a bounded operation name
    (``pipeline-step:A03``, ``git-status``), never command text; the
    journal's schema allowlist would refuse a command anyway.

    The ADMISSION gates (:func:`fnAssertContainerCommandAdmitted`,
    :func:`fnAssertDurableExecAdmitted`) still run separately at the
    primitive, so carrier enforcement is unchanged — this function is
    about the record, not the permission.
    """
    sOperationId = operationJournal.fsPrepareOperation(
        sResourceName, "host-exec", sOperationLabel,
    )
    return {
        "sContainerName": sResourceName,
        "sOperationId": sOperationId,
    }


def fnPromoteJournaledHostExec(dictHostExecHandle, iPid, iProcessGroup):
    """Persist the holder identity, then identity-gate before release.

    Called while the child is still suspended behind the launch gate,
    so the PID and process group are on disk BEFORE the command's first
    instruction runs — the host analogue of the Docker leg's
    create -> journal -> start split.
    """
    dictIdentity = {
        "iHolderPid": iPid,
        "iHolderProcessGroup": iProcessGroup,
    }
    operationJournal.fnPromoteOperationToInFlight(
        dictHostExecHandle["sContainerName"],
        dictHostExecHandle["sOperationId"], dictIdentity,
    )
    fnAssertOperationAdmittedByIdentity(
        dictHostExecHandle["sContainerName"],
        dictHostExecHandle["sOperationId"], dictIdentity,
    )


def fnSettleJournaledHostExec(dictHostExecHandle):
    """Settle the host-exec record once its process group proved empty.

    The caller is responsible for only settling after the group is
    proven quiet; an unsettleable record is left IN_FLIGHT so the
    journal's probe tier — the same recycle-proof PID + group-emptiness
    prover the helper kind uses — decides at the next resolution.
    """
    try:
        operationJournal.fnSettleOperation(
            dictHostExecHandle["sContainerName"],
            dictHostExecHandle["sOperationId"],
        )
    except operationJournal.OperationJournalError as error:
        logger.warning(
            "Could not settle host-exec journal record %s for project "
            "'%s': %s",
            dictHostExecHandle["sOperationId"],
            dictHostExecHandle["sContainerName"], error,
        )


def fdictBeginJournaledExec(sContainerId):
    """Prepare an exec journal record under the active durable guard.

    Returns ``None`` when no durable admission is active for the
    container (an unenforced lane), so unwired callers journal nothing.
    """
    admission = fadmissionActiveForContainerId(
        sContainerId, bRequireDurable=True,
    )
    if admission is None:
        return None
    return _fdictPrepareExecRecord(admission, sContainerId)


def fdictBeginJournaledCommandExec(sContainerId):
    """Prepare an exec record for a command a carrier mode admitted.

    The carrier's own record names the hub as its holder, and the hub's
    worker finishing proves nothing about a command it started: an exec
    whose caller gave up at a socket deadline keeps running in the
    container. A record of its own, written before the exec starts,
    gives that command an identity the exec probe can judge, whichever
    path later reconciles the container. An audited read changes
    nothing and is not journaled; a disposable container is destroyed
    with whatever it ran; an unenforced lane has no admission. Each of
    those returns ``None``, so the caller journals nothing.
    """
    admission = fadmissionFindCommandJournaling(sContainerId)
    if admission is None:
        return None
    return _fdictPrepareExecRecord(admission, sContainerId)


def fadmissionFindCommandJournaling(sContainerId):
    """Return the live admission whose commands are journaled, or None."""
    if fbInsideAuditedRead():
        return None
    admission = fadmissionActiveForContainerId(sContainerId)
    if admission is None or admission.sMode not in (
        _T_MODES_JOURNALING_EACH_COMMAND
    ):
        return None
    return admission


def _fdictPrepareExecRecord(admission, sContainerId):
    """Write the PREPARED exec record and return its handle."""
    sOperationId = operationJournal.fsPrepareOperation(
        admission.sContainerName, "exec", sContainerId,
    )
    return {
        "sContainerName": admission.sContainerName,
        "sOperationId": sOperationId,
        "admission": admission,
    }


def fnPromoteJournaledExec(dictExecHandle, sExecId):
    """Persist the real exec id, then identity-gate before exec_start.

    A refusal settles the record: the exec was created but never
    started, so nothing it names ever ran.
    """
    if dictExecHandle is None:
        return
    dictIdentity = {"sDockerExecId": sExecId}
    operationJournal.fnPromoteOperationToInFlight(
        dictExecHandle["sContainerName"],
        dictExecHandle["sOperationId"], dictIdentity,
    )
    try:
        fnAssertOperationAdmittedByIdentity(
            dictExecHandle["sContainerName"],
            dictExecHandle["sOperationId"], dictIdentity,
        )
    except MutationNotAdmittedError:
        fnSettleJournaledExec(dictExecHandle)
        raise
    dictExecHandle["admission"].dictLiveState[
        "setActiveExecOperationIds"
    ].add(dictExecHandle["sOperationId"])


def fsetActiveExecOperationIds(admission):
    """Return every exec record the admission's work has in flight.

    Includes ``sActiveExecOperationId``, which a start reservation sets
    directly for the one exec it owns.
    """
    dictLiveState = admission.dictLiveState
    setIds = set(dictLiveState.get("setActiveExecOperationIds") or ())
    if dictLiveState.get("sActiveExecOperationId"):
        setIds.add(dictLiveState["sActiveExecOperationId"])
    return setIds


def fnSettleJournaledExec(dictExecHandle):
    """Settle the exec record once the daemon reports the exec ended."""
    if dictExecHandle is None:
        return
    dictExecHandle["admission"].dictLiveState[
        "setActiveExecOperationIds"
    ].discard(dictExecHandle["sOperationId"])
    try:
        operationJournal.fnSettleOperation(
            dictExecHandle["sContainerName"],
            dictExecHandle["sOperationId"],
        )
    except operationJournal.OperationJournalError as error:
        logger.warning(
            "Could not settle exec journal record %s for container "
            "'%s': %s",
            dictExecHandle["sOperationId"],
            dictExecHandle["sContainerName"], error,
        )
