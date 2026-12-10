"""Whether a container's vaibify tools are the ones this hub ships.

Since the tools tier (2026-12-09) an image records the fingerprint of
the tools it installs (``vaibify-tools-sha256``), and that label is the
answer: different from the installed vaibify's fingerprint is stale.
An image built before the tier carries no such label, and for it the
older signal below still decides.

``vaibify-do`` is baked into the container image when it is built, so a
container keeps the client it was built with however many times vaibify
is upgraded on the host. A client fix therefore reaches no existing
container until its image is rebuilt, and nothing else records which
client an image carries: the recipe fingerprint covers the Dockerfile
texts and the configuration fingerprint covers ``vaibify.yml``.

The client sends the sha256 of its own file on every call, and the hub
compares it with the sha256 of the ``vaibify-do`` it ships. A different
digest, or none at all (a client older than the digest itself), is
stale. The action still runs; the agent is told to ask for a rebuild.
The presented digest is untrusted text, so it is only ever compared for
equality -- never echoed, logged or stored.
"""

import functools
import hashlib
import logging

from .. import resources

__all__ = [
    "S_CLIENT_DIGEST_HEADER",
    "S_CLIENT_DIGEST_QUERY",
    "S_CLIENT_WARNING_HEADER",
    "S_STALE_CLIENT_WARNING",
    "fsShippedClientDigest",
    "fbClientIsStale",
    "fsInstalledToolsFingerprint",
    "fbContainerToolsAreStale",
    "fsStaleClientWarning",
    "fsStaleClientWarningForSocket",
    "S_STALE_CLIENT_NOTICE",
    "fnNoticeStaleClientOnce",
]

logger = logging.getLogger("vaibify")

S_CLIENT_DIGEST_HEADER = "X-Vaibify-Client-Digest"
S_CLIENT_DIGEST_QUERY = "sClientDigest"
S_CLIENT_WARNING_HEADER = "X-Vaibify-Client-Warning"
S_VAIBIFY_DO_FILENAME = "vaibifyDo.py"
S_STALE_CLIENT_WARNING = (
    "This container's vaibify tools are older than the installed vaibify; "
    "ask the researcher to choose Update vaibify tools on the Rebuild "
    "menu, which keeps the environment and Level 3."
)
S_STALE_CLIENT_NOTICE = (
    "This container's vaibify tools are older than the installed vaibify. "
    "Update vaibify tools (Rebuild menu) to refresh them; your environment "
    "and Level 3 are kept."
)
S_STALE_CLIENT_NOTICE_KEY = "stale-vaibify-do"


@functools.lru_cache(maxsize=1)
def fsShippedClientDigest():
    """Return the sha256 of the packaged ``vaibify-do``, once per process.

    Returns "" when the packaged file cannot be read, so a broken
    installation cannot turn every agent request into a server error.
    """
    try:
        pathClient = (
            resources.fpathContainerImageRoot() / S_VAIBIFY_DO_FILENAME
        )
        return hashlib.sha256(pathClient.read_bytes()).hexdigest()
    except OSError as errorRead:
        logger.warning(
            "Cannot read the packaged vaibify-do (%s); stale in-container "
            "clients will not be reported", errorRead,
        )
        return ""


def fbClientIsStale(sPresentedDigest):
    """Return True when a presented client digest is not the shipped one.

    A missing digest is stale: only a client older than the digest
    itself omits it. When the hub cannot read its own copy it cannot
    judge, and says nothing.
    """
    sShippedDigest = fsShippedClientDigest()
    if not sShippedDigest:
        return False
    return sPresentedDigest != sShippedDigest


@functools.lru_cache(maxsize=1)
def fsInstalledToolsFingerprint():
    """Return the installed vaibify's tools fingerprint, once per process.

    "" when the packaged tools cannot be read, so a broken installation
    reports nothing rather than calling every container stale.
    """
    from vaibify.docker.vaibifyToolsTier import fsComputeVaibifyToolsFingerprint
    try:
        return fsComputeVaibifyToolsFingerprint()
    except Exception as errorRead:  # noqa: BLE001 -- judge nothing
        logger.warning("Cannot fingerprint the packaged tools (%s)", errorRead)
        return ""


# A container's image never changes, so its label is read once per ID.
_DICT_TOOLS_LABEL_BY_CONTAINER = {}


def fsReadContainerToolsFingerprint(dictCtx, sContainerId):
    """Return the tools label of a container's image; "" absent, None unread."""
    from vaibify.docker.vaibifyToolsTier import S_TOOLS_FINGERPRINT_LABEL
    if sContainerId in _DICT_TOOLS_LABEL_BY_CONTAINER:
        return _DICT_TOOLS_LABEL_BY_CONTAINER[sContainerId]
    try:
        containerRead = dictCtx["docker"].fcontainerGetById(sContainerId)
        dictLabels = (containerRead.attrs.get("Config") or {}).get(
            "Labels") or {}
    except Exception:  # noqa: BLE001 -- unread decides nothing
        return None
    sLabel = str(dictLabels.get(S_TOOLS_FINGERPRINT_LABEL) or "")
    _DICT_TOOLS_LABEL_BY_CONTAINER[sContainerId] = sLabel
    return sLabel


def fbContainerToolsAreStale(dictCtx, sContainerId, sPresentedDigest):
    """True when the container's tools are older than the installed vaibify's.

    The image's tools label answers when it carries one; otherwise the
    agent's presented client digest does, as before the tools tier.
    """
    sLabel = None
    if dictCtx and dictCtx.get("docker") is not None and sContainerId:
        sLabel = fsReadContainerToolsFingerprint(dictCtx, sContainerId)
    if sLabel:
        sInstalled = fsInstalledToolsFingerprint()
        return bool(sInstalled) and sLabel != sInstalled
    return fbClientIsStale(sPresentedDigest)


def fsStaleClientWarning(sPresentedDigest, dictCtx=None, sContainerId=""):
    """Return the warning for stale tools, or "" for current ones."""
    if fbContainerToolsAreStale(dictCtx, sContainerId, sPresentedDigest):
        return S_STALE_CLIENT_WARNING
    return ""


def fsStaleClientWarningForSocket(websocket):
    """Return the warning for an agent's pipeline socket, or "".

    Only the agent lane carries a client: the researcher's browser
    socket is never warned, whatever its query says.
    """
    from . import serverMiddleware

    if not serverMiddleware.fbRequestRidesAgentLane(websocket):
        return ""
    dictCtx = getattr(websocket.app.state, "dictRouteContext", None)
    sContainerId = websocket.path_params.get("sContainerId", "")
    sWarning = fsStaleClientWarning(
        websocket.query_params.get(S_CLIENT_DIGEST_QUERY, ""),
        dictCtx, sContainerId,
    )
    if sWarning:
        fnNoticeStaleClientOnce(dictCtx, sContainerId)
    return sWarning


def fnNoticeStaleClientOnce(dictCtx, sContainerId):
    """Tell the researcher once per container that its client is stale.

    The agent is warned on every call; the researcher, who is the one
    who can rebuild, is told once per hub process rather than toasted
    on every agent request.
    """
    from . import researcherNotices

    if dictCtx is None or not sContainerId:
        return
    researcherNotices.fnQueueResearcherNoticeOnce(
        dictCtx, sContainerId, S_STALE_CLIENT_NOTICE_KEY,
        researcherNotices.S_NOTICE_LEVEL_WARNING, S_STALE_CLIENT_NOTICE,
    )
