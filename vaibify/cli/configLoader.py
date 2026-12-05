"""Shared utility for loading vaibify.yml from the working directory."""

import pathlib
import sys

import click
import yaml

_sConfigFileName = "vaibify.yml"
_sConfigOverride = None


class ConfigLoadFailedExit(SystemExit):
    """The exit taken when a vaibify.yml exists but cannot be loaded.

    A distinct type so a caller that tolerates "no project yet" can
    still tell it from a project whose configuration is broken.
    """


def fnSetConfigPath(sPath):
    """Override the default config file path."""
    global _sConfigOverride
    _sConfigOverride = sPath


def fsConfigPath():
    """Return the absolute path to the config file."""
    if _sConfigOverride:
        return str(pathlib.Path(_sConfigOverride).resolve())
    return str(pathlib.Path.cwd() / _sConfigFileName)


def fconfigResolveProject(sProjectName=None):
    """Resolve the target project config.

    Resolution order:
    1. If sProjectName is provided, look it up in the registry
    2. If the caller passed ``--config PATH``, use exactly that file
    3. If cwd contains a vaibify.yml, use it (current behavior)
    4. If the registry has exactly one project, use it
    5. If the registry has multiple projects, list them and exit
    6. If no project found anywhere, exit with helpful message

    Step 2 is not decoration. Without it the top-level ``--config``
    option was accepted, recorded, and then ignored by every project
    command: ``vaibify --config /elsewhere/vaibify.yml start`` started
    whichever project the CURRENT DIRECTORY resolved to, and the same
    silence applied to ``stop``. Naming one container and acting on
    another is the worst available answer -- there is nothing on screen
    to notice -- and it is why an explicit path now outranks discovery.
    """
    if sProjectName:
        return _fconfigLoadFromRegistry(sProjectName)
    if _sConfigOverride:
        return _fconfigParse(fsConfigPath())
    sLocalPath = str(pathlib.Path.cwd() / _sConfigFileName)
    if pathlib.Path(sLocalPath).is_file():
        return _fconfigParse(sLocalPath)
    return _fconfigResolveFromRegistry()


def fsResolveProjectConfigPath(sProjectName=None):
    """Return the YAML path that ``fconfigResolveProject`` would load.

    Mirrors the resolution order of ``fconfigResolveProject`` so a
    caller that needs to persist back to the same file (e.g. after
    auto-assigning a port) does not have to duplicate the lookup.
    Exits via the same error paths so behavior stays in lockstep.
    """
    if sProjectName:
        return _fsLookupRegistryConfigPath(sProjectName)
    if _sConfigOverride:
        return fsConfigPath()
    sLocalPath = str(pathlib.Path.cwd() / _sConfigFileName)
    if pathlib.Path(sLocalPath).is_file():
        return sLocalPath
    return _fsResolveRegistryConfigPath()


def fsResolveEnvironmentName(sProjectName=None):
    """Return the registered name of the environment a command acts on.

    Resolution follows :func:`fconfigResolveProject` exactly, but the
    NAME comes from the registry entry, never from the ``projectName``
    written inside the file: a ``vaibify.yml`` changed by a ``git pull``
    must not redirect a stop or a destroy to another name's container
    and volumes, and the commands that repair a disagreement must reach
    the environment while it lasts. Only an unregistered file -- a
    project not yet added -- is asked for its own name.
    """
    from vaibify.config.registryManager import fdictFindProjectByConfigPath
    sConfigPath = fsResolveProjectConfigPath(sProjectName)
    dictProject = fdictFindProjectByConfigPath(sConfigPath)
    if dictProject is not None:
        return dictProject["sName"]
    return _fconfigParse(sConfigPath).sProjectName


def _fsLookupRegistryConfigPath(sProjectName):
    """Return the registry's stored path for sProjectName, or exit."""
    from vaibify.config.registryManager import fdictLoadRegistry
    dictRegistry = fdictLoadRegistry()
    listProjects = dictRegistry["listProjects"]
    for dictProject in listProjects:
        if dictProject["sName"] == sProjectName:
            return dictProject["sConfigPath"]
    _fnPrintAvailableAndExit(listProjects, sProjectName)


def _fsResolveRegistryConfigPath():
    """Return the single-project config path, or exit when ambiguous."""
    from vaibify.config.registryManager import fdictLoadRegistry
    dictRegistry = fdictLoadRegistry()
    listProjects = dictRegistry["listProjects"]
    if len(listProjects) == 1:
        return listProjects[0]["sConfigPath"]
    if len(listProjects) == 0:
        click.echo(
            "No vaibify projects found. "
            "Run 'vaibify init' in a project directory."
        )
        sys.exit(1)
    _fnPrintMultipleAndExit(listProjects)


def _fconfigLoadFromRegistry(sProjectName):
    """Load a project config by name from the global registry."""
    from vaibify.config.registryManager import fdictLoadRegistry
    dictRegistry = fdictLoadRegistry()
    listProjects = dictRegistry["listProjects"]
    for dictProject in listProjects:
        if dictProject["sName"] == sProjectName:
            return _fconfigParse(dictProject["sConfigPath"])
    _fnPrintAvailableAndExit(listProjects, sProjectName)


def _fconfigResolveFromRegistry():
    """Resolve a project from the registry when no name given."""
    from vaibify.config.registryManager import fdictLoadRegistry
    dictRegistry = fdictLoadRegistry()
    listProjects = dictRegistry["listProjects"]
    if len(listProjects) == 1:
        return _fconfigParse(listProjects[0]["sConfigPath"])
    if len(listProjects) == 0:
        click.echo(
            "No vaibify projects found. "
            "Run 'vaibify init' in a project directory."
        )
        sys.exit(1)
    _fnPrintMultipleAndExit(listProjects)


def _fnPrintAvailableAndExit(listProjects, sRequestedName):
    """Print available projects and exit after a failed lookup."""
    click.echo(
        f"Error: Project '{sRequestedName}' not found in registry."
    )
    if listProjects:
        click.echo("Available projects:")
        for dictProject in listProjects:
            click.echo(f"  {dictProject['sName']}")
    sys.exit(1)


def _fnPrintMultipleAndExit(listProjects):
    """Print project list and exit when multiple are registered."""
    click.echo(
        "Multiple projects found. "
        "Specify one with --project/-p:"
    )
    for dictProject in listProjects:
        click.echo(f"  {dictProject['sName']}")
    sys.exit(1)


def fconfigLoad():
    """Load vaibify.yml and return a validated ProjectConfig.

    Returns
    -------
    ProjectConfig
        Validated configuration dataclass instance.

    Raises
    ------
    SystemExit
        If the config file does not exist or fails validation.
    """
    sPath = fsConfigPath()
    if not pathlib.Path(sPath).is_file():
        click.echo(f"Error: Config file not found: {sPath}")
        click.echo("Run 'vaibify init' to create one.")
        sys.exit(1)
    return _fconfigParse(sPath)


def _fconfigParse(sPath):
    """Parse the YAML config file and return a ProjectConfig."""
    try:
        from vaibify.config.projectConfig import (
            fconfigLoadFromFile,
        )
        return fconfigLoadFromFile(sPath)
    except (OSError, ValueError, TypeError, yaml.YAMLError) as error:
        click.echo(f"Error: Failed to load {sPath}: {error}")
        raise ConfigLoadFailedExit(1)


def fconfigLoadFromPath(sPath):
    """Load a vaibify.yml from an explicit path.

    Unlike ``fconfigLoad``, this raises on error instead of
    calling ``sys.exit``, making it safe for server processes.

    Parameters
    ----------
    sPath : str
        Absolute path to the YAML configuration file.

    Returns
    -------
    ProjectConfig
        Validated configuration dataclass instance.

    Raises
    ------
    ValueError
        If the file is missing or fails validation.
    """
    if not pathlib.Path(sPath).is_file():
        raise ValueError(f"Config file not found: {sPath}")
    from vaibify.config.projectConfig import fconfigLoadFromFile
    return fconfigLoadFromFile(sPath)


def fsDockerDir():
    """Return the path to the Docker build context inside the package.

    This tree is read-only. ``vaibify build`` copies it into a
    per-project staging directory before writing the generated part of
    the context; see ``commandBuild.fsStageBuildContext``.
    """
    from vaibify.resources import fpathContainerImageRoot
    return str(fpathContainerImageRoot())


def fbDockerAvailable():
    """Return True if the Docker Python SDK is importable."""
    try:
        import docker  # noqa: F401
        return True
    except ImportError:
        return False
