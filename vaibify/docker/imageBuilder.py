"""Build Docker images with deterministic overlay ordering."""

import re
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

from vaibify.config.projectConfig import fbBaseImageUsesDockerfilePin
from vaibify.docker.buildKitRequirement import (
    BuildKitRequiredError,
    flistDescribeBuildKitSyntaxInFile,
)

from . import fnRunDockerCommand


_I_BUILD_STDERR_TAIL_LINES = 50
_F_BUILD_SILENCE_NOTICE_SECONDS = 600.0


def fbBuildxAvailable():
    """Return True if `docker buildx` is installed and functional."""
    try:
        processResult = subprocess.run(
            ["docker", "buildx", "version"],
            capture_output=True,
        )
        return processResult.returncode == 0
    except FileNotFoundError:
        return False


def _fnRaiseBuildKitRequired(sDockerfile, listSyntax):
    raise BuildKitRequiredError(
        sDockerfile, listSyntax, _fsDescribeBuildxInstallHere())


def fnRefuseWhenBuildKitIsNeeded(sDockerfile):
    """Raise ``BuildKitRequiredError`` when only buildx can build this file.

    The Dockerfile is read first, so a machine that needs no buildx
    pays for no ``docker buildx version`` probe.
    """
    listSyntax = flistDescribeBuildKitSyntaxInFile(sDockerfile)
    if listSyntax and not fbBuildxAvailable():
        _fnRaiseBuildKitRequired(sDockerfile, listSyntax)


def flistChainDockerfiles(config, sDockerDir):
    """Return every Dockerfile a build of ``config`` reads, base first."""
    return [str(Path(sDockerDir) / "Dockerfile")] + [
        _fsResolveOverlayDockerfile(sOverlayName, sDockerDir)
        for sOverlayName in flistBuildChainOverlays(config)
    ]


def fnRefuseWhenChainNeedsBuildKit(config, sDockerDir):
    """Raise ``BuildKitRequiredError`` when any stage of the chain needs buildx.

    The check the build makes stage by stage, made for the whole chain
    before anything starts, so a refusal never arrives an hour in.
    """
    for sDockerfile in flistChainDockerfiles(config, sDockerDir):
        fnRefuseWhenBuildKitIsNeeded(sDockerfile)


def _flistBuildPrefix(sDockerfile=""):
    """Return the docker build command prefix, preferring buildx.

    When buildx is absent the fallback is the legacy builder, and
    Docker itself prints a deprecation warning about it -- with no
    indication of whose decision it was or what to do. A researcher
    reasonably reads that as vaibify shipping something deprecated
    (live report, 2026-08-21), so the fallback announces itself and
    names the fix. A Dockerfile the legacy builder cannot build is
    refused here, before Docker runs, rather than failing in Docker's
    words or building something else.
    """
    if fbBuildxAvailable():
        return ["docker", "buildx", "build"]
    listSyntax = flistDescribeBuildKitSyntaxInFile(sDockerfile)
    if listSyntax:
        _fnRaiseBuildKitRequired(sDockerfile, listSyntax)
    fnEmitBuildLine(
        "[vaib] docker buildx is not installed on this machine, so "
        "this build uses Docker's legacy builder -- that is where the "
        "DEPRECATED warning below comes from. The build does not need "
        "buildx; vaibify prefers it whenever it is present. To install "
        f"it: {_fsDescribeBuildxInstallHere()}, or run "
        "`vaibify setup-docker`, which checks this machine first.\n"
    )
    return ["docker", "build"]


def _fsDescribeBuildxInstallHere():
    """Name the buildx install for the package manager this machine has."""
    from vaibify.install.runtimeSetupFacts import T_PROBED_COMMANDS
    from vaibify.install.runtimeSetupPlan import fsDescribeBuildxInstall
    return fsDescribeBuildxInstall({
        "sPlatform": sys.platform,
        "listCommands": [
            sCommand for sCommand in T_PROBED_COMMANDS
            if shutil.which(sCommand)],
    })


_LIST_OVERLAY_ORDER = [
    "gpu",
    "jupyter",
    "rlang",
    "julia",
    "database",
    "dvc",
    "nestedSampling",
    "tools",
    "node",
    "uv",
    "claude",
    "codex",
    "gemini",
    "antigravity",
    "opencode",
    "cline",
    "openhands",
    "pi",
]

_DICT_OVERLAY_DOCKERFILE_MAP = {
    "jupyter": "Dockerfile.jupyter",
    "rlang": "Dockerfile.rlang",
    "julia": "Dockerfile.julia",
    "database": "overlays/database.dockerfile",
    "dvc": "overlays/dvc.dockerfile",
    "nestedSampling": "overlays/nestedSampling.dockerfile",
    "tools": "Dockerfile.tools",
    "gpu": "overlays/gpu.dockerfile",
    "claude": "Dockerfile.claude",
    "codex": "Dockerfile.codex",
    "gemini": "Dockerfile.gemini",
    "antigravity": "Dockerfile.antigravity",
    "node": "Dockerfile.node",
    "uv": "Dockerfile.uv",
    "opencode": "Dockerfile.opencode",
    "cline": "Dockerfile.cline",
    "openhands": "Dockerfile.openhands",
    "pi": "Dockerfile.pi",
}

# Overlays whose Intel build cannot run under qemu, so an Intel image
# stacked on an ARM daemon installs their ARM build instead, which the
# daemon's ARM kernel runs natively inside the Intel image.
_DICT_ARM_ON_INTEL_OVERLAY_DOCKERFILE_MAP = {
    "claude": "Dockerfile.claudeArmOnIntel",
}

# Every overlay is one of three kinds, and a project containerized from
# the author's PINNED image treats them differently: AGENT overlays may
# be stacked onto an obtained base as additions, BASE overlays change the
# environment the author pinned and are fixed by it, and PREREQUISITE
# overlays ride in only because an agent needs them. The classification
# is total over `_LIST_OVERLAY_ORDER`, and a test fails when an overlay
# is added without being classified.
T_AGENT_OVERLAY_NAMES = (
    "claude", "codex", "gemini", "antigravity", "opencode", "cline",
    "openhands", "pi",
)
# The command each agent overlay installs. Most install a binary named
# after the overlay; Antigravity's installer provides ``agy``. Read by
# the provenance capture and by the remnant scanner, which flags a
# session running any of these for confirmation before it is ended.
DICT_AGENT_COMMANDS = {
    sAgent: sAgent for sAgent in T_AGENT_OVERLAY_NAMES
}
DICT_AGENT_COMMANDS["antigravity"] = "agy"

T_BASE_OVERLAY_NAMES = (
    "gpu", "jupyter", "rlang", "julia", "database", "dvc", "nestedSampling",
)
T_PREREQUISITE_OVERLAY_NAMES = ("node", "uv")
# vaibify's own files (Dockerfile.tools): never part of the environment
# a result is computed in, never selected by a feature, always built.
T_TOOLS_OVERLAY_NAMES = ("tools",)

_GPU_BASE_IMAGE = "nvidia/cuda:12.2.0-devel-ubuntu22.04"

_DICT_FEATURE_TO_OVERLAY = {
    "bJupyter": "jupyter",
    "bRLanguage": "rlang",
    "bJulia": "julia",
    "bDatabase": "database",
    "bDvc": "dvc",
    "bNestedSampling": "nestedSampling",
    "bGpu": "gpu",
    "bClaude": "claude",
    "bCodex": "codex",
    "bGemini": "gemini",
    "bAntigravity": "antigravity",
    "bOpenCode": "opencode",
    "bCline": "cline",
    "bOpenHands": "openhands",
    "bPi": "pi",
}


def fnBuildImage(config, sDockerDir, bNoCache=False, sTagPrefix=""):
    """Build base image then apply overlay Dockerfiles in fixed order.

    Parameters
    ----------
    config : ProjectConfig
        Validated project configuration.
    sDockerDir : str
        Path to the directory containing Dockerfiles.
    bNoCache : bool
        If True, pass --no-cache to docker build.
    Every stage is labelled with what IT holds -- the overlays built
    into it so far and the fingerprint of the texts that built it --
    never with the whole chain's. The stage below the first coding
    agent is the environment a researcher publishes, and a reproducer
    later proves what it holds by exactly these labels. Every stage
    that installs an agent or an agent's prerequisite also names that
    agent-free stage's image ID, which is how the envelope finds it.

    ``sTagPrefix`` names every tag of the chain: empty for the live tags,
    ``S_STAGED_TAG_PREFIX`` for a build beside a running container,
    whose final image is ``<name>:next`` instead of ``<name>:latest``.
    """
    sProjectName = config.sProjectName
    listOverlays = flistBuildChainOverlays(config)
    fnBuildBase(
        config, sDockerDir, bNoCache,
        sRecipeFingerprint=_fsComputeChainFingerprint(sDockerDir, []),
        listOverlays=[], sTagPrefix=sTagPrefix,
    )
    sPreviousTag = sTagPrefix + "base"
    dictStamps = {"sEnvironmentImageId": "", "sToolsImageId": ""}
    for iIndex, sOverlayName in enumerate(listOverlays):
        _fnNoteTheTiersBelow(sProjectName, sOverlayName, sPreviousTag,
                             dictStamps)
        listStageOverlays = listOverlays[:iIndex + 1]
        fnApplyOverlay(
            sProjectName, sOverlayName, sDockerDir,
            sPreviousTag, bNoCache,
            sRecipeFingerprint=_fsComputeChainFingerprint(
                sDockerDir, listStageOverlays,
            ),
            listOverlays=listStageOverlays,
            sEnvironmentImageId=dictStamps["sEnvironmentImageId"],
            sTagPrefix=sTagPrefix,
            listExtraLabelArguments=flistToolsLabelArguments(
                sOverlayName, dictStamps["sToolsImageId"]),
        )
        sPreviousTag = sTagPrefix + sOverlayName
    _fnTagFinalImage(sProjectName, sPreviousTag, fsFinalTag(sTagPrefix))
    _fnPruneDanglingImages()


def _fnNoteTheTiersBelow(sProjectName, sOverlayName, sPreviousTag, dictStamps):
    """Record the environment's and the tools stage's image IDs as the chain climbs.

    The environment is the stage below the first non-environment
    overlay; the tools stage is the one named ``tools``. Each is read
    once, the first time a stage above it is about to be built.
    """
    from vaibify.docker.vaibifyToolsTier import S_TOOLS_OVERLAY
    sPrevious = f"{sProjectName}:{sPreviousTag}"
    if not dictStamps["sEnvironmentImageId"] and not (
            fbOverlayBelongsToEnvironment(sOverlayName)):
        dictStamps["sEnvironmentImageId"] = fsReadImageId(sPrevious)
    if not dictStamps["sToolsImageId"] and sPreviousTag in (
            S_TOOLS_OVERLAY, S_STAGED_TAG_PREFIX + S_TOOLS_OVERLAY):
        dictStamps["sToolsImageId"] = fsReadImageId(sPrevious)


def flistToolsLabelArguments(sOverlayName, sToolsImageId):
    """Return the tools tier's ``--label`` pairs for one stage of the chain.

    The tools stage carries the fingerprint of the tools it installs and
    an EMPTY tools image ID; every stage above it names the tools stage,
    so the layer check can tell the tools stage's layers from the
    agents'. Stages below carry neither.
    """
    from vaibify.docker.vaibifyToolsTier import (
        S_TOOLS_FINGERPRINT_LABEL, S_TOOLS_IMAGE_LABEL, S_TOOLS_OVERLAY,
        fsComputeVaibifyToolsFingerprint,
    )
    if sOverlayName == S_TOOLS_OVERLAY:
        return ["--label", f"{S_TOOLS_FINGERPRINT_LABEL}="
                + fsComputeVaibifyToolsFingerprint(),
                "--label", f"{S_TOOLS_IMAGE_LABEL}="]
    if sToolsImageId:
        return ["--label", f"{S_TOOLS_IMAGE_LABEL}={sToolsImageId}"]
    return []


# A build beside a running container writes every tag under this
# prefix, so ``:latest``, ``:base`` and the overlay tags go on
# describing the image the container runs until the switch.
S_STAGED_TAG_PREFIX = "next-"
S_STAGED_FINAL_TAG = "next"


def fsFinalTag(sTagPrefix):
    """Return the chain's final tag: ``latest`` live, ``next`` staged."""
    return S_STAGED_FINAL_TAG if sTagPrefix else "latest"


def fbOverlayBelongsToEnvironment(sOverlayName):
    """True iff an overlay is part of the environment a result is computed in.

    Coding agents and the prerequisites installed only for them are
    NOT: they help write the code and never compute a result, so the
    published environment stops below them and a reproducer brings
    whichever agents they like. The canonical order puts every
    environment overlay before every agent-side one, so the
    environment is always a PREFIX of the chain.
    """
    return sOverlayName in T_BASE_OVERLAY_NAMES


def fsReadImageId(sImageReference):
    """Return the content ID of an image this daemon holds, or raise.

    Asked of the daemon right after the stage was built, so a failure
    here is a daemon fault, and a stage labelled with an empty
    environment ID would silently pin the agents' image instead.
    """
    processResult = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{.Id}}",
         sImageReference],
        capture_output=True, text=True, encoding="utf-8",
    )
    sImageId = (processResult.stdout or "").strip()
    if processResult.returncode != 0 or not sImageId.startswith("sha256:"):
        raise RuntimeError(
            f"could not read the image ID of {sImageReference} after "
            "building it: " + (processResult.stderr or "").strip()
        )
    return sImageId


def fsComputeShippedRecipeFingerprint(sDockerDir, listOverlays):
    """Fingerprint THIS vaibify's shipped texts for a candidate overlay list.

    The recomputation proof for an image built before the overlays
    label existed: equal to the image's recipe label, the candidate
    list is proven (the name separators make the digest injective over
    the pair list, so a header line edited to claim a different set
    fails here even with its fingerprint intact); unequal is UNPROVEN,
    never a refusal by itself -- an author who built with a vaibify
    whose overlay texts differed is the ordinary case.
    """
    return _fsComputeChainFingerprint(sDockerDir, listOverlays)


def flistCanonicalOverlayOrder():
    """Return the canonical overlay order, for readers of the overlays label."""
    return list(_LIST_OVERLAY_ORDER)


def flistCanonicalizeOverlaySet(listOverlays):
    """Return the overlays as a SET rendered in canonical order.

    The overlays label records WHICH overlays an image holds, never the
    order they were installed in: a differential stack puts ``node``
    after an author's ``claude`` on disk, and a label written in that
    build order is one the label's own parser refuses. An overlay the
    order does not know is refused rather than dropped, because
    silently narrowing the set is how a label comes to under-describe
    its image.
    """
    setNamed = {str(sName) for sName in listOverlays or []}
    listUnknown = sorted(setNamed - set(_LIST_OVERLAY_ORDER))
    if listUnknown:
        raise ValueError(
            "overlays this vaibify does not know: " + ", ".join(listUnknown)
        )
    return [sName for sName in _LIST_OVERLAY_ORDER if sName in setNamed]


def fsFeatureFieldForOverlay(sOverlayName):
    """Return the config feature field that enables an overlay, or ``""``."""
    for sFeatureField, sMapped in _DICT_FEATURE_TO_OVERLAY.items():
        if sMapped == sOverlayName:
            return sFeatureField
    return ""


def flistOverlaysForFeatures(dictFeatureFlags):
    """Return the overlay chain a feature dict enables, in canonical order.

    The same resolution ``flistDetermineOverlays`` performs on a
    config, over a plain ``{sFeatureField: bool}`` dict, so a merged
    feature set (an author's plus a wizard's additions) can be resolved
    in memory without composing a config file first.
    """
    class _FeaturesView:
        pass

    featuresView = _FeaturesView()
    for sField in _DICT_FEATURE_TO_OVERLAY:
        setattr(featuresView, sField, bool(dictFeatureFlags.get(sField)))

    class _ConfigView:
        features = featuresView

    return flistDetermineOverlays(_ConfigView())


def fsStackOverlaysOnObtainedBase(
    sProjectName, sBaseImageId, listOverlayChain, sDockerDir, sPlatform,
    listProvenOverlays, bNoCache=False, sDaemonArchitecture="",
    dictRestack=None,
):
    """Build ``listOverlayChain`` on top of an OBTAINED base image.

    The first stage's base is the obtained image ID (never a tag the
    daemon could have moved), every stage requests the required
    platform -- under emulation the installers run under qemu, slowly
    -- and every stage carries ``vaibify.pinnedBaseImageId`` plus the
    overlays label naming the proven set AND the chain so far, so the
    result reads as DERIVED from the base and never as the base. An
    agent-side stage also names the base as its environment image: the
    author's pinned image is the environment, whatever is stacked on
    it. Returns the tag of the last stage, or the base ID itself when
    the chain is empty; the caller resolves and tags the final image by
    ID.

    ``dictRestack`` serves Update vaibify tools, which restacks the
    tools tier and an image's agents on its OWN environment: it names
    the base tag (``sBaseTag``), the staged prefix (``sTagPrefix``),
    whether to stamp the pinned-base label (``bStampPinnedBase``, off:
    a restacked environment is the project's own, never obtained) and
    whether to stamp each stage's recipe label (``bStampRecipe``). The
    tools stage always records the tools it installs, and the stages
    above it name it.
    """
    dictRestack = dict(_DICT_OBTAINED_STACK, **(dictRestack or {}))
    if not listOverlayChain:
        return sBaseImageId
    sPreviousReference = _fsTagObtainedBase(
        sProjectName, sBaseImageId, dictRestack["sBaseTag"])
    sToolsImageId = ""
    for iIndex, sOverlayName in enumerate(listOverlayChain):
        listLabelOverlays = flistCanonicalizeOverlaySet(
            list(listProvenOverlays) + list(listOverlayChain[:iIndex + 1]),
        )
        sNewTag = f"{sProjectName}:{dictRestack['sTagPrefix']}{sOverlayName}"
        saCommand = _flistOverlayCommand(
            _fsResolveStackedOverlayDockerfile(
                sOverlayName, sDockerDir, sPlatform, sDaemonArchitecture,
            ),
            sNewTag, sPreviousReference, sDockerDir,
        )
        if bNoCache:
            saCommand.append("--no-cache")
        if sPlatform:
            saCommand[-1:-1] = ["--platform", sPlatform]
        saCommand[-1:-1] = _flistStackedStageLabels(
            sOverlayName, sBaseImageId, listLabelOverlays, sDockerDir,
            sToolsImageId, dictRestack)
        _fnRunDockerBuild(saCommand)
        if sOverlayName in T_TOOLS_OVERLAY_NAMES:
            sToolsImageId = fsReadImageId(sNewTag)
        sPreviousReference = sNewTag
    return sPreviousReference


# How a stack on an obtained image is built: from <name>:pinned-base,
# under the live tags, stamped as derived from the pin, with no recipe
# label of its own.
_DICT_OBTAINED_STACK = {
    "sBaseTag": "pinned-base", "sTagPrefix": "", "bStampPinnedBase": True,
    "bStampRecipe": False,
}


def _flistStackedStageLabels(
    sOverlayName, sBaseImageId, listLabelOverlays, sDockerDir,
    sToolsImageId, dictRestack,
):
    """Return the ``--label`` pairs one stacked stage is stamped with."""
    from vaibify.config.imageOrigins import S_PINNED_BASE_LABEL
    from vaibify.reproducibility.dockerfileComposer import (
        S_ENVIRONMENT_IMAGE_LABEL, S_OVERLAYS_IMAGE_LABEL,
        S_RECIPE_IMAGE_LABEL, fsRenderOverlaysLabelValue,
    )
    sEnvironmentImageId = "" if fbOverlayBelongsToEnvironment(
        sOverlayName) else sBaseImageId
    listLabels = [
        "--label", f"{S_OVERLAYS_IMAGE_LABEL}="
        + fsRenderOverlaysLabelValue(listLabelOverlays),
        "--label", f"{S_ENVIRONMENT_IMAGE_LABEL}={sEnvironmentImageId}",
    ] + flistToolsLabelArguments(sOverlayName, sToolsImageId)
    if dictRestack["bStampPinnedBase"]:
        listLabels[:0] = ["--label", f"{S_PINNED_BASE_LABEL}={sBaseImageId}"]
    sRecipe = _fsComputeChainFingerprint(sDockerDir, listLabelOverlays) if (
        dictRestack["bStampRecipe"]) else ""
    if sRecipe:
        listLabels += ["--label", f"{S_RECIPE_IMAGE_LABEL}={sRecipe}"]
    return listLabels


def _fsTagObtainedBase(sProjectName, sBaseImageId, sBaseTag="pinned-base"):
    """Tag the obtained base so a ``FROM`` line can name it; return the tag.

    BuildKit reads a bare image ID in ``FROM`` as a repository called
    ``sha256`` on Docker Hub and fails with "pull access denied", so the
    first stage builds from this tag instead. The tag is set from the
    ID immediately before the build, the stage labels still record the
    ID, and the agent-layer separation check afterwards proves the
    built image's layers begin with the base's.
    """
    sBaseReference = f"{sProjectName}:{sBaseTag}"
    fnRunDockerCommand(
        ["docker", "tag", sBaseImageId, sBaseReference], bCaptureOutput=True,
    )
    return sBaseReference


# The tag that keeps the image a Level 3 envelope pins out of every
# prune. ``docker image prune -f`` removes only untagged images, and a
# rebuild untags the old environment; this tag is what is left holding
# it. A new pin moves the tag, which frees the old image to be pruned --
# correctly, because nothing pins it any more.
S_PINNED_ENVIRONMENT_TAG = "pinned-environment"

_RE_PINNED_IMAGE_REFERENCE = re.compile(
    r"^(?:[a-z0-9][a-z0-9._/:-]*@)?sha256:[0-9a-f]{64}$"
)


def fbTagPinnedEnvironment(sProjectName, sPinnedReference):
    """Tag the pinned environment ``<name>:pinned-environment``; True if tagged.

    ``sPinnedReference`` is the envelope's pin: an image ID
    (``sha256:<hex>``) or a registry digest (``repo@sha256:<hex>``).
    Anything else is refused before Docker sees it, because the value
    comes from a file in a repository. False when this daemon does not
    hold the pinned image: there is nothing here to protect. The tag is
    set by ID through the SDK authority that renames and conversions
    already use for the project's names.
    """
    from vaibify.docker import disposableContainer
    if not _RE_PINNED_IMAGE_REFERENCE.match(sPinnedReference or ""):
        raise ValueError(
            f"not an image ID or digest reference: {sPinnedReference!r}"
        )
    dockerClient = disposableContainer.fdockerCreateDisposableClient()
    dictImage = disposableContainer.fdictInspectImage(
        dockerClient, sPinnedReference)
    if not dictImage:
        return False
    disposableContainer.fnTagImage(
        dockerClient, dictImage["sId"], sProjectName, S_PINNED_ENVIRONMENT_TAG)
    return True


def _fsComputeChainFingerprint(sDockerDir, listOverlays):
    """Fingerprint the exact Dockerfile texts this build will use.

    Stamped onto each stage of the chain, over that stage's own
    prefix, as ``dockerfileComposer.S_RECIPE_IMAGE_LABEL`` so the exported repo
    Dockerfile — which carries the fingerprint of the texts IT was
    composed from — can later be proven to describe this image rather
    than merely resemble one. An unreadable file yields "" and no
    label: an image with no fingerprint reads as "nothing determined"
    downstream, never as a match.
    """
    from vaibify.reproducibility.dockerfileComposer import (
        fsComputeRecipeFingerprint,
    )
    try:
        sBaseText = (Path(sDockerDir) / "Dockerfile").read_text(encoding="utf-8")
        listTOverlays = [
            (sOverlayName,
             Path(_fsResolveOverlayDockerfile(
                 sOverlayName, sDockerDir)).read_text(encoding="utf-8"))
            for sOverlayName in listOverlays
        ]
    except OSError:
        return ""
    return fsComputeRecipeFingerprint(sBaseText, listTOverlays)


def _flistRecipeLabelArguments(
    sRecipeFingerprint, listOverlays=None, sEnvironmentImageId="",
):
    """Return the ``--label`` argv pairs the build chain is stamped with.

    The recipe fingerprint rides only when one was computed; the
    overlays label rides whenever a list is given, an empty chain
    included -- an image that says "no overlays" is a different image
    from one that says nothing, and a project containerized from the
    author's pinned image relies on that difference. The environment
    label rides beside it, EMPTY on an agent-free stage, so a stage can
    never inherit another image's value through its ``FROM``.
    """
    from vaibify.reproducibility.dockerfileComposer import (
        S_ENVIRONMENT_IMAGE_LABEL,
        S_OVERLAYS_IMAGE_LABEL,
        S_RECIPE_IMAGE_LABEL,
        fsRenderOverlaysLabelValue,
    )
    listArguments = []
    if sRecipeFingerprint:
        listArguments += [
            "--label", f"{S_RECIPE_IMAGE_LABEL}={sRecipeFingerprint}",
        ]
    if listOverlays is not None:
        listArguments += [
            "--label", (
                f"{S_OVERLAYS_IMAGE_LABEL}="
                + fsRenderOverlaysLabelValue(listOverlays)
            ),
            "--label", f"{S_ENVIRONMENT_IMAGE_LABEL}={sEnvironmentImageId}",
        ]
    return listArguments


def _fnPruneDanglingImages():
    """Remove dangling image layers orphaned by the rebuild.

    Each ``docker build -t name:tag`` that replaces an existing tag
    orphans the previous image's tagless layers; they accumulate and
    eat disk in the Docker VM. ``image prune -f`` (no ``-a``) removes
    only those dangling layers — tagged images, volumes, and running
    containers are not touched. Best-effort: a failure here must not
    fail the build, since the build itself already succeeded.
    """
    try:
        subprocess.run(
            ["docker", "image", "prune", "-f"],
            capture_output=True, text=True, timeout=30, encoding="utf-8",
        )
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        pass


def flistDetermineOverlays(config):
    """Return ordered list of overlay names enabled in config.features.

    Parameters
    ----------
    config : ProjectConfig
        Validated project configuration.

    Returns
    -------
    list of str
        Overlay names in deterministic application order.
    """
    listEnabled = []
    for sFeatureField, sOverlayName in _DICT_FEATURE_TO_OVERLAY.items():
        if getattr(config.features, sFeatureField, False):
            listEnabled.append(sOverlayName)
    if any(getattr(config.features, sField, False) for sField in (
            "bGemini", "bCline", "bPi")):
        listEnabled.append("node")
    if getattr(config.features, "bOpenHands", False):
        listEnabled.append("uv")
    return _flistSortByCanonicalOrder(listEnabled)


def flistBuildChainOverlays(config):
    """Return the overlays a build of ``config`` stacks: its features, plus tools.

    ``flistDetermineOverlays`` stays the FEATURE set, which is what an
    author's pinned image is compared against; the tools tier is no
    feature and always rides in, at its canonical place above the
    environment.
    """
    return _flistSortByCanonicalOrder(
        flistDetermineOverlays(config) + list(T_TOOLS_OVERLAY_NAMES))


def _flistSortByCanonicalOrder(listOverlayNames):
    """Filter and sort overlay names according to _LIST_OVERLAY_ORDER."""
    return [s for s in _LIST_OVERLAY_ORDER if s in listOverlayNames]


def fnBuildBase(
    config, sDockerDir, bNoCache, sRecipeFingerprint="", listOverlays=None,
    sTagPrefix="",
):
    """Build the base Dockerfile with build args from config.

    Parameters
    ----------
    config : ProjectConfig
        Validated project configuration.
    sDockerDir : str
        Path to the directory containing Dockerfiles.
    bNoCache : bool
        If True, pass --no-cache to docker build.
    sRecipeFingerprint : str
        Chain fingerprint to stamp as an image label ("" stamps none).
    """
    sBaseImage = _fsResolveBaseImage(config)
    saCommand = _flistBuildBaseCommand(
        config, sDockerDir, sBaseImage, bNoCache, sTagPrefix)
    # Spliced BEFORE the trailing context path: docker build takes the
    # path as its positional argument and it must stay last.
    saCommand[-1:-1] = (
        _flistRecipeLabelArguments(sRecipeFingerprint, listOverlays)
        + _flistConfigurationLabelArguments(config)
    )
    _fnRunDockerBuild(saCommand)


def _flistConfigurationLabelArguments(config):
    """Return the ``--label`` argv pair naming the configuration built from.

    Stamped on the BASE build only. Docker inherits a parent image's
    labels, so every overlay built on top carries it, and the final tag
    answers for the configuration the whole chain was built from. The
    recipe label is re-stamped per overlay because its VALUE differs
    per chain; this one does not.
    """
    from vaibify.config.configurationFingerprint import (
        S_CONFIGURATION_IMAGE_LABEL,
        fsComputeConfigurationFingerprint,
    )
    return [
        "--label",
        f"{S_CONFIGURATION_IMAGE_LABEL}="
        + fsComputeConfigurationFingerprint(config),
    ]


def _fsResolveBaseImage(config):
    """Return the base image, substituting NVIDIA image for GPU builds."""
    if config.features.bGpu:
        return _GPU_BASE_IMAGE
    return config.sBaseImage


def _flistBuildBaseCommand(
    config, sDockerDir, sBaseImage, bNoCache, sTagPrefix="",
):
    """Assemble the docker build command list for the base image."""
    sProjectName = config.sProjectName
    sDockerfile = str(Path(sDockerDir) / "Dockerfile")
    sTag = f"{sProjectName}:{sTagPrefix}base"
    saCommand = _flistBuildPrefix(sDockerfile) + [
        "-f", sDockerfile, "-t", sTag]
    if bNoCache:
        saCommand.append("--no-cache")
    saCommand += _flistBuildArgPairs(config, sBaseImage)
    saCommand.append(sDockerDir)
    return saCommand


def fsArchiveSnapshotForBuild(datetimeNow=None):
    """Return the snapshot.ubuntu.com timestamp this build reads apt from.

    The most recent midnight UTC: every apt step of one build reads one
    archive state (see the Dockerfile's APT_BUILD_SNAPSHOT comment),
    and a day's rebuilds pass the same value, so they keep Docker's
    layer cache instead of refetching every package on every build.
    """
    datetimeNow = datetimeNow or datetime.now(timezone.utc)
    return datetimeNow.astimezone(timezone.utc).strftime("%Y%m%dT000000Z")


def _flistBuildArgPairs(config, sBaseImage):
    """Return list of --build-arg KEY=VALUE pairs.

    BASE_IMAGE is left out when the project names no base image of its
    own, so the Dockerfile's digest-pinned default applies. Passing the
    floating tag instead is what used to override the pin on every
    ``vaibify build``.
    """
    dictArgs = {}
    if not fbBaseImageUsesDockerfilePin(sBaseImage):
        dictArgs["BASE_IMAGE"] = sBaseImage
    dictArgs |= {
        "APT_BUILD_SNAPSHOT": fsArchiveSnapshotForBuild(),
        "PYTHON_VERSION": config.sPythonVersion,
        "CONTAINER_USER": config.sContainerUser,
        "WORKSPACE_ROOT": config.sWorkspaceRoot,
        "INSTALL_LATEX": str(config.features.bLatex).lower(),
        "INSTALL_X11": "true",
        "PACKAGE_MANAGER": config.sPackageManager,
        "VC_PROJECT_NAME": config.sProjectName,
    }
    saResult = []
    for sKey, sValue in dictArgs.items():
        saResult.extend(["--build-arg", f"{sKey}={sValue}"])
    return saResult


def fnApplyOverlay(
    sProjectName, sOverlayName, sDockerDir, sFromTag,
    bNoCache=False, sRecipeFingerprint="", listOverlays=None,
    sEnvironmentImageId="", sTagPrefix="", listExtraLabelArguments=(),
):
    """Build a single overlay Dockerfile on top of the previous tag.

    Parameters
    ----------
    sProjectName : str
        Project name used for image tagging.
    sOverlayName : str
        Name of the overlay (must be a key in _DICT_OVERLAY_DOCKERFILE_MAP).
    sDockerDir : str
        Path to the directory containing Dockerfiles.
    sFromTag : str
        Tag of the image to build on top of.
    bNoCache : bool
        If True, pass --no-cache to docker build.
    """
    sDockerfile = _fsResolveOverlayDockerfile(sOverlayName, sDockerDir)
    sNewTag = f"{sProjectName}:{sTagPrefix}{sOverlayName}"
    sFromImage = f"{sProjectName}:{sFromTag}"
    saCommand = _flistOverlayCommand(
        sDockerfile, sNewTag, sFromImage, sDockerDir)
    if bNoCache:
        saCommand.append("--no-cache")
    saCommand += _flistRecipeLabelArguments(
        sRecipeFingerprint, listOverlays, sEnvironmentImageId,
    ) + list(listExtraLabelArguments)
    _fnRunDockerBuild(saCommand)


def _fsResolveOverlayDockerfile(sOverlayName, sDockerDir):
    """Return full path to the overlay Dockerfile."""
    sRelativePath = _DICT_OVERLAY_DOCKERFILE_MAP.get(sOverlayName)
    if sRelativePath is None:
        raise ValueError(f"Unknown overlay name: '{sOverlayName}'")
    return str(Path(sDockerDir) / sRelativePath)


def _fsResolveStackedOverlayDockerfile(
    sOverlayName, sDockerDir, sPlatform, sDaemonArchitecture,
):
    """Return the overlay Dockerfile for a stage stacked on an obtained base.

    ``sDaemonArchitecture`` is the daemon's own, in Go's spelling; the
    ARM build is chosen only when the daemon is known to be ARM.
    """
    if sPlatform == "linux/amd64" and sDaemonArchitecture == "arm64":
        sRelativePath = _DICT_ARM_ON_INTEL_OVERLAY_DOCKERFILE_MAP.get(
            sOverlayName)
        if sRelativePath:
            return str(Path(sDockerDir) / sRelativePath)
    return _fsResolveOverlayDockerfile(sOverlayName, sDockerDir)


def flistStackedOverlayDockerfiles(
    listChain, sDockerDir, sPlatform, sDaemonArchitecture,
):
    """Return the Dockerfile each stage of a stacked chain builds from."""
    return [
        _fsResolveStackedOverlayDockerfile(
            sOverlayName, sDockerDir, sPlatform, sDaemonArchitecture)
        for sOverlayName in listChain
    ]


def _flistOverlayCommand(sDockerfile, sNewTag, sFromImage, sDockerDir):
    """Assemble docker build command for an overlay."""
    return _flistBuildPrefix(sDockerfile) + [
        "-f", sDockerfile,
        "-t", sNewTag,
        "--build-arg", f"BASE_IMAGE={sFromImage}",
        sDockerDir,
    ]


def _fnTagFinalImage(sProjectName, sLastOverlayTag, sFinalTag="latest"):
    """Tag the last built image as project:latest (or :next when staged)."""
    sSourceTag = f"{sProjectName}:{sLastOverlayTag}"
    sLatestTag = f"{sProjectName}:{sFinalTag}"
    saCommand = ["docker", "tag", sSourceTag, sLatestTag]
    _fnRunDockerBuild(saCommand)


def flistStagedTags(sProjectName):
    """Return the staged tags this daemon holds for a project, final last."""
    listTags = [
        sReference.rsplit(":", 1)[1]
        for sReference in flistProjectImageReferences(sProjectName)
    ]
    listStaged = [
        sTag for sTag in listTags if sTag.startswith(S_STAGED_TAG_PREFIX)
    ]
    if S_STAGED_FINAL_TAG in listTags:
        listStaged.append(S_STAGED_FINAL_TAG)
    return listStaged


def fsLiveTagFor(sStagedTag):
    """Return the live tag a staged one becomes at the switch."""
    if sStagedTag == S_STAGED_FINAL_TAG:
        return "latest"
    return sStagedTag[len(S_STAGED_TAG_PREFIX):]


def fsReadStagedImageCreatedIso(sProjectName):
    """Return when the project's staged image was built, or ``""`` if none."""
    processResult = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{.Created}}",
         f"{sProjectName}:{S_STAGED_FINAL_TAG}"],
        capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    if processResult.returncode != 0:
        return ""
    return (processResult.stdout or "").strip()


def fbImageExists(sImageName):
    """Check whether a Docker image exists locally.

    Parameters
    ----------
    sImageName : str
        Full image name with tag, e.g. 'myproject:latest'.

    Returns
    -------
    bool
        True if the image exists locally.
    """
    processResult = subprocess.run(
        ["docker", "image", "inspect", sImageName],
        capture_output=True,
    )
    return processResult.returncode == 0


def flistProjectImageReferences(sProjectName):
    """Return every locally tagged image reference in a project's repository.

    A build does not leave one image behind. It tags ``:base``, one tag
    per overlay, and finally ``:latest`` -- all in the repository named
    after the project -- so a deletion that removed only ``:latest``
    would leave most of the bytes on the daemon while telling the
    researcher the environment was gone.

    An untagged (``<none>``) entry is skipped: it has no reference to
    remove, and it disappears on its own once the tagged children that
    hold it are gone.
    """
    processResult = subprocess.run(
        ["docker", "images", "--format", "{{.Repository}}:{{.Tag}}",
         sProjectName],
        capture_output=True, text=True, encoding="utf-8",
    )
    if processResult.returncode != 0:
        raise RuntimeError(
            "docker images failed: " + processResult.stderr.strip()
        )
    return [
        sReference for sReference in processResult.stdout.split()
        if sReference and not sReference.endswith(":<none>")
    ]


def fbRemoveImage(sImageReference):
    """Untag one image reference; True when it is gone afterwards.

    Forced, because the project's tags form a parent chain: removing a
    base while an overlay still descends from it is refused unforced,
    and forcing untags it instead -- the image object itself goes when
    the last child that holds it does. An image already absent counts as
    gone: deletion is idempotent, and removing one reference can take
    another with it.
    """
    processResult = subprocess.run(
        ["docker", "rmi", "-f", sImageReference],
        capture_output=True, text=True, encoding="utf-8",
    )
    if processResult.returncode == 0:
        return True
    return not fbImageExists(sImageReference)


def _fnRunDockerBuildCapturing(saCommand):
    """Run docker build, streaming its output to the user and capturing the tail.

    stdout is MERGED into the one pipe this reads. BuildKit writes its
    progress to stderr, but the legacy builder -- what runs wherever
    buildx is not installed -- writes every step and every command's
    output to stdout, and with stdout left to the hub's terminal the
    dashboard's live pane showed a researcher nothing but the
    deprecation notice for the whole build. Merged, both builders feed
    the pane, and the failure tail keeps each builder's lines in the
    order they were written.

    On non-zero exit, raises RuntimeError with ``sStderrTail`` set to
    the last ``_I_BUILD_STDERR_TAIL_LINES`` lines of that output so
    callers can classify build failures.
    """
    procBuild = subprocess.Popen(
        saCommand,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1, encoding="utf-8",
    )
    sStderrTail = _fsStreamAndCaptureStderr(procBuild)
    iReturnCode = procBuild.wait()
    if iReturnCode != 0:
        raise _ferrorBuildFailed(saCommand, iReturnCode, sStderrTail)


_RE_VIRTIOFS_LAG = re.compile(
    r"failed to compute cache key.*lstat.*no such file or directory",
    re.IGNORECASE | re.DOTALL,
)


def _fbStderrLooksLikeVirtiofsLag(sStderrTail):
    """Return True if the stderr tail matches the virtiofs sync-lag pattern."""
    return bool(_RE_VIRTIOFS_LAG.search(sStderrTail or ""))


def _fnRunDockerBuildWithVirtiofsRetry(saCommand):
    """Run docker build, retrying once on Colima virtiofs sync-lag errors."""
    try:
        _fnRunDockerBuildCapturing(saCommand)
        return
    except RuntimeError as errorBuild:
        if not _fbShouldRetryVirtiofs(errorBuild):
            raise
        _fnAnnounceVirtiofsRetry()
    time.sleep(2)
    _fnRunDockerBuildCapturing(saCommand)


def _fbShouldRetryVirtiofs(errorBuild):
    """True iff the error is a Colima virtiofs sync-lag failure."""
    from .dockerContext import fbColimaActive
    sStderrTail = getattr(errorBuild, "sStderrTail", "")
    if not _fbStderrLooksLikeVirtiofsLag(sStderrTail):
        return False
    return fbColimaActive()


def _fnAnnounceVirtiofsRetry():
    """Print the user-visible notice before retrying."""
    sys.stderr.write(
        "[vaib] Detected possible virtiofs sync lag; "
        "retrying once after 2s...\n"
    )


_threadLocalBuildSink = threading.local()


def fnSetThreadBuildLineSink(fnLineSink):
    """Route this thread's docker build output lines to ``fnLineSink``.

    The dashboard runs each build in its own worker thread and needs
    the docker output the CLI already streams to stderr, so the
    researcher can watch an hour-long build instead of a blank
    spinner. Thread-local routing reaches the single tee point
    (:func:`_fsStreamAndCaptureStderr`) without threading a callback
    through every build-command signature; the CLI never sets a sink
    and is unchanged. Each line is credential-redacted before it
    reaches the sink. Pass ``None`` to detach — always do so in a
    ``finally``, because worker threads are pooled and reused, and a
    stale sink would route a later build's output into a finished
    build's record.
    """
    _threadLocalBuildSink.fnLineSink = fnLineSink


def _fnOfferLineToSink(fnLineSink, sLine):
    """Hand one redacted line to the sink; sink failures never fail the build."""
    try:
        fnLineSink(fsRedactBuildOutputCredentials(sLine))
    except Exception as error:
        sys.stderr.write(
            f"[vaib] build progress sink error (build continues): "
            f"{error}\n"
        )


def fnEmitBuildLine(sLine):
    """Write one vaibify-authored line to wherever build output goes.

    Docker's own output reaches the researcher through two places at
    once -- stderr for the CLI, the thread-local sink for the
    dashboard's live pane -- and a line vaibify writes ABOUT the build
    is useless in only one of them. Reuses the same sink discipline, so
    a failing sink never fails a build.
    """
    sys.stderr.write(sLine)
    fnOfferLineToThreadSink(sLine)


def fnOfferLineToThreadSink(sLine):
    """Hand one line to this thread's build sink, when one is attached.

    For a line the caller has already shown the terminal in its own
    way, so only the dashboard's live pane is still owed it.
    """
    fnLineSink = getattr(_threadLocalBuildSink, "fnLineSink", None)
    if fnLineSink is not None:
        _fnOfferLineToSink(fnLineSink, sLine)


_RE_BUILDKIT_POST_MORTEM = re.compile(
    r"^\s*(?:-{6,}|> \[|Dockerfile[^:\n]*:\d+\s*$|\d+\s*\||ERROR: failed to solve)",
)


def _fbLineIsBuildKitPostMortem(sLine):
    """Return True for the lines BuildKit adds AFTER the step has failed.

    The separator rules, the ``> [2/2] RUN ...`` header, the
    ``Dockerfile:23`` locator, the ``23 | >>>`` source echo and the
    closing ``ERROR: failed to solve``. They restate the recipe, never
    the reason.
    """
    return bool(_RE_BUILDKIT_POST_MORTEM.match(sLine))


def _fsStreamAndCaptureStderr(procBuild):
    """Tee the build's output to sys.stderr; return the captured tail.

    Reads stderr when it was piped on its own, else the merged stdout
    pipe ``_fnRunDockerBuildCapturing`` opens.

    Two windows, not one. BuildKit ends a failed build by echoing the
    whole failing step -- sixty lines of source for a long RUN -- and
    a single window of the last fifty lines held only that echo while
    the one line that named the cause (``mkdir: ... No space left on
    device``, three lines before it) had already been evicted (a live
    build, 2026-09-21). The step's own output and BuildKit's
    post-mortem are kept apart, so neither can push the other out.
    """
    dequeOutput = deque(maxlen=_I_BUILD_STDERR_TAIL_LINES)
    dequePostMortem = deque(maxlen=_I_BUILD_STDERR_TAIL_LINES)
    fileOutput = procBuild.stderr
    if fileOutput is None:
        fileOutput = getattr(procBuild, "stdout", None)
    if fileOutput is None:
        return ""
    fnLineSink = getattr(_threadLocalBuildSink, "fnLineSink", None)
    dictSilence = {"fLastLine": time.monotonic(), "bBuildDone": False}
    threading.Thread(
        target=_fnReportBuildSilence, args=(dictSilence, fnLineSink),
        daemon=True,
    ).start()
    try:
        for sLine in fileOutput:
            dictSilence["fLastLine"] = time.monotonic()
            sys.stderr.write(sLine)
            if _fbLineIsBuildKitPostMortem(sLine):
                dequePostMortem.append(sLine)
            else:
                dequeOutput.append(sLine)
            if fnLineSink is not None:
                _fnOfferLineToSink(fnLineSink, sLine)
    finally:
        dictSilence["bBuildDone"] = True
    return "".join(dequeOutput) + "".join(dequePostMortem)


def _fnReportBuildSilence(dictSilence, fnLineSink):
    """Say so whenever the build has printed nothing for a long while.

    A stalled step prints nothing and never ends, while the progress
    pane keeps showing whatever came last -- which once read "this is
    slow" for ninety minutes over an installer that had stopped making
    any system call. A long compile can be as quiet, so the notice
    says both, and names the one stop that is verified to end the
    build inside the daemon.
    """
    fSilence = _F_BUILD_SILENCE_NOTICE_SECONDS
    while True:
        time.sleep(fSilence / 10)
        if dictSilence["bBuildDone"]:
            return
        if time.monotonic() - dictSilence["fLastLine"] < fSilence:
            continue
        dictSilence["fLastLine"] = time.monotonic()
        sNotice = (
            f"[vaib] The build has printed nothing for {fSilence / 60:g} "
            "minutes. A long compile or download can be this quiet, but a "
            "stalled step never finishes. If no new line appears, stop the "
            "build with Ctrl-C in the terminal running the vaibify hub, "
            "then start the hub again.\n"
        )
        sys.stderr.write(sNotice)
        if fnLineSink is not None:
            _fnOfferLineToSink(fnLineSink, sNotice)


_RE_HTTP_CREDENTIALS = re.compile(r"(https?://)[^@/\s]+@")


def fsRedactBuildOutputCredentials(sText):
    """Strip credentials embedded in HTTP(S) URLs from build output.

    Defends the captured stderr tail (and anything later derived
    from it — error logs, classification hints, GUI surfaces)
    against echoing tokens that may have been printed by a build
    step. Pattern: ``https://user:token@host`` -> ``https://REDACTED@host``.
    """
    return _RE_HTTP_CREDENTIALS.sub(r"\1REDACTED@", sText)


def _ferrorBuildFailed(saCommand, iReturnCode, sStderrTail):
    """Construct a RuntimeError carrying the captured stderr tail."""
    sCommandStr = " ".join(saCommand)
    errorBuild = RuntimeError(
        f"Docker command failed (exit {iReturnCode}): {sCommandStr}"
    )
    errorBuild.sStderrTail = fsRedactBuildOutputCredentials(sStderrTail)
    return errorBuild


_fnRunDockerBuild = _fnRunDockerBuildWithVirtiofsRetry
