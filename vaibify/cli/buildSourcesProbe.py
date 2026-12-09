"""Ask the servers a build downloads from whether they are answering.

On 2026-12-09 a rebuild stopped because snapshot.ubuntu.com answered
503, and the service flapped for hours: the useful question was "is it
back?", and nothing could ask it. This module asks, for every server a
build of the project downloads from: Ubuntu's snapshot archive, PyPI,
the base image's registry, and each declared repository's host.

The 2026-09-10 network ruling governs it (``doctorNetwork``): only
hosts the project already depends on, and only when the researcher
asked -- ``vaibify doctor --online``, or the failure card's "Check
whether it's back". Never from a poll. Each request is an anonymous
``HEAD`` of a fixed path or a host root, so it carries no credentials
and names nothing of the project. A server that answers at all -- a 401
from a registry included -- is answering; a 5xx is answering with
errors; no answer is unreachable, which may be this computer's network
rather than the server.
"""

import re
import urllib.error
import urllib.request
from datetime import datetime, timezone
from urllib.parse import urlsplit


__all__ = [
    "S_STATE_ANSWERING", "S_STATE_ERRORS", "S_STATE_UNREACHABLE",
    "flistBuildSourceUrls", "fdictProbeOneSource", "flistProbeBuildSources",
]

F_PROBE_TIMEOUT_SECONDS = 10.0
S_STATE_ANSWERING = "answering"
S_STATE_ERRORS = "errors"
S_STATE_UNREACHABLE = "unreachable"

_S_SNAPSHOT_HOST = "snapshot.ubuntu.com"
_S_SNAPSHOT_RELEASE = (
    "https://snapshot.ubuntu.com/ubuntu/{sSnapshot}/dists/noble/Release")
_S_PYPI_HOST = "pypi.org"
_S_PYPI_INDEX = "https://pypi.org/simple/"
_S_DOCKER_HUB_REGISTRY = "registry-1.docker.io"
_RE_SCP_LIKE_REMOTE = re.compile(r"^[\w.-]+@(?P<sHost>[\w.-]+):")


def fsRegistryHostForImage(sImageReference):
    """Return the registry host that serves an image reference.

    The first path component names a registry only when it looks like a
    host (a dot, a port, or ``localhost``); anything else is Docker Hub,
    whose API answers at ``registry-1.docker.io``.
    """
    sFirst = (sImageReference or "").split("/", 1)[0]
    if "/" in (sImageReference or "") and (
            "." in sFirst or ":" in sFirst or sFirst == "localhost"):
        return sFirst
    return _S_DOCKER_HUB_REGISTRY


def _fsRepositoryHost(sUrl):
    """Return a repository URL's host, for https and scp-like remotes alike."""
    matchScp = _RE_SCP_LIKE_REMOTE.match(sUrl or "")
    if matchScp:
        return matchScp.group("sHost")
    return urlsplit(sUrl or "").hostname or ""


def flistBuildSourceUrls(config):
    """Return ``(sHost, sUrl)`` for every server a build of ``config`` reads."""
    from vaibify.docker.imageBuilder import (
        _fsResolveBaseImage, fsArchiveSnapshotForBuild,
    )
    sRegistry = fsRegistryHostForImage(_fsResolveBaseImage(config))
    listSources = [
        (_S_SNAPSHOT_HOST, _S_SNAPSHOT_RELEASE.format(
            sSnapshot=fsArchiveSnapshotForBuild())),
        (_S_PYPI_HOST, _S_PYPI_INDEX),
        (sRegistry, f"https://{sRegistry}/v2/"),
    ]
    for dictRepository in getattr(config, "listRepositories", None) or []:
        sHost = _fsRepositoryHost(dictRepository.get("url", ""))
        if sHost:
            listSources.append((sHost, f"https://{sHost}/"))
    return list(dict.fromkeys(listSources))


def fdictProbeOneSource(sHost, sUrl, fnOpen=None):
    """Send one anonymous HEAD and say how the server answered."""
    fnOpen = fnOpen or urllib.request.urlopen
    dictAnswer = {"sHost": sHost, "sUrl": sUrl, "iStatus": 0,
                  "sCheckedIso": datetime.now(timezone.utc).isoformat(
                      timespec="seconds")}
    try:
        with fnOpen(urllib.request.Request(sUrl, method="HEAD"),
                    timeout=F_PROBE_TIMEOUT_SECONDS) as responseHead:
            dictAnswer["iStatus"] = int(getattr(responseHead, "status", 200))
    except urllib.error.HTTPError as errorHttp:
        dictAnswer["iStatus"] = int(errorHttp.code)
    except (urllib.error.URLError, OSError) as errorNetwork:
        dictAnswer["sReason"] = str(getattr(errorNetwork, "reason", errorNetwork))
    return _fdictClassifyAnswer(dictAnswer)


def _fdictClassifyAnswer(dictAnswer):
    """Add ``sState`` and the ``sSummary`` a page or a report shows."""
    iStatus = dictAnswer["iStatus"]
    if not iStatus:
        dictAnswer.update(sState=S_STATE_UNREACHABLE,
                          sSummary="could not be reached")
    elif iStatus >= 500:
        dictAnswer.update(sState=S_STATE_ERRORS,
                          sSummary=f"still answering {iStatus}")
    else:
        dictAnswer.update(sState=S_STATE_ANSWERING,
                          sSummary="answering normally")
    return dictAnswer


def flistProbeBuildSources(config, fnOpen=None):
    """Probe every build source of ``config``; one answer per source."""
    return [
        fdictProbeOneSource(sHost, sUrl, fnOpen)
        for sHost, sUrl in flistBuildSourceUrls(config)
    ]
