"""What each container-lifecycle route ACTUALLY does, audited one at a time.

``lifecycle-transaction`` is a FINDING, not a default. The migration plan
says so, and the stop route is why: it holds no lock, writes no journal
record, registers no durable work, and is invisible to an ownership
transfer -- none of the four things the name implies. A declaration
applied to the family because of what the family is called would have
recorded a transaction that does not exist.

So this file audits each lifecycle route individually and records what
was found. Each fact is asserted rather than described, because a note
in a docstring cannot notice when the code moves underneath it -- which
is also why the population below is resolved from the live application
rather than from a list somebody maintained by hand, and why this
summary carries no count. ``DICT_LIFECYCLE_AUDIT`` is the record;
``testEveryLifecycleRouteHasBeenAuditedIndividually`` is what keeps it
complete in both directions.

=============================  ====  =======  =========  ==========
route                          lock  journal  admission  transfer
=============================  ====  =======  =========  ==========
POST .../{sName}/stop          none  none     ambient    invisible
POST .../{sName}/start/cancel  part  marks    ambient    adopted
POST .../{sName}/settings      none  none     ambient    n/a (host)
POST .../{sName}/delete-envi.  none  reads    ambient    invisible
POST .../{sName}/reconcile     part  clears   ambient    refused
POST .../{sName}/restore-env.  none  none     ambient    n/a (host)
POST .../{sName}/config-patch  none  none     ambient    n/a (host)
DELETE /api/registry/{sName}   none  none     ambient    n/a (list)
=============================  ====  =======  =========  ==========

"ambient" is the same for all three and is not a property of the route:
``ContainerAwareRoute`` opens ``S_ADMISSION_MODE_REQUEST`` for every
authorized container-scoped request, so the primitive gate passes for
anything reached during it whether or not the route chose a mode. That
is the hole the migration exists to close, and it is recorded here so
that no lifecycle route can be read as already having chosen.

**The finding that cost the most to establish** is under
:func:`testTheTransferRefusalForACancellingTaskCannotFire`. The transfer
carries a refusal for "a durable task whose cancellation is in
progress". Nothing in the package ever moves a durable task out of the
``running`` state, so that branch is unreachable, and with it the
identical branch at the commit point and half of the durable task's own
commit-time check. It is coherent -- ``fdictRequestDurableTaskCancel``
is deliberately parked and refuses everything (AGENTS.md, known debt) --
but three guards that READ as live protection are not, and an audit that
credited the cancel route with a refusal that cannot fire would be
recording a protection nobody has.
"""

import ast
import inspect
import pathlib

import pytest

from vaibify.gui import routeScope
from vaibify.gui.appFactory import fappCreateHubApplication


PATH_REPOSITORY = pathlib.Path(__file__).resolve().parent.parent
PATH_PACKAGE = PATH_REPOSITORY / "vaibify"

# The audited facts, one entry per lifecycle route. Written by hand from
# reading the handler and everything it calls; every field is checked
# below against the source it describes.
DICT_LIFECYCLE_AUDIT = {
    ("POST", "/api/containers/{sName}/stop"): {
        "sHandler": "fdictStopContainer",
        "bHoldsMutationLock": False,
        "bWritesJournalRecord": False,
        "sTransfer": "invisible",
        "sFinding": (
            "None of the four. The handler runs _fnExecuteStop in a bare "
            "asyncio.to_thread: no mutation lock, no journal record, no "
            "durable registration. A transfer arriving mid-stop sees an "
            "unlocked container with no registered work and commits, so "
            "the departing session's stop lands in the successor's "
            "container. This is the plan's named example of why "
            "lifecycle-transaction is a finding rather than a default."
        ),
    },
    ("POST", "/api/containers/{sName}/start/cancel"): {
        "sHandler": "fresponseHandleCancelStartContainer",
        "bHoldsMutationLock": True,
        "bWritesJournalRecord": True,
        "sTransfer": "adopted",
        "sFinding": (
            "The only one with real machinery, and it is PARTIAL in a way "
            "worth naming. The mutation lock is held for the authorize-"
            "and-flag phase only; it is released before the launch is "
            "terminated and before the bounded wait for the start task to "
            "settle, so the longest part of a cancel runs unlocked. It "
            "writes no record of its own -- it marks the START "
            "operation's record CANCEL_REQUESTED, tolerating a race with "
            "the task's own settlement, because the task stays the single "
            "settler. A transfer during the cancel ADOPTS the running "
            "start; it does not refuse. The refusal that would seem to "
            "cover this case cannot fire -- see "
            "testTheTransferRefusalForACancellingTaskCannotFire."
        ),
    },
    ("POST", "/api/containers/{sName}/settings"): {
        "sHandler": "fdictSetContainerSettings",
        "bHoldsMutationLock": True,
        "bWritesJournalRecord": False,
        "sTransfer": "not-applicable",
        "sFinding": (
            "Classified container-lifecycle for AUTHORIZATION -- one "
            "session must not reconfigure a container another owns. Most "
            "of it rewrites vaibify.yml on the HOST, taking effect at the "
            "next start, so the transfer question does not arise. One "
            "branch does reach the running container: saving neverSleep "
            "starts or stops the session-lane keep-alive of a held, "
            "running container at once. That branch -- and only that "
            "branch -- takes the per-container mutation lock, because a "
            "save racing a concurrent claim of the same container could "
            "otherwise both spawn a session lane. No journal record: the "
            "keep-alive is a host process, not a container operation to "
            "quarantine, and the YAML write races two sessions over a "
            "file, which no container lock addresses."
        ),
    },
    ("POST", "/api/containers/{sName}/network/allow-host"): {
        "sHandler": "fdictAllowNetworkHost",
        "bHoldsMutationLock": False,
        "bWritesJournalRecord": False,
        "sTransfer": "not-applicable",
        "sFinding": (
            "Classified container-lifecycle for AUTHORIZATION on the "
            "settings route's terms -- one session must not widen the "
            "allowlist of a container another owns -- and refused to the "
            "agent lane by name, because an agent that could extend its "
            "own allowlist would have none. It rewrites allowedHosts in "
            "vaibify.yml on the HOST, taking effect at the next start, so "
            "it reaches no running container, takes no mutation lock and "
            "writes no journal record."
        ),
    },
    ("POST", "/api/containers/{sName}/config-patch"): {
        "sHandler": "fdictPatchBuildConfig",
        "bHoldsMutationLock": False,
        "bWritesJournalRecord": False,
        "sTransfer": "not-applicable",
        "sFinding": (
            "Classified container-lifecycle for AUTHORIZATION on the "
            "settings and restore-environment-name routes' terms -- one "
            "session must not rewrite the vaibify.yml another session's "
            "environment is built from -- and refused to the agent lane "
            "by name. It rewrites build-only fields in vaibify.yml on "
            "the HOST under the per-name lifecycle lock (bDryRun takes "
            "no lock and writes nothing) and reaches no running "
            "container, so there is no container mutation lock, no "
            "journal record and no transfer question."
        ),
    },
    ("POST", "/api/registry/{sName}/delete-environment"): {
        "sHandler": "fdictDeleteEnvironment",
        "bHoldsMutationLock": False,
        "bWritesJournalRecord": True,
        "sTransfer": "invisible",
        "sFinding": (
            "The stop route's finding, with a larger consequence and a "
            "much narrower door. No mutation lock, no durable "
            "registration, and the journal flag is mechanical "
            "reachability of the opposite kind to reconcile's: this "
            "route READS the journal, in the shared busy refusal, and "
            "writes nothing to it. A transfer arriving after the busy "
            "refusal has passed is invisible to the deletion exactly as "
            "it is to a stop, and here it would hand a successor a "
            "container that is being destroyed -- so the narrowness of "
            "the door is the protection, not the transaction. Four "
            "gates stand in front of it: a server-validated typed "
            "confirmation phrase carrying the environment's own name, "
            "the agent lane refused outright, host projects refused, "
            "and the three-axis busy refusal (in-process owner map, "
            "host flock, operation journal) with the caller's OWN "
            "session released through the lifecycle authority first. "
            "Closing the residual window needs the same thing the stop "
            "needs, and is the same open question."
        ),
    },
    ("DELETE", "/api/registry/{sName}"): {
        "sHandler": "fdictRemoveProject",
        "bHoldsMutationLock": False,
        "bWritesJournalRecord": False,
        "sTransfer": "not-applicable",
        "sFinding": (
            "Classified container-lifecycle for AUTHORIZATION, so a "
            "second browser session cannot take a project out of the "
            "list while another session holds its container's lease. "
            "It reaches no container: it rewrites the hub's project "
            "registry under the registry's own file lock, which is not "
            "the container mutation lock, and writes no journal "
            "record. The transfer question does not arise because "
            "nothing in the container is touched; the lease check is "
            "the whole protection, and an UNOWNED project stays "
            "removable."
        ),
    },
    ("POST", "/api/registry/{sName}/restore-environment-name"): {
        "sHandler": "fdictRestoreEnvironmentName",
        "bHoldsMutationLock": False,
        "bWritesJournalRecord": False,
        "sTransfer": "not-applicable",
        "sFinding": (
            "Classified container-lifecycle for AUTHORIZATION, on the "
            "rename's terms: it is the other remedy for a vaibify.yml "
            "that names the environment differently, and one session "
            "must not rewrite a file another session's environment is "
            "built from. It rewrites one line of vaibify.yml on the "
            "HOST and reaches no container, so there is no container "
            "mutation lock, no journal record and no transfer question. "
            "The arbitration is the per-name lifecycle lock, taken "
            "non-blocking around the read and the write, so a rename, "
            "start or containerization of the same name refuses it, or "
            "is refused, by name."
        ),
    },
    ("POST", "/api/registry/{sName}/rename"): {
        "sHandler": "fdictRenameEnvironment",
        "bHoldsMutationLock": False,
        "bWritesJournalRecord": True,
        "sTransfer": "refused",
        "sFinding": (
            "No container mutation lock, because there is no running "
            "container to mutate: a rename is refused unless the "
            "environment is stopped. The journal flag is the deletion's "
            "mechanical reachability: the route READS the operation "
            "journal in the shared busy refusal and writes nothing to "
            "it; the rename keeps its own journal under pendingRenames, "
            "which is how startup recovery rolls it back or forward. "
            "The arbitration is the per-name lifecycle lock on BOTH "
            "names and then both session flocks, taken by the hub-owned "
            "transaction before its first write and held to the end, "
            "with the checks run again under them. A claim, a start or "
            "a transfer of either name meets a held lifecycle lock or "
            "flock and is refused; one arriving after the transaction "
            "settles meets a start gate that refuses while a rename is "
            "still pending."
        ),
    },
    ("POST", "/api/registry/{sName}/reconcile"): {
        "sHandler": "fdictReconcileQuarantine",
        "bHoldsMutationLock": True,
        "bWritesJournalRecord": True,
        "sTransfer": "refused",
        "sFinding": (
            "The dashboard face of `vaibify reconcile`, and both flags "
            "need their finding. The lock is held on the HELD-HUB path "
            "only: fdictReconcileHeldContainer takes the container-"
            "mutation lock with a bounded wait for the whole prove-and-"
            "clear; the crash-time path runs precisely when this hub "
            "holds no flock for the name, so there is no in-process "
            "owner to race and the exclusive RECONCILIATION flock is "
            "the arbitration instead. The journal flag is mechanical "
            "reachability: the route CLEARS records (guarded by the "
            "expected ids the modal showed) and never writes one. A "
            "transfer cannot land mid-reconcile: a quarantined "
            "container refuses claims and transfers outright, and on "
            "the held path the mutation lock is additionally held."
        ),
    },
}


def _flistResolveLifecycleRoutes():
    """Return the live application's container-lifecycle routes."""
    app = fappCreateHubApplication()
    listResolved = []
    for route in app.routes:
        setMethods = getattr(route, "methods", None)
        if setMethods is None:
            continue
        dictScope = routeScope.fdictResolveRouteScope(
            setMethods, route.path, route.endpoint,
        )
        if dictScope is None:
            continue
        if dictScope["sScope"] != routeScope.S_SCOPE_CONTAINER_LIFECYCLE:
            continue
        for sMethod in sorted(setMethods):
            listResolved.append(
                ((sMethod, route.path), route.endpoint),
            )
    return listResolved


def _fsReachableSource(fnEndpoint, listExtraCallables):
    """Return the handler's source plus that of the callables it drives.

    A lock taken one call down is still a lock the route holds, and the
    lifecycle handlers are all two or three lines that delegate. Reading
    only the handler would report every one of them as holding nothing.
    """
    listSources = [inspect.getsource(fnEndpoint)]
    for fnCallable in listExtraCallables:
        listSources.append(inspect.getsource(fnCallable))
    return "\n".join(listSources)


def _flistCallablesBehind(tRoute):
    """Return the functions each audited handler delegates its work to."""
    from vaibify.config import reconciliation, registryManager
    from vaibify.gui import (
        buildConfigPatch, environmentDeletion, environmentNameAgreement,
        environmentRename, hostControlChannel, registryRoutes,
        startReservation,
    )
    from vaibify.gui.routes import configPatchRoutes
    dictBehind = {
        ("POST", "/api/containers/{sName}/stop"): [
            registryRoutes._fnExecuteStop,
        ],
        ("POST", "/api/containers/{sName}/start/cancel"): [
            startReservation.ftCancelStart,
            startReservation._ftMarkCancelRequested,
        ],
        ("POST", "/api/containers/{sName}/settings"): [
            registryRoutes._fbApplyAgentAutoUpdate,
            registryRoutes._fnUpdateYamlScalarField,
        ],
        ("POST", "/api/containers/{sName}/network/allow-host"): [
            registryRoutes._flistAllowHost,
            registryRoutes._fnAppendYamlListItem,
        ],
        ("POST", "/api/containers/{sName}/config-patch"): [
            configPatchRoutes._fdictRunBuildConfigPatch,
            buildConfigPatch.fdictApplyBuildConfigPatch,
        ],
        ("DELETE", "/api/registry/{sName}"): [
            registryManager.fnRemoveProject,
        ],
        ("POST", "/api/registry/{sName}/delete-environment"): [
            registryRoutes._fnRefuseBusyProject,
            # The journal READ moved out of the busy check on
            # 2026-09-16, when its third axis gained a bounded wait for
            # a record to settle. The route still reaches the journal;
            # without this entry the reachable source no longer
            # mentions it and the audit reads as "writes no journal
            # record", which would be a finding that quietly stopped
            # being true because a helper was extracted.
            registryRoutes._fbWaitForJournalToSettle,
            registryRoutes._fnReleaseCallerOwnedSession,
            environmentDeletion.fdictDeleteEnvironment,
            environmentDeletion._fbRemoveContainer,
        ],
        ("POST", "/api/registry/{sName}/rename"): [
            registryRoutes._fnRefuseBusyProject,
            registryRoutes._fbWaitForJournalToSettle,
            registryRoutes._fnReleaseCallerOwnedSession,
            environmentRename.fnRunRenameTransaction,
            environmentRename._ftReserve,
        ],
        ("POST", "/api/registry/{sName}/restore-environment-name"): [
            environmentNameAgreement.fdictRestoreRegisteredName,
        ],
        ("POST", "/api/registry/{sName}/reconcile"): [
            hostControlChannel.fdictReconcileHeldContainer,
            reconciliation.fdictReconcileCrashTimeJournal,
            reconciliation.fnCleanupAndClearProvenRecords,
        ],
    }
    return dictBehind[tRoute]


# ---------------------------------------------------------------------
# The audit is complete and stays complete.
# ---------------------------------------------------------------------

@pytest.mark.falsification
def testEveryLifecycleRouteHasBeenAuditedIndividually():
    """A new lifecycle route must be audited, not inherited into.

    Fail-closed in both directions. The population is resolved from the
    live app rather than from a maintained list, so a route that acquires
    the lifecycle scope arrives here whatever anyone remembered to write
    down.

    Kills: adding a container-lifecycle route without auditing it.
    """
    setLive = {tRoute for tRoute, _ in _flistResolveLifecycleRoutes()}
    assert setLive == set(DICT_LIFECYCLE_AUDIT), (
        f"unaudited lifecycle routes: {sorted(setLive - set(DICT_LIFECYCLE_AUDIT))}; "
        f"audited routes that no longer exist: "
        f"{sorted(set(DICT_LIFECYCLE_AUDIT) - setLive)}"
    )


def testEachAuditedRouteResolvesToTheHandlerItNames():
    """The audit describes the handler that actually serves the path."""
    for tRoute, fnEndpoint in _flistResolveLifecycleRoutes():
        assert fnEndpoint.__name__ == DICT_LIFECYCLE_AUDIT[tRoute][
            "sHandler"
        ], f"{tRoute} is served by {fnEndpoint.__name__}"


@pytest.mark.falsification
def testTheRecordedLockAndJournalFactsMatchTheSource():
    """Each recorded fact is checked against the code it describes.

    The stop route's four "no"s are the reason this file exists, so they
    are asserted rather than asserted-about: if somebody gives the stop
    route a mutation lock, this fails and the audit gets re-read, which
    is the correct outcome for a finding that has stopped being true.

    Kills: recording a lock or a journal write that the route does not
    perform, in either direction.
    """
    listMismatches = []
    for tRoute, fnEndpoint in _flistResolveLifecycleRoutes():
        dictAudit = DICT_LIFECYCLE_AUDIT[tRoute]
        sSource = _fsReachableSource(
            fnEndpoint, _flistCallablesBehind(tRoute),
        )
        bLock = "flockContainerMutationForAppState" in sSource
        bJournal = (
            "operationJournal." in sSource
            or "_fnRequestJournalCancelQuietly" in sSource
        )
        if bLock != dictAudit["bHoldsMutationLock"]:
            listMismatches.append((tRoute, "lock", bLock))
        if bJournal != dictAudit["bWritesJournalRecord"]:
            listMismatches.append((tRoute, "journal", bJournal))
    assert listMismatches == [], (
        f"the audit disagrees with the source it describes: "
        f"{listMismatches}. Re-read the route and update the finding; do "
        f"not edit the flag to match."
    )


def testEveryLifecycleRouteRunsOnTheAmbientAdmission():
    """None of the three has chosen a carrier mode; the record says so.

    The lifecycle scope is inside _SET_AUTHORIZED_CONTAINER_SCOPES, so
    ContainerAwareRoute opens a generic request admission for each of
    these routes -- the same one every other authorized container route
    gets. Recorded because "lifecycle-transaction" invites the reading
    that these routes already carry their own authority, and they do not.
    """
    assert routeScope.S_SCOPE_CONTAINER_LIFECYCLE in (
        routeScope._SET_AUTHORIZED_CONTAINER_SCOPES
    ), (
        "the lifecycle scope left the authorized set, so these routes no "
        "longer get the ambient admission this audit recorded"
    )


@pytest.mark.falsification
def testTheTransferRefusalForACancellingTaskCannotFire():
    """A documented refusal that no state transition can reach.

    ``sessionLifecycle`` refuses a transfer when a durable task's
    ``sState != "running"``, naming "cancellation in progress". The same
    comparison guards the commit point and half of the durable task's own
    commit-time currency check. Nothing in vaibify/ ever ASSIGNS that
    field: it is initialised to "running" on the dataclass and never
    written again, so all three branches are unreachable.

    Coherent rather than broken -- fdictRequestDurableTaskCancel is
    deliberately parked and refuses everything, because Python cannot
    interrupt a worker in asyncio.to_thread -- but three guards that read
    as live protection are not, and the cancel route's audit must not
    credit itself with a refusal that cannot fire.

    This test PINS the finding. It fails the moment somebody writes the
    field, which is exactly when the audit above needs re-reading.

    Kills: writing DurableTaskRecord.sState anywhere in vaibify/ without
    revisiting the lifecycle audit.
    """
    listAssignments = []
    for pathModule in PATH_PACKAGE.rglob("*.py"):
        if "__pycache__" in pathModule.parts:
            continue
        for nodeAssign in ast.walk(ast.parse(pathModule.read_text())):
            listTargets = []
            if isinstance(nodeAssign, ast.Assign):
                listTargets = nodeAssign.targets
            elif isinstance(nodeAssign, ast.AugAssign):
                listTargets = [nodeAssign.target]
            for nodeTarget in listTargets:
                if not isinstance(nodeTarget, ast.Attribute):
                    continue
                if nodeTarget.attr != "sState":
                    continue
                sBase = getattr(nodeTarget.value, "id", "")
                if "Task" not in sBase:
                    continue
                listAssignments.append(
                    f"{pathModule.relative_to(PATH_REPOSITORY)}:"
                    f"{nodeAssign.lineno}"
                )
    assert listAssignments == [], (
        f"a durable task's sState is now written at {listAssignments}, so "
        f"the transfer's cancellation refusal may finally be reachable. "
        f"Re-read DICT_LIFECYCLE_AUDIT for the start/cancel route: its "
        f"transfer behaviour was recorded as 'adopted' precisely because "
        f"that refusal could not fire."
    )
