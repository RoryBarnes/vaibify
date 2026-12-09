"""How a persistent container may run an image vaibify did not build.

An image the researcher obtained (a published environment, a tarball, a
registry reference) carries an entrypoint and a ``USER`` its author
chose. Giving it the trust vaibify gives its own image -- a root phase,
the entrypoint capabilities, the researcher's stored credentials -- is a
decision, and it is the researcher's. This module is where the three
answers, the words that explain them, and the rule that enforces them
live, so the dashboard modal, the command line and the launch path read
one source and cannot drift apart.

THE RULE
--------

An image built by vaibify never asks. Every other image, including one
whose provenance cannot be established, needs a recorded answer for its
exact digest before a persistent container is created from it. The
answer is stored in the host-held registry; a different digest is a new
question. The modal is a convenience and the launch path is the guard:
:func:`fdictResolveLaunchPosture` raises for an unanswered digest, so no
caller can skip the question by skipping the modal.

An answer may instead name the author's PINNED image, because what the
researcher decides to trust is the author's code, and the agents
vaibify stacks on it are vaibify's own build. The conversion wizard
asks that way, before the image is obtained; the modal records the pin
too whenever it is answering for an obtained image. Such an answer
covers the obtained base and the image stacked on it -- the IDs the
host-held origin record binds to that pin, never a label the image
carries about itself -- so adding agents later does not ask again.
"""

__all__ = [
    "DICT_CREDENTIAL_OPTION",
    "ImageProvenanceUnavailableError",
    "ImageTrustInspectOnlyError",
    "ImageTrustRequiredError",
    "LIST_TRUST_OPTIONS",
    "S_TRUST_AS_BUILT",
    "S_TRUST_INSPECT",
    "S_TRUST_RESTRICTED",
    "TUPLE_TRUST_CHOICES",
    "fbImageWasBuiltByVaibify",
    "fbTrustRecordCoversImage",
    "fdictBuildTrustPrompt",
    "fdictBuildTrustRecord",
    "fdictBuildTrustRecordForPrompt",
    "fdictDescribeTrustChoices",
    "fdictResolveLaunchPosture",
    "fnRequireValidTrustChoice",
]

import copy
from datetime import datetime, timezone

from vaibify.config.registryManager import (
    S_IMAGE_SOURCE_KEY,
    S_IMAGE_TRUST_KEY,
    fbProjectImageIsObtained,
)

S_TRUST_RESTRICTED = "restricted"
S_TRUST_AS_BUILT = "as-built"
S_TRUST_INSPECT = "inspect"
TUPLE_TRUST_CHOICES = (S_TRUST_RESTRICTED, S_TRUST_AS_BUILT, S_TRUST_INSPECT)

S_BUILT_MODE = "built"
S_RESTRICTED_DOCUMENTATION_URL = (
    "https://github.com/RoryBarnes/vaibify/blob/main/docs/security.md"
    "#restricted-mode-compatibility-contract"
)

LIST_TRUST_OPTIONS = [
    {
        "sChoice": S_TRUST_RESTRICTED,
        "sLabel": "Run it restricted",
        "sSummary": "Safer. The image's own startup is not run.",
        "listDetailLines": [
            "The image's own entrypoint is not run. The container starts "
            "with the same idle entrypoint the disposable verification "
            "lane uses, as the unprivileged container user, with all "
            "capabilities dropped and no-new-privileges set. It never "
            "runs as root.",
            "Safer: code in the image cannot act as root inside the "
            "container.",
            "Risk: images that expect root or their own entrypoint may "
            "fail to start, or behave differently (file ownership, "
            "HOME, paths).",
            "Reproducibility: outputs may differ from the author's for "
            "reasons unrelated to the science, so a Level 3 comparison "
            "can diverge.",
            "If the container fails to start, vaibify says so plainly "
            "and lets you choose another option. It never retries "
            "silently.",
        ],
    },
    {
        "sChoice": S_TRUST_AS_BUILT,
        "sLabel": "Run it as its author built it",
        "sSummary": "Most faithful. The image's own startup runs.",
        "listDetailLines": [
            "The image's own entrypoint runs as its author wrote it. "
            "vaibify starts it the way it starts its own images: as "
            "root, with the capabilities the entrypoint needs, so an "
            "entrypoint that drops to its own USER can do so.",
            "Most faithful to the original environment.",
            "Risk: whatever the entrypoint does runs with that "
            "authority inside the container. Container isolation still "
            "holds: no host mounts beyond the workspace and the mounts "
            "you configured, and the network follows the project's "
            "setting.",
        ],
    },
    {
        "sChoice": S_TRUST_INSPECT,
        "sLabel": "Inspect only",
        "sSummary": "No persistent project. Nothing is kept.",
        "listDetailLines": [
            "No persistent project is created. The image runs only in "
            "the disposable verification lane: restricted, no "
            "credentials, network off.",
            "You can rerun and compare outputs, but you cannot develop "
            "in it.",
            "Nothing persists.",
        ],
    },
]

DICT_CREDENTIAL_OPTION = {
    "sLabel": (
        "Make my stored credentials (GitHub, Zenodo, Overleaf, agent "
        "logins) available inside this container"
    ),
    "sSummary": "Off by default. The image's code can read them.",
    "listDetailLines": [
        "Which credentials: the secrets configured for this project "
        "(mounted read-only under /run/secrets), the credentials volume "
        "that holds the container keyring, and the agent bridge that "
        "lets an in-container agent call back to vaibify.",
        "How they are delivered: attached when the container is "
        "created. Every process in the container can read them, "
        "including the image's own code.",
        "Leave this unchecked unless you trust the image's author. "
        "Unchecked, none of them are attached.",
        "Disabled under Inspect only, which never has credentials.",
    ],
}


class ImageTrustRequiredError(RuntimeError):
    """The image's digest has no recorded answer; a container is refused."""

    def __init__(self, sProjectName, sImageDigest):
        self.sProjectName = sProjectName
        self.sImageDigest = sImageDigest
        super().__init__(
            f"'{sProjectName}' would run an image vaibify did not build "
            f"({sImageDigest}), and you have not yet chosen how it may "
            "run. Choose in the dashboard, or pass --image-trust "
            "{restricted,as-built,inspect} (and --with-credentials if "
            "its code may read your stored credentials) to "
            "vaibify start."
        )


class ImageTrustInspectOnlyError(RuntimeError):
    """The recorded answer is 'inspect only', which has no persistent container."""

    def __init__(self, sProjectName):
        self.sProjectName = sProjectName
        super().__init__(
            f"'{sProjectName}' is set to Inspect only, so no persistent "
            "container is created from its image. Rerun it in the "
            "verification lane, or change the choice to run it "
            "restricted or as its author built it."
        )


class ImageProvenanceUnavailableError(RuntimeError):
    """The daemon could not describe the image, so no trust can be judged."""

    def __init__(self, sProjectName, sImageReference):
        self.sProjectName = sProjectName
        super().__init__(
            f"vaibify could not inspect the image '{sImageReference}' for "
            f"'{sProjectName}', so it cannot establish who built it and "
            "will not start a container from it. Check that Docker is "
            "running and that the image exists locally; build or obtain "
            "it first."
        )


def fdictDescribeTrustChoices():
    """Return the words for the three answers and the credentials box.

    A copy, so a caller cannot edit the shared text.
    """
    return {
        "listOptions": copy.deepcopy(LIST_TRUST_OPTIONS),
        "dictCredentials": copy.deepcopy(DICT_CREDENTIAL_OPTION),
        "sRestrictedDocumentationUrl": S_RESTRICTED_DOCUMENTATION_URL,
    }


def fnRequireValidTrustChoice(sChoice):
    """Raise ``ValueError`` unless the choice is one of the three answers."""
    if sChoice not in TUPLE_TRUST_CHOICES:
        raise ValueError(
            f"{sChoice!r} is not an image-trust choice; the choices are "
            + ", ".join(TUPLE_TRUST_CHOICES)
        )


def fbImageWasBuiltByVaibify(dictProject, dictImage):
    """True only when vaibify's own build is established for the image.

    Two facts must hold: the project does not declare its image
    obtained (an obtained image is somebody else's build even if it
    carries a vaibify label, because the label travels with the
    bytes), and the image carries vaibify's recipe fingerprint label.
    Anything less -- no image description, no label -- is not
    established, and an unestablished image counts as not built here.
    """
    from vaibify.reproducibility.dockerfileComposer import (
        S_RECIPE_IMAGE_LABEL,
    )
    if dictImage is None or fbProjectImageIsObtained(dictProject):
        return False
    return bool((dictImage.get("dictLabels") or {}).get(S_RECIPE_IMAGE_LABEL))


def fdictBuildTrustRecord(
    sImageDigest, sChoice, bWithCredentials, sPinnedImageReference="",
):
    """Return the record stored for one answer.

    ``sImageDigest`` names the exact image answered for;
    ``sPinnedImageReference`` names the author's pinned image instead
    (or as well), which :func:`fbTrustRecordCoversImage` extends to the
    images obtained and stacked for that pin. Inspect only never
    carries credentials, whatever the caller passed.
    """
    fnRequireValidTrustChoice(sChoice)
    return {
        "sImageDigest": str(sImageDigest),
        "sPinnedImageReference": str(sPinnedImageReference),
        "sChoice": sChoice,
        "bWithCredentials": bool(bWithCredentials)
        and sChoice != S_TRUST_INSPECT,
        "sRecordedIso": datetime.now(timezone.utc).isoformat(),
    }


def fdictBuildTrustRecordForPrompt(dictPrompt, sChoice, bWithCredentials):
    """Return the record for an answer given to a shown prompt.

    When the prompt's image is the one the live origin record binds to
    the author's pin, the answer names that pin as well, so a later
    restack of agents on the same author's image is already answered.
    """
    sPinned = (
        dictPrompt.get("sPinnedImageReference") or ""
        if dictPrompt.get("bDigestMatchesRecordedDeposit") else ""
    )
    return fdictBuildTrustRecord(
        dictPrompt["sImageDigest"], sChoice, bWithCredentials, sPinned,
    )


def fbTrustRecordCoversImage(dictRecord, dictImage, dictOriginRecord):
    """True when the recorded answer was given for this exact image.

    Either the image's own digest was answered, or the author's pinned
    image was and this image is the base the host-held origin record
    says was obtained for that pin, or the image vaibify stacked its
    agent overlays on it. ``dictOriginRecord`` is that record (or
    ``None``); nothing the image says about itself is read.
    """
    dictRecord = dictRecord or {}
    sImageId = str((dictImage or {}).get("sId") or "")
    if not sImageId:
        return False
    if dictRecord.get("sImageDigest") == sImageId:
        return True
    sPinned = str(dictRecord.get("sPinnedImageReference") or "")
    dictOrigin = dictOriginRecord or {}
    if not sPinned or sPinned != dictOrigin.get("sPinnedImageReference"):
        return False
    return sImageId in (
        dictOrigin.get("sBaseImageId"), dictOrigin.get("sRunningImageId"),
    )


def fdictResolveLaunchPosture(
    dictProject, dictImage, sProjectName, dictOriginRecord=None,
):
    """Return how a persistent container may be launched, or raise.

    ``dictImage`` is the daemon's description of the image the launch
    would use (``None`` when it could not be described), and
    ``dictOriginRecord`` the project's host-held origin record, which an
    answer naming the author's pin is checked against. Returns
    ``{"sMode", "bWithCredentials", "sImageDigest"}`` where ``sMode`` is
    ``built``, ``restricted`` or ``as-built``.
    """
    if dictImage is None:
        raise ImageProvenanceUnavailableError(sProjectName, "")
    if fbImageWasBuiltByVaibify(dictProject, dictImage):
        return {
            "sMode": S_BUILT_MODE, "bWithCredentials": True,
            "sImageDigest": dictImage["sId"],
        }
    dictRecord = (dictProject or {}).get(S_IMAGE_TRUST_KEY) or {}
    if not fbTrustRecordCoversImage(dictRecord, dictImage, dictOriginRecord):
        raise ImageTrustRequiredError(sProjectName, dictImage["sId"])
    if dictRecord.get("sChoice") == S_TRUST_INSPECT:
        raise ImageTrustInspectOnlyError(sProjectName)
    fnRequireValidTrustChoice(dictRecord.get("sChoice"))
    return {
        "sMode": dictRecord["sChoice"],
        "bWithCredentials": bool(dictRecord.get("bWithCredentials")),
        "sImageDigest": dictImage["sId"],
    }


def _fdictProvenanceRow(sLabel, sValue):
    """Return one labelled provenance fact, as the modal and the CLI show it."""
    return {"sLabel": sLabel, "sValue": str(sValue)}


def _fsDescribeAddedOverlays(dictProject, dictOrigin):
    """Return the overlays vaibify stacked on the obtained base, as words.

    The origin record lists every overlay the running image holds; the
    registry's ``listAuthorOverlays`` is the set the author's image was
    proven to hold before anything was stacked, so the difference is
    vaibify's addition. Without that set, which ones were added is not
    known, and the words say so rather than naming them all.
    """
    dictSource = (dictProject or {}).get(S_IMAGE_SOURCE_KEY) or {}
    listAuthorOverlays = dictSource.get("listAuthorOverlays")
    if not isinstance(listAuthorOverlays, list):
        return "agent overlays (which ones is not recorded)"
    from vaibify.docker.imageBuilder import T_TOOLS_OVERLAY_NAMES
    listAdded = [
        sOverlay for sOverlay in dictOrigin.get("listResolvedOverlays") or []
        if sOverlay not in listAuthorOverlays
        and sOverlay not in T_TOOLS_OVERLAY_NAMES
    ]
    return ", ".join(listAdded) or "none recorded"


def _flistDescribeProvenanceRows(dictProject, dictImage, dictOrigin):
    """Return the provenance rows, each true of the image it names.

    The obtained-from and deposit-digest facts belong to the BASE the
    origin record says was obtained. When the image asked about is that
    base, they describe it directly; when it is the image vaibify
    stacked agents on, the rows say so and attribute those facts to the
    base by name, never to the stack. An image the record does not name
    has no recorded origin.
    """
    sImageId = str(dictImage.get("sId") or "")
    sBaseImageId = str(dictOrigin.get("sBaseImageId") or "")
    sObtainedFrom = str(
        dictOrigin.get("sObtainedFrom") or dictOrigin.get("sVersionDoi")
        or dictOrigin.get("sPinnedImageReference") or "unknown")
    if sBaseImageId and sImageId == sBaseImageId:
        return [
            _fdictProvenanceRow("Obtained from", sObtainedFrom),
            _fdictProvenanceRow("Matches the deposit's recorded digest", "yes"),
        ]
    if sBaseImageId and sImageId == dictOrigin.get("sRunningImageId"):
        return [
            _fdictProvenanceRow("Built by", "vaibify, on the base image below"),
            _fdictProvenanceRow("Added by vaibify",
                                _fsDescribeAddedOverlays(dictProject, dictOrigin)),
            _fdictProvenanceRow("Base image", sBaseImageId),
            _fdictProvenanceRow("Base obtained from", sObtainedFrom),
            _fdictProvenanceRow(
                "Base matches the deposit's recorded digest", "yes"),
        ]
    return [
        _fdictProvenanceRow("Obtained from", "unknown"),
        _fdictProvenanceRow("Matches the deposit's recorded digest",
                            "no record to compare against"),
    ]


def fdictBuildTrustPrompt(dictProject, dictImage, dictOriginRecord):
    """Return what the modal and the command line show before asking.

    Provenance is facts the daemon and the origin record state, never
    claims the image makes about itself. ``dictOriginRecord`` is the
    live origin record (or ``None``). ``listProvenanceRows`` is the
    server's wording for every row after the digest; the modal and the
    command line render it and derive nothing of their own.
    """
    dictOrigin = dictOriginRecord or {}
    return {
        "sImageDigest": dictImage["sId"],
        "bBuiltByVaibify": fbImageWasBuiltByVaibify(dictProject, dictImage),
        "iSizeBytes": int(dictImage.get("iSizeBytes") or 0),
        "sDeclaredUser": str(dictImage.get("sUser") or ""),
        "listDeclaredEntrypoint": list(dictImage.get("listEntrypoint") or []),
        "listProvenanceRows": _flistDescribeProvenanceRows(
            dictProject, dictImage, dictOrigin),
        "sPinnedImageReference": str(
            dictOrigin.get("sPinnedImageReference") or ""),
        "bDigestMatchesRecordedDeposit": bool(
            dictOrigin
            and dictImage["sId"] in (
                dictOrigin.get("sBaseImageId"),
                dictOrigin.get("sRunningImageId"),
            )
        ),
        "dictCurrentAnswer": dict(
            (dictProject or {}).get(S_IMAGE_TRUST_KEY) or {}),
        "bAnswerCoversImage": fbTrustRecordCoversImage(
            (dictProject or {}).get(S_IMAGE_TRUST_KEY), dictImage,
            dictOriginRecord,
        ),
        **fdictDescribeTrustChoices(),
    }
