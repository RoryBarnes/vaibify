"""CLI subcommand: vaibify agent.

Starts an agent the researcher installed on this computer, in
ask-before-acting mode, in an environment's folder, with Vaibify's
guide and an opening message about what the researcher was looking at.
The Hubs' "Ask an agent" runs this command in a terminal on this
computer, and a researcher can run it in their own terminal.

This command is the only place an opening message is composed, and it
composes it from host-written text alone: every argument is a name
from a closed set, checked here, and turned into a sentence this
package wrote (see :mod:`vaibify.gui.hostAgentBriefing`). Nothing a
container wrote reaches the agent through it.
"""

import os
import sys

import click

from vaibify.gui import hostAgentBriefing
from vaibify.config import hostAgents


def _ftResolveEnvironment(sEnvironmentName):
    """Return ``(registry entry or None, working directory)``.

    The folder comes from the registry, never from an argument: with no
    environment the agent starts in the home folder.
    """
    if not sEnvironmentName:
        return (None, os.path.expanduser("~"))
    from vaibify.config.registryManager import fdictGetProject
    dictProject = fdictGetProject(sEnvironmentName)
    if dictProject is None:
        raise click.ClickException(
            f"No environment named '{sEnvironmentName}' is registered; "
            f"`vaibify status` lists them."
        )
    sDirectory = os.path.realpath(dictProject["sDirectory"])
    if not os.path.isdir(sDirectory):
        raise click.ClickException(
            f"The folder of environment '{sEnvironmentName}' is missing: "
            f"{sDirectory}"
        )
    return (dictProject, sDirectory)


def _fnEchoInstallGuides():
    click.echo("No agent is installed on this computer. Each vendor's "
               "own instructions:", err=True)
    for dictGuide in hostAgents.flistInstallGuides():
        click.echo(
            f"  {dictGuide['sDisplayName']}: {dictGuide['sInstallUrl']}",
            err=True,
        )
    click.echo(hostAgents.S_CONTAINER_LOGIN_NOTE, err=True)


def _fdictRequireNamedAgent(sAgent):
    """Return the named agent's record, or stop with why it cannot run."""
    dictAgent = hostAgents.fdictDetectHostAgent(sAgent)
    dictVendor = hostAgents.DICT_HOST_AGENT_VENDORS[sAgent]
    if dictAgent is None:
        raise click.ClickException(
            f"{dictVendor['sDisplayName']} is not installed on this "
            f"computer. Install it and sign in: "
            f"{dictVendor['sInstallUrl']}. "
            + hostAgents.S_CONTAINER_LOGIN_NOTE
        )
    if not dictAgent["bEnabled"]:
        raise click.ClickException(
            f"{dictAgent['sDisplayName']} cannot be started in "
            f"ask-before-acting mode: {dictAgent['sDisabledReason']}."
        )
    return dictAgent


def _fdictAskWhichAgent():
    """List every detected agent and ask which one to start."""
    listDetected = hostAgents.flistDetectHostAgents()
    if not listDetected:
        _fnEchoInstallGuides()
        sys.exit(1)
    for dictAgent in listDetected:
        sState = (
            dictAgent["sAskModeDescription"] if dictAgent["bEnabled"]
            else "unavailable: " + dictAgent["sDisabledReason"]
        )
        click.echo(f"  {dictAgent['sAgent']}: "
                   f"{dictAgent['sDisplayName']} ({sState})")
    dictEnabled = {
        dictAgent["sAgent"]: dictAgent for dictAgent in listDetected
        if dictAgent["bEnabled"]
    }
    if not dictEnabled:
        raise click.ClickException(
            "No installed agent can be started in ask-before-acting mode."
        )
    if len(dictEnabled) == 1:
        return next(iter(dictEnabled.values()))
    sChoice = click.prompt(
        "Which agent?", type=click.Choice(sorted(dictEnabled)),
    )
    return dictEnabled[sChoice]


def flistBuildAgentLaunch(
    dictAgent, sHub, sEnvironmentName, dictProject, sWorkingDirectory,
    sAbout, listWarningArguments,
):
    """Return the argv that starts the agent, briefed by the host.

    Separate from the command so the whole composition, guide and fence
    included, can be checked without replacing this process.
    """
    from vaibify.resources import fpathHostAgentGuide
    sGuideText = fpathHostAgentGuide().read_text(encoding="utf-8")
    sMessage = hostAgentBriefing.fsComposeOpeningMessage(
        sHub, sEnvironmentName, sWorkingDirectory, sAbout,
        [hostAgentBriefing.ftParseWarningArgument(sArgument)
         for sArgument in listWarningArguments],
        hostAgentBriefing.fsetRepositoryNamesForEnvironment(dictProject),
    )
    sPolicyPath = ""
    if dictAgent["sAgent"] == "gemini" and dictAgent["bFenceAvailable"]:
        sPolicyPath = hostAgents.fsWriteGeminiPolicyFile()
    return hostAgents.flistComposeAgentArguments(
        dictAgent, sGuideText, sMessage, sPolicyPath,
    )


@click.command("agent")
@click.option(
    "--environment", "sEnvironmentName", default="",
    help="A registered environment; the agent starts in its folder. "
    "Without one, it starts in your home folder.",
)
@click.option(
    "--about", "sAbout", default=None,
    type=click.Choice(sorted(hostAgentBriefing.DICT_BANNER_TOPICS)),
    help="The Hub notice you were looking at.",
)
@click.option(
    "--warning", "listWarningArguments", multiple=True,
    metavar="CODE:SUBJECT",
    help="A startup warning by its code; a subject is kept only when it "
    "names a repository in the environment's vaibify.yml. Repeatable.",
)
@click.option(
    "--agent", "sAgent", default=None,
    type=click.Choice(list(hostAgents.DICT_HOST_AGENT_VENDORS)),
    help="Which installed agent to start; without it you are asked.",
)
@click.option(
    "--hub", "sHub", default=None,
    type=click.Choice(hostAgentBriefing.TUPLE_HUB_NAMES),
    help="The Hub this was opened from, for the opening message.",
)
@click.option(
    "--print-guide", "bPrintGuide", is_flag=True, default=False,
    help="Print the guide every agent is given, and exit.",
)
def fnAgentCommand(
    sEnvironmentName, sAbout, listWarningArguments, sAgent, sHub,
    bPrintGuide,
):
    """Start an agent on this computer, asking before it acts."""
    if bPrintGuide:
        from vaibify.resources import fpathHostAgentGuide
        click.echo(fpathHostAgentGuide().read_text(encoding="utf-8"))
        return
    dictProject, sWorkingDirectory = _ftResolveEnvironment(sEnvironmentName)
    dictAgent = (
        _fdictRequireNamedAgent(sAgent) if sAgent else _fdictAskWhichAgent()
    )
    listArguments = flistBuildAgentLaunch(
        dictAgent, sHub or "", sEnvironmentName, dictProject,
        sWorkingDirectory, sAbout or "", listWarningArguments,
    )
    click.echo(hostAgents.fsDescribeLaunch(dictAgent, sWorkingDirectory))
    sys.stdout.flush()
    sys.stderr.flush()
    os.chdir(sWorkingDirectory)
    try:
        os.execv(listArguments[0], listArguments)
    except OSError as error:
        raise click.ClickException(
            f"Could not start {dictAgent['sDisplayName']}: {error}"
        ) from error
