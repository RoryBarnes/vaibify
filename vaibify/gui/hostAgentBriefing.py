"""The opening message a host agent receives, written by the host alone.

A Hub page can ask for an agent about something it shows: a banner, the
doctor report, a container's startup warnings. What reaches the agent
must be text this package wrote, never text a container wrote, because
an agent on the researcher's computer acts with the researcher's
authority and a container is where an attacker's words would come from.
So the page sends only names from closed sets, and this module turns
each name into a sentence of its own:

* a banner key from :data:`DICT_BANNER_TOPICS`, whose keys are the
  Hub's own help-popup keys (``_DICT_HELP_TEXT`` in
  ``static/scriptNoticeBanners.js``) plus the doctor report;
* a startup warning's CODE, which must be a key of
  ``startupObservations.DICT_OBSERVATION_MEANINGS`` and is replaced by
  that table's host-written meaning and remedy. An unknown code becomes
  "an unrecognized warning" and carries nothing;
* a warning's SUBJECT, kept only when it is the name of a repository in
  the environment's own ``vaibify.yml`` (which no container can write).
  A known code with any other subject keeps its host meaning and loses
  the subject. A warning's reason sentence is never accepted at all.

``vaibify agent`` is the only composer; the hub validates the same
names before it puts them on that command's line, with the same
function, so the two cannot disagree about what is admissible.
"""

__all__ = [
    "DICT_BANNER_TOPICS",
    "S_UNRECOGNIZED_WARNING_CODE",
    "TUPLE_HUB_NAMES",
    "fsetRepositoryNamesForEnvironment",
    "ftSanitizeWarning",
    "ftParseWarningArgument",
    "fsComposeOpeningMessage",
]

from .startupObservations import DICT_OBSERVATION_MEANINGS

S_UNRECOGNIZED_WARNING_CODE = "unrecognized"
TUPLE_HUB_NAMES = ("environment", "project")
_DICT_HUB_LABELS = {
    "environment": "the Environment Hub",
    "project": "the Project Hub",
}

# What the researcher was looking at, in the researcher's voice. Drawn
# from the Hub's own help popups, never from a banner's rendered rows.
DICT_BANNER_TOPICS = {
    "driftBanner": (
        "the notice that this project's repository in the container and "
        "its copy on the remote (origin) have moved apart: the container "
        "is behind, has uncommitted files of its own, or both sides have "
        "new commits."
    ),
    "configurationDriftBanner": (
        "the notice that this project's settings changed after its "
        "container was built or started, so the running container does "
        "not have them yet; usually a rebuild or a restart applies them."
    ),
    "pinnedEnvironmentDriftBanner": (
        "the notice that this container runs the author's pinned image "
        "and its settings in vaibify.yml differ from the ones that image "
        "was built with. Rebuilding would replace the author's "
        "environment."
    ),
    "buildWarningsBanner": (
        "the notice that the container reported problems while it was "
        "last starting, such as a repository it could not clone or a "
        "package it could not install. It started anyway."
    ),
    "networkBanner": (
        "the container's network row: the mode vaibify.yml names (web, "
        "allowlist, isolated or open), whether the proxy that enforces "
        "web and allowlist modes is running, and any connections the "
        "proxy refused."
    ),
    "zenodoTokenBanner": (
        "the notice that a Zenodo token was found inside this container "
        "and moved to this computer's keychain. Only I can confirm or "
        "decline it, on the Hub; never read or move a token."
    ),
    "remoteBindingBanner": (
        "the notice that project.json names an Overleaf or Zenodo target "
        "that differs from the one I confirmed on this computer, or one "
        "nobody has confirmed. Only I can confirm a target."
    ),
    "resourceLimitDriftBanner": (
        "the notice that the CPU or memory limit this container runs "
        "with differs from the one in its settings; a restart applies "
        "the settings."
    ),
    "resourceAdvisoryBanner": (
        "the advice that an AI agent in this container may need more "
        "memory than the project's limit allows."
    ),
    "memoryIncidentBanners": (
        "the notice that a process in this container used more memory "
        "than the container's limit and the system stopped it."
    ),
    "doctorReport": "the `vaibify doctor` report for this environment.",
}


def fsetRepositoryNamesForEnvironment(dictProject):
    """Return the repository names in a registered environment's config.

    An environment whose ``vaibify.yml`` cannot be read has no names, so
    every subject is dropped: a failure here costs detail, never safety.
    """
    if not dictProject or not dictProject.get("sConfigPath"):
        return set()
    from vaibify.cli.configLoader import fconfigLoadFromPath
    try:
        configProject = fconfigLoadFromPath(dictProject["sConfigPath"])
    except Exception:
        return set()
    return {
        str(dictRepository.get("name", ""))
        for dictRepository in configProject.listRepositories or []
        if dictRepository.get("name")
    }


def ftSanitizeWarning(sCode, sSubject, setRepositoryNames):
    """Return the admissible ``(code, subject)`` for one warning."""
    if sCode not in DICT_OBSERVATION_MEANINGS:
        return (S_UNRECOGNIZED_WARNING_CODE, "")
    if sSubject not in setRepositoryNames:
        return (sCode, "")
    return (sCode, sSubject)


def ftParseWarningArgument(sArgument):
    """Split ``code:subject`` at its first colon; a bare code has none."""
    sCode, _, sSubject = str(sArgument or "").partition(":")
    return (sCode.strip(), sSubject.strip())


def _fsDescribeWarning(sCode, sSubject):
    if sCode not in DICT_OBSERVATION_MEANINGS:
        return (
            "- an unrecognized warning: Vaibify does not know its code, "
            "so none of its text is repeated here."
        )
    sSummary, sRemedy = DICT_OBSERVATION_MEANINGS[sCode]
    sLine = f"- {sSubject + ': ' if sSubject else ''}{sSummary} ({sCode})."
    if sRemedy:
        sLine += f" Vaibify suggests: {sRemedy}"
    return sLine


def _fsDescribeWhere(sHub, sEnvironmentName, sWorkingDirectory):
    sFrom = _DICT_HUB_LABELS.get(sHub, "my terminal")
    if sEnvironmentName:
        return (
            f"I opened you from {sFrom} for the environment "
            f"\"{sEnvironmentName}\". You are running in its folder, "
            f"{sWorkingDirectory}, on my own computer, not inside its "
            f"container."
        )
    return (
        f"I opened you from {sFrom}. You are running in my home folder, "
        f"{sWorkingDirectory}, on my own computer, not inside a container."
    )


def fsComposeOpeningMessage(
    sHub, sEnvironmentName, sWorkingDirectory, sAbout, listWarnings,
    setRepositoryNames,
):
    """Return the opening message from host-written text only.

    ``listWarnings`` holds ``(code, subject)`` pairs as the page or the
    command line gave them; each is sanitized here, so a caller cannot
    skip the check by forgetting it.
    """
    listParagraphs = [
        "I am a researcher using Vaibify, and I would like your help.",
        _fsDescribeWhere(sHub, sEnvironmentName, sWorkingDirectory),
    ]
    if sAbout in DICT_BANNER_TOPICS:
        listParagraphs.append(
            "I was looking at " + DICT_BANNER_TOPICS[sAbout],
        )
    if listWarnings:
        listLines = [
            _fsDescribeWarning(*ftSanitizeWarning(
                sCode, sSubject, setRepositoryNames,
            ))
            for sCode, sSubject in listWarnings
        ]
        listParagraphs.append(
            "The container reported these startup warnings, as Vaibify "
            "reads their codes:\n" + "\n".join(listLines),
        )
    listParagraphs.append(
        "Start by running `vaibify doctor` and tell me what you find. "
        "Ask me before you change anything."
    )
    return "\n\n".join(listParagraphs)
