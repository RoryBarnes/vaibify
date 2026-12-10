"""CLI subcommand: vaibify update-tools.

Refreshes vaibify's own files in a project's image -- the container's
startup script, ``vaibify-do``, the skills, docs and helpers -- without
rebuilding its environment. The tools tier and the image's coding
agents are restacked on the environment the project already runs, so a
Level 3 envelope's pin keeps describing the environment and Level 3
stands. Like ``vaibify build``, it moves the live tags and leaves the
container to be restarted onto them.
"""

import click

from .commandBuild import (
    _fnHandleBuildError, flistUpdateToolsStaged, fnSwitchToStagedImage,
    fsNowIso, fsResolveProjectConfigPath,
)
from .configLoader import fconfigResolveProject, fsDockerDir


@click.command("update-tools")
@click.option(
    "--project", "-p", "sProjectName", default=None,
    help="Project name (omit if in a project directory or only one "
    "project exists).",
)
def fnUpdateToolsCommand(sProjectName):
    """Refresh vaibify's tools in the image, keeping the environment."""
    import os
    import sys
    from vaibify.reproducibility.agentLayerSeparation import (
        AgentLayerSeparationError,
    )
    from vaibify.reproducibility.environmentSnapshot import (
        EnvironmentImageUnresolvedError,
    )
    config = fconfigResolveProject(sProjectName)
    sProjectDirectory = os.path.dirname(fsResolveProjectConfigPath(sProjectName))
    click.echo(
        f"Updating vaibify's tools in {config.sProjectName}:latest; the "
        "environment is not rebuilt ...")
    sAttemptedIso = fsNowIso()
    try:
        flistUpdateToolsStaged(config, fsDockerDir(), sProjectDirectory)
        fnSwitchToStagedImage(config, sProjectDirectory)
    except (EnvironmentImageUnresolvedError,
            AgentLayerSeparationError) as error:
        click.echo(f"Error: {error}", err=True)
        sys.exit(1)
    except (RuntimeError, FileNotFoundError, OSError, ValueError) as error:
        _fnHandleBuildError(error, config.sProjectName, sAttemptedIso)
    click.echo(
        "vaibify's tools are updated; the environment and its Level 3 pin "
        "are unchanged. Run `vaibify stop && vaibify start` to use them.")
