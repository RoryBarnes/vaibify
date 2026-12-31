"""YAML project configuration parser with dataclass validation."""

import copy
import posixpath
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List

import yaml

from .bindMountValidator import (
    BindMountValidationError,
    fnValidateBindMountList,
)


# The base image a project gets when it names none. The Dockerfile pins
# this tag by digest in its own ``ARG BASE_IMAGE``, and that digest is
# the ONE record of the pin: a build whose baseImage is unset or equal
# to this value is built from it, never from the floating tag.
S_DEFAULT_BASE_IMAGE = "ubuntu:24.04"

# The container's process ceiling (``docker run --pids-limit``). A fork
# storm inside a container otherwise exhausts the host's process table;
# the default leaves a parallel science run ample room.
I_DEFAULT_PIDS_LIMIT = 16384
S_NETWORK_MODE_OPEN = "open"
S_NETWORK_MODE_ALLOWLIST = "allowlist"
S_NETWORK_MODE_ISOLATED = "isolated"
# The public internet through the proxy, and nothing on this computer or
# its network: allowlist mode's seal, with the host-name check skipped.
S_NETWORK_MODE_WEB = "web"
T_NETWORK_MODES = (S_NETWORK_MODE_OPEN, S_NETWORK_MODE_ALLOWLIST,
                   S_NETWORK_MODE_ISOLATED, S_NETWORK_MODE_WEB)
# The modes that join the sealed network behind the proxy sidecar.
T_SEALED_NETWORK_MODES = (S_NETWORK_MODE_ALLOWLIST, S_NETWORK_MODE_WEB)
# A file that names no mode. Not a mode: it is outside T_NETWORK_MODES,
# it loads and appears on the dashboard, and no container can be
# created for it until one line is written (ruling D1, revised
# 2026-11-04). Earlier versions read such a file as open.
S_NETWORK_MODE_UNSTATED = ""
# What every newly created project is written with.
S_NEW_PROJECT_NETWORK_MODE = S_NETWORK_MODE_WEB


def fsDescribeUnstatedNetworkMode(sProjectName):
    """Return the one sentence every surface shows for a file with no mode."""
    return (
        f"'{sProjectName}' names no networkMode in vaibify.yml, so no "
        "container can be created for it. Add one line: networkMode: web "
        "(the public internet through vaibify's proxy, nothing on this "
        "computer or your network), allowlist, isolated, or open (the "
        "whole network, this computer included; vaibify asks for your "
        "approval). Earlier versions read a file with no mode as open."
    )


def fbIsSealedNetworkMode(sMode):
    """Return True for a mode that reaches the network only through its proxy."""
    return sMode in T_SEALED_NETWORK_MODES


def fbBaseImageUsesDockerfilePin(sBaseImage):
    """Return True when baseImage is unset or the shipped default."""
    return (sBaseImage or "").strip() in ("", S_DEFAULT_BASE_IMAGE)


@dataclass
class FeaturesConfig:
    bJupyter: bool = False
    bRLanguage: bool = False
    bJulia: bool = False
    bDatabase: bool = False
    bDvc: bool = False
    bNestedSampling: bool = False
    bLatex: bool = True
    bClaude: bool = False
    bClaudeAutoUpdate: bool = True
    bCodex: bool = False
    bCodexAutoUpdate: bool = True
    bGemini: bool = False
    bGeminiAutoUpdate: bool = True
    bAntigravity: bool = False
    bAntigravityAutoUpdate: bool = True
    bOpenCode: bool = False
    bOpenCodeAutoUpdate: bool = True
    bCline: bool = False
    bClineAutoUpdate: bool = True
    bOpenHands: bool = False
    bOpenHandsAutoUpdate: bool = True
    bPi: bool = False
    bPiAutoUpdate: bool = True
    bGpu: bool = False


@dataclass
class OverleafConfig:
    sProjectId: str = ""
    sFigureDirectory: str = "figures"
    listPullPaths: List[str] = field(default_factory=list)


@dataclass
class ReproducibilityConfig:
    sZenodoService: str = "sandbox"
    sLatexRoot: str = "src/tex"
    sFiguresRoot: str = "src/tex/figures"
    overleaf: OverleafConfig = field(
        default_factory=OverleafConfig
    )


@dataclass
class ProjectConfig:
    sProjectName: str = ""
    sContainerUser: str = "researcher"
    sPythonVersion: str = "3.12"
    sBaseImage: str = S_DEFAULT_BASE_IMAGE
    sWorkspaceRoot: str = "/workspace"
    sPackageManager: str = "pip"
    listRepositories: List[Dict[str, str]] = field(
        default_factory=list
    )
    listSystemPackages: List[str] = field(
        default_factory=lambda: [
            "gcc", "make", "git", "curl",
            "ca-certificates", "gnupg", "gosu", "time",
        ]
    )
    listPythonPackages: List[str] = field(default_factory=list)
    sPipInstallFlags: str = "--prefer-binary"
    listCondaPackages: List[str] = field(default_factory=list)
    features: FeaturesConfig = field(
        default_factory=FeaturesConfig
    )
    listBinaries: List[Dict[str, str]] = field(
        default_factory=list
    )
    listPorts: List[Dict[str, Any]] = field(
        default_factory=list
    )
    listBindMounts: List[Dict[str, Any]] = field(
        default_factory=list
    )
    listSecrets: List[Dict[str, str]] = field(
        default_factory=list
    )
    reproducibility: ReproducibilityConfig = field(
        default_factory=ReproducibilityConfig
    )
    # networkMode is the setting (ruling D1); bNetworkIsolation is its
    # old spelling, kept in agreement with it by the loader so every
    # reader of either sees one truth. A file that names no mode is
    # UNSTATED and cannot start a container; new projects are written
    # with S_NEW_PROJECT_NETWORK_MODE.
    sNetworkMode: str = S_NETWORK_MODE_UNSTATED
    listAllowedHosts: List[str] = field(default_factory=list)
    bNetworkIsolation: bool = False
    bX11Forwarding: bool = False
    bNeverSleep: bool = False
    iDashboardPort: int = 0
    iCpuLimit: int = 0
    fMemoryLimitGigabytes: float = 0.0
    iPidsLimit: int = I_DEFAULT_PIDS_LIMIT


# Mapping from camelCase YAML keys to Hungarian dataclass fields
_YAML_TO_HUNGARIAN = {
    "projectName": "sProjectName",
    "containerUser": "sContainerUser",
    "pythonVersion": "sPythonVersion",
    "baseImage": "sBaseImage",
    "workspaceRoot": "sWorkspaceRoot",
    "packageManager": "sPackageManager",
    "repositories": "listRepositories",
    "systemPackages": "listSystemPackages",
    "pythonPackages": "listPythonPackages",
    "pipInstallFlags": "sPipInstallFlags",
    "condaPackages": "listCondaPackages",
    "features": "features",
    "binaries": "listBinaries",
    "ports": "listPorts",
    "bindMounts": "listBindMounts",
    "secrets": "listSecrets",
    "reproducibility": "reproducibility",
    "networkIsolation": "bNetworkIsolation",
    "networkMode": "sNetworkMode",
    "allowedHosts": "listAllowedHosts",
    "x11Forwarding": "bX11Forwarding",
    "neverSleep": "bNeverSleep",
    "dashboardPort": "iDashboardPort",
    "cpuLimit": "iCpuLimit",
    "memoryLimitGigabytes": "fMemoryLimitGigabytes",
    "pidsLimit": "iPidsLimit",
}

_HUNGARIAN_TO_YAML = {v: k for k, v in _YAML_TO_HUNGARIAN.items()}

_FEATURES_YAML_TO_HUNGARIAN = {
    "jupyter": "bJupyter",
    "rLanguage": "bRLanguage",
    "julia": "bJulia",
    "database": "bDatabase",
    "dvc": "bDvc",
    "nestedSampling": "bNestedSampling",
    "latex": "bLatex",
    "claude": "bClaude",
    "claudeAutoUpdate": "bClaudeAutoUpdate",
    "codex": "bCodex",
    "codexAutoUpdate": "bCodexAutoUpdate",
    "gemini": "bGemini",
    "geminiAutoUpdate": "bGeminiAutoUpdate",
    "antigravity": "bAntigravity",
    "antigravityAutoUpdate": "bAntigravityAutoUpdate",
    "opencode": "bOpenCode",
    "opencodeAutoUpdate": "bOpenCodeAutoUpdate",
    "cline": "bCline",
    "clineAutoUpdate": "bClineAutoUpdate",
    "openhands": "bOpenHands",
    "openhandsAutoUpdate": "bOpenHandsAutoUpdate",
    "pi": "bPi",
    "piAutoUpdate": "bPiAutoUpdate",
    "gpu": "bGpu",
}

_REPRO_YAML_TO_HUNGARIAN = {
    "zenodoService": "sZenodoService",
    "latexRoot": "sLatexRoot",
    "figuresRoot": "sFiguresRoot",
    "overleaf": "overleaf",
}

_OVERLEAF_YAML_TO_HUNGARIAN = {
    "projectId": "sProjectId",
    "figureDirectory": "sFigureDirectory",
    "pullPaths": "listPullPaths",
}

_VALID_PACKAGE_MANAGERS = {"pip", "conda", "mamba"}


def fdictLoadDefaults():
    """Return default configuration as a plain dictionary."""
    configDefault = ProjectConfig()
    return _fdictConfigToYamlDict(configDefault)


def fconfigLoadFromFile(sFilePath, sExpectedName=None):
    """Read YAML config, merge with defaults, validate, return ProjectConfig.

    Parameters
    ----------
    sFilePath : str
        Path to the YAML configuration file.
    sExpectedName : str, optional
        The name the file must declare. Omitted, it is the registry's
        name for the environment registered at this path (an
        unregistered file declares its own). A transaction that
        rewrote the name BEFORE switching the registry -- a
        containerization -- states the name it wrote instead.

    Returns
    -------
    ProjectConfig
        Validated configuration dataclass instance.
    """
    dictRaw = _fdictReadYaml(sFilePath)
    if not fbNetworkKeysAgree(dictRaw):
        raise ValueError(
            f"Configuration validation failed for '{sFilePath}': networkMode "
            f"{dictRaw.get('networkMode')!r} and networkIsolation "
            f"{dictRaw.get('networkIsolation')!r} disagree; keep one, or make "
            "them agree (isolated is the only mode networkIsolation: true names)."
        )
    dictMerged = _fdictMergeWithDefaults(fdictReconcileNetworkKeys(dictRaw))
    _fnValidateBindMountsForFile(dictMerged, sFilePath)
    _fnRequireTextRepositoryRefs(dictMerged, sFilePath)
    if not fbValidateConfig(dictMerged):
        raise ValueError(
            f"Configuration validation failed for '{sFilePath}'."
        )
    _fnRequireNameAgreesWithRegistry(
        dictMerged.get("projectName", ""), sFilePath, sExpectedName)
    return _fconfigFromYamlDict(dictMerged)


class EnvironmentNameDisagreementError(ValueError):
    """A registered vaibify.yml names its environment differently.

    The registry is the authority on an environment's NAME and the file
    on its SETTINGS. Everything Docker knows the environment by -- the
    container, its volumes, its image tag -- is named from the file's
    ``projectName`` when it is created, so a file that a ``git pull``
    changed would otherwise start, build or repair the environment
    under another name's resources. A ``ValueError``, so every handler
    of an unloadable configuration already catches it.
    """

    def __init__(self, sEnvironmentName, sFileName, sConfigPath):
        super().__init__(
            fsDescribeNameDisagreement(sEnvironmentName, sFileName))
        self.sEnvironmentName = sEnvironmentName
        self.sFileName = sFileName
        self.sConfigPath = sConfigPath


def fsDescribeNameDisagreement(sEnvironmentName, sFileName):
    """Return the one sentence every refusal of a disagreeing file shows."""
    import shlex
    sProject = shlex.quote(sEnvironmentName)
    return (
        f"This vaibify.yml names the environment '{sFileName}', but this "
        f"computer has it registered as '{sEnvironmentName}'. If it was "
        "renamed on another computer, rename it here to match: vaibify do "
        f"rename-environment -p {sProject} "
        f"{shlex.quote('sNewName=' + sFileName)} bDryRun=false. Otherwise "
        f"put '{sEnvironmentName}' back in the file: vaibify do "
        f"restore-environment-name -p {sProject}."
    )


def fsReadDeclaredProjectName(sFilePath):
    """Return the ``projectName`` a vaibify.yml declares, or "" when unreadable.

    For a reader that must SHOW a disagreement rather than refuse on it
    (the environments listing): it reads the one key, validates
    nothing, and never raises, so a file that cannot be read is
    reported by the surfaces that load it, never as a disagreement.
    """
    try:
        dictRaw = _fdictReadYaml(sFilePath)
    except (OSError, ValueError, TypeError, yaml.YAMLError):
        return ""
    jsonName = dictRaw.get("projectName", "")
    return jsonName if isinstance(jsonName, str) else str(jsonName)


def _fnRequireNameAgreesWithRegistry(sFileName, sFilePath, sExpectedName):
    """Refuse a vaibify.yml whose projectName is not the environment's name."""
    if sExpectedName is None:
        from vaibify.config.registryManager import (
            fdictFindProjectByConfigPath,
        )
        dictProject = fdictFindProjectByConfigPath(sFilePath)
        sExpectedName = (dictProject or {}).get("sName") or ""
        if not sExpectedName:
            return
    if sFileName != sExpectedName:
        raise EnvironmentNameDisagreementError(
            sExpectedName, sFileName, sFilePath)


def _fnValidateBindMountsForFile(dictMerged, sFilePath):
    """Refuse a mount list with the validator's own sentence.

    Run before the boolean validation so a researcher reads WHY the
    entry was refused -- an unknown key, the retired ``readOnly``, a
    denied path, a read-write mount over this very file's directory --
    rather than "validation failed". The directory of the file is the
    project directory a read-write mount may not cover.
    """
    listMounts = dictMerged.get("bindMounts") or []
    if not isinstance(listMounts, list):
        return
    try:
        fnValidateBindMountList(
            listMounts,
            sProjectDirectory=os.path.dirname(os.path.realpath(sFilePath)),
        )
    except BindMountValidationError as errorMount:
        raise ValueError(
            f"Configuration validation failed for '{sFilePath}': "
            f"{errorMount}"
        ) from errorMount


def fnSaveToFile(config, sFilePath):
    """Write a ProjectConfig instance to a YAML file.

    Parameters
    ----------
    config : ProjectConfig
        Configuration to serialize.
    sFilePath : str
        Destination file path.
    """
    dictYaml = _fdictConfigToYamlDict(config)
    pathOutput = Path(sFilePath)
    pathOutput.parent.mkdir(parents=True, exist_ok=True)
    with open(pathOutput, "w", encoding="utf-8") as fileHandle:
        yaml.safe_dump(
            dictYaml, fileHandle,
            default_flow_style=False, sort_keys=False,
        )


# The one top-level line a rename rewrites. Column 0 is what makes it
# top-level in a block mapping; the trailing comment and the line ending
# are kept so every other byte of the file survives.
_REGEX_PROJECT_NAME_LINE = re.compile(
    r"^projectName[ \t]*:[^\r\n]*?(?P<sComment>[ \t]+#[^\r\n]*)?"
    r"(?P<sEnding>\r?\n|\Z)",
    re.MULTILINE,
)


def fbaRenderConfigWithProjectName(baConfig, sNewName):
    """Return a vaibify.yml's bytes with only its ``projectName`` line changed.

    A tracked ``vaibify.yml`` is shared through git, so a rename must be
    a ONE-LINE change: re-rendering the whole file (what this function
    did until 2026-12-03) rewrote every line of a hand-written file and
    conflicted with any edit another clone made to it. Every other byte
    -- comments, quoting, blank lines, key order -- is kept. The result
    is VALIDATED, so an already-broken file cannot be stranded under a
    new name, and it must parse to the original mapping with only
    ``projectName`` replaced: ``ValueError`` otherwise.
    """
    sConfig = baConfig.decode("utf-8")
    sRewritten = _fsReplaceProjectNameLine(sConfig, sNewName)
    _fnRequireOnlyProjectNameChanged(sConfig, sRewritten, sNewName)
    return sRewritten.encode("utf-8")


def _fsReplaceProjectNameLine(sConfig, sNewName):
    """Return ``sConfig`` with its single top-level projectName line rewritten."""
    listMatches = list(_REGEX_PROJECT_NAME_LINE.finditer(sConfig))
    if len(listMatches) != 1:
        raise ValueError(
            "vaibify.yml must name projectName on exactly one top-level "
            "line to be renamed")
    matchLine = listMatches[0]
    sLine = (
        "projectName: " + _fsRenderProjectNameValue(sNewName)
        + (matchLine.group("sComment") or "") + matchLine.group("sEnding")
    )
    return sConfig[:matchLine.start()] + sLine + sConfig[matchLine.end():]


def _fsRenderProjectNameValue(sNewName):
    """Return the name as YAML writes it, quoted only where YAML must quote.

    A name YAML would otherwise read as another type (``yes``, ``null``,
    ``123``) comes back quoted, because the emitter quotes exactly what
    would not round-trip as a string.
    """
    sRendered = yaml.safe_dump(
        {"projectName": str(sNewName)},
        default_flow_style=False, width=float("inf"),
    )
    return sRendered.split(":", 1)[1].strip()


def _fnRequireOnlyProjectNameChanged(sConfig, sRewritten, sNewName):
    """Refuse a rewrite that changed anything but projectName, or is invalid."""
    dictOriginal = yaml.safe_load(sConfig)
    if not isinstance(dictOriginal, dict):
        raise ValueError("vaibify.yml is not a mapping, so it cannot be renamed")
    dictExpected = dict(dictOriginal)
    dictExpected["projectName"] = sNewName
    if yaml.safe_load(sRewritten) != dictExpected:
        raise ValueError(
            "rewriting the projectName line would change more than the "
            "name; edit vaibify.yml by hand")
    if not fbValidateConfig(dictExpected):
        raise ValueError(
            f"the configuration is invalid under the name {sNewName!r}")


def fconfigFromYamlDict(dictRaw):
    """Merge a camelCase YAML dict with defaults and return ProjectConfig.

    Parameters
    ----------
    dictRaw : dict
        Raw camelCase configuration dictionary (may be partial).

    Returns
    -------
    ProjectConfig
        Fully-populated configuration dataclass instance.
    """
    dictMerged = _fdictMergeWithDefaults(fdictReconcileNetworkKeys(dictRaw))
    return _fconfigFromYamlDict(dictMerged)


def fdictReconcileNetworkKeys(dictRaw):
    """Return the dict with ``networkMode`` and ``networkIsolation`` agreeing.

    Ruling D1, revised 2026-11-04: ``networkIsolation: true`` alone
    still derives ``isolated``, but ``false`` alone derives NOTHING,
    because the old boolean cannot express a three-way choice: ``false``
    said only "not isolated", never "open", and reading it as open was
    the silent default this revision removes. A file that names only
    the new key gets the old one derived; a file that names both is
    left alone here and refused by validation when they disagree.
    """
    dictResult = dict(dictRaw)
    bHasMode = "networkMode" in dictResult
    bHasIsolation = "networkIsolation" in dictResult
    if bHasIsolation and not bHasMode:
        if dictResult["networkIsolation"] is True:
            dictResult["networkMode"] = S_NETWORK_MODE_ISOLATED
    elif bHasMode and not bHasIsolation:
        dictResult["networkIsolation"] = (
            dictResult["networkMode"] == S_NETWORK_MODE_ISOLATED)
    return dictResult


def fdictNetworkKeysForMode(sMode):
    """Return ``{networkMode, networkIsolation}`` written for one mode.

    The one place a writer composes the two spellings, so a written
    file can never contradict itself: isolated is the only mode
    ``networkIsolation: true`` names (ruling D1).
    """
    return {"networkMode": sMode,
            "networkIsolation": sMode == S_NETWORK_MODE_ISOLATED}


def fbNetworkKeysAgree(dictConfig):
    """False only when both network keys are present and contradict each other."""
    if "networkMode" not in dictConfig or "networkIsolation" not in dictConfig:
        return True
    return dictConfig["networkIsolation"] is (
        dictConfig["networkMode"] == S_NETWORK_MODE_ISOLATED)


def fbValidateConfig(dictConfig):
    """Validate required fields and types in a camelCase config dict."""
    if not isinstance(dictConfig, dict):
        return False
    listChecks = [
        _fbValidateProjectName,
        _fbValidatePackageManager,
        _fbValidateCondaPackages,
        _fbValidateListFields,
        _fbValidateRepositories,
        _fbValidateFeatures,
        _fbValidateDashboardPort,
        _fbValidateResourceLimits,
        _fbValidateNetworkMode,
    ]
    return all(fnCheck(dictConfig) for fnCheck in listChecks)


def _fbValidateNetworkMode(dictConfig):
    """Check networkMode, allowedHosts and their agreement with networkIsolation.

    An UNSTATED mode (no key) passes on purpose: a config that fails to
    load vanishes from the dashboard, and a project the researcher can
    still see and correct is the better failure. Only a present value
    outside the mode set is refused.
    """
    sMode = dictConfig.get("networkMode")
    if sMode is not None and sMode not in T_NETWORK_MODES:
        return False
    if not isinstance(dictConfig.get("networkIsolation", False), bool):
        return False
    listAllowedHosts = dictConfig.get("allowedHosts", [])
    if not isinstance(listAllowedHosts, list):
        return False
    from vaibify.docker.egressAllowlist import fbIsAllowedHostEntry
    if not all(isinstance(sEntry, str) and fbIsAllowedHostEntry(sEntry)
               for sEntry in listAllowedHosts):
        return False
    return fbNetworkKeysAgree(dictConfig)


# A repository ``name`` is a path basename (the clone directory); a
# ``destination`` is an in-workspace relative path (where the clone is
# moved). Both are interpolated into ``container.conf`` records of the
# form ``name|url|branch|install_method[|destination]``, so ``|`` and the
# record separators must never appear in any field, and ``name`` must not
# be a traversal component or a vaibify-managed / repo-root directory.
_S_SAFE_REPO_NAME = re.compile(r"^[A-Za-z0-9._-]+$")
_S_SAFE_GIT_REF = re.compile(r"^[A-Za-z0-9._/-]+$")
_SET_RESERVED_REPO_NAMES = frozenset({".vaibify", ".git", ".", ".."})
_SET_VALID_INSTALL_METHODS = frozenset({
    "c_and_pip", "pip_no_deps", "pip_editable", "scripts_only", "reference",
})
_I_MAX_REPO_FIELD_LENGTH = 256
# container.conf field/record delimiters plus NUL, forbidden in every field.
_S_FORBIDDEN_FIELD_CHARS = "|\n\r\x00"
# Shell metacharacters and whitespace additionally forbidden in a URL. The
# scp-like git form (``git@host:path``) is preserved: ``@ : / . - _ ~`` and
# alphanumerics are allowed; command-injection characters are not.
_S_URL_FORBIDDEN_CHARS = _S_FORBIDDEN_FIELD_CHARS + " \t;&$()<>`\"'\\*?{}[]"
# The only transports git may be handed. ``ext::`` runs an arbitrary command
# and ``file://`` reads an arbitrary host path, so both — and every other
# scheme — are refused. The scp-like form (``user@host:path``) has no
# ``://`` and is matched separately.
_TUPLE_SAFE_URL_SCHEMES = ("https://", "http://", "git://", "ssh://")
_S_SCP_LIKE_URL = re.compile(r"^[A-Za-z0-9._~-]+@[A-Za-z0-9._~-]+:.+$")


def _fbHasForbiddenFieldChar(sValue):
    """True if a field contains a container.conf delimiter or NUL."""
    return any(sChar in sValue for sChar in _S_FORBIDDEN_FIELD_CHARS)


def _fbIsSafeRepositoryName(sName):
    """True when a repo name is a safe, non-reserved path basename.

    The name derives the clone SOURCE path ``${WORKSPACE}/${name}``, so an
    unvalidated name is the same collision/deletion primitive as an
    unvalidated destination, on the source side — a name of ``data`` clones
    straight onto a ``/workspace/data`` bind mount with no traversal at all,
    and a name of ``.git`` turns ``/workspace`` back into a repository root.
    """
    if not sName or len(sName) > _I_MAX_REPO_FIELD_LENGTH:
        return False
    if sName in _SET_RESERVED_REPO_NAMES:
        return False
    return bool(_S_SAFE_REPO_NAME.match(sName))


def _fbIsSafeRepositoryUrl(sUrl):
    """True when a repo URL is metacharacter-free and uses a vetted transport.

    Beyond the shell-metacharacter and length checks, the URL must not begin
    with ``-`` — git would parse a leading-dash "URL" as an OPTION
    (``--upload-pack=…``, ``-oProxyCommand=…``), a remote-code primitive — and
    its transport must be one of ``https:// http:// git:// ssh://`` or the
    scp-like ``user@host:path`` form. Permissive git schemes such as ``ext::``
    (runs a command) and ``file://`` (reads an arbitrary host path) are
    refused.
    """
    if not sUrl or len(sUrl) > _I_MAX_REPO_FIELD_LENGTH:
        return False
    if any(sChar in sUrl for sChar in _S_URL_FORBIDDEN_CHARS):
        return False
    if sUrl.startswith("-"):
        return False
    if sUrl.startswith(_TUPLE_SAFE_URL_SCHEMES):
        return True
    return bool(_S_SCP_LIKE_URL.match(sUrl))


def _fbIsSafeGitRef(sRef):
    """True when a branch/ref uses only the safe git-ref charset (or empty)."""
    if not sRef:
        return True
    if not isinstance(sRef, str):
        return False
    if len(sRef) > _I_MAX_REPO_FIELD_LENGTH or ".." in sRef:
        return False
    return bool(_S_SAFE_GIT_REF.match(sRef))


def _fnRequireTextRepositoryRefs(dictConfig, sFilePath):
    """Refuse a branch, tag or commit YAML read as something but text.

    An unquoted tag ``1.10`` arrives as the number 1.1, so converting it
    back would name another version.
    """
    listRepos = dictConfig.get("repositories")
    for dictRepo in listRepos if isinstance(listRepos, list) else []:
        jsonRef = dictRepo.get("branch") if isinstance(dictRepo, dict) else None
        if jsonRef is not None and not isinstance(jsonRef, str):
            raise ValueError(
                f"Configuration validation failed for '{sFilePath}': the "
                f"branch of repository '{dictRepo.get('name')}' was read as "
                f"{jsonRef!r}, not as text; put it in quotes."
            )


def _fbIsSafeRepositoryDestination(sDestination):
    """True when a destination is an in-workspace relative path (or empty).

    An empty destination means "clone in place, do not relocate," so it is
    valid and contributes no destination path to the overlap checks.
    """
    if not sDestination:
        return True
    if len(sDestination) > _I_MAX_REPO_FIELD_LENGTH:
        return False
    if _fbHasForbiddenFieldChar(sDestination):
        return False
    return not (
        posixpath.isabs(sDestination) or ".." in sDestination.split("/")
    )


def _fbValidateRepositoryEntry(dictRepo):
    """Validate one repository entry's type, name, url, ref, method, dest."""
    if not isinstance(dictRepo, dict):
        return False
    if not _fbIsSafeRepositoryName(dictRepo.get("name") or ""):
        return False
    if not _fbIsSafeRepositoryUrl(dictRepo.get("url") or ""):
        return False
    if not _fbIsSafeGitRef(dictRepo.get("branch") or ""):
        return False
    sMethod = dictRepo.get("installMethod") or "pip_editable"
    if sMethod not in _SET_VALID_INSTALL_METHODS:
        return False
    return _fbIsSafeRepositoryDestination(dictRepo.get("destination") or "")


def _fbValidateRepositories(dictConfig):
    """Reject unsafe repository entries and colliding source/dest paths.

    Validates every entry's fields, then checks that no repository's
    derived SOURCE (``${WORKSPACE}/${name}``) or DESTINATION
    (``${WORKSPACE}/${destination}``) path collides with a bind mount,
    another entry, or the entry's own source — the full class of the
    name/destination path-collision hazard, at the host validation layer.
    """
    listRepos = dictConfig.get("repositories") or []
    if not isinstance(listRepos, list):
        return False
    if not all(_fbValidateRepositoryEntry(dictRepo) for dictRepo in listRepos):
        return False
    return _fbRepositoryPathsAreSafe(dictConfig)


def _ftRepositoryPaths(sWorkspace, dictRepo):
    """Return ``(sSourceAbs, sDestAbs-or-None)`` for one repo, normalized."""
    sSourceAbs = posixpath.normpath(
        posixpath.join(sWorkspace, dictRepo.get("name") or "")
    )
    sDestination = dictRepo.get("destination") or ""
    if not sDestination:
        return (sSourceAbs, None)
    return (
        sSourceAbs,
        posixpath.normpath(posixpath.join(sWorkspace, sDestination)),
    )


def _fbRepositoryPathsAreSafe(dictConfig):
    """True when every repo source/dest path clears all overlap rules."""
    sWorkspace = posixpath.normpath(
        dictConfig.get("workspaceRoot") or "/workspace"
    )
    listBindTargets = _flistAbsoluteBindTargets(dictConfig)
    listEntries = [
        _ftRepositoryPaths(sWorkspace, dictRepo)
        for dictRepo in dictConfig.get("repositories") or []
        if isinstance(dictRepo, dict) and (dictRepo.get("name") or "")
    ]
    return (
        _fbNoBindOverlap(listEntries, listBindTargets)
        and _fbNoSameEntryOverlap(listEntries)
        and _fbNoCrossEntryOverlap(listEntries)
    )


def _fbNoBindOverlap(listEntries, listBindTargets):
    """True when no repo source or destination overlaps a bind target."""
    for sSourceAbs, sDestAbs in listEntries:
        for sPath in (sSourceAbs, sDestAbs):
            if sPath is None:
                continue
            if any(
                _fbPathsOverlapCaseInsensitive(sPath, sBind)
                for sBind in listBindTargets
            ):
                return False
    return True


def _fbNoSameEntryOverlap(listEntries):
    """True when no destination sits inside or above its own source.

    An exact no-op (destination resolves to the source) is allowed; any
    other overlap would move a directory into itself or delete part of its
    own source.
    """
    for sSourceAbs, sDestAbs in listEntries:
        if sDestAbs is None or sDestAbs.lower() == sSourceAbs.lower():
            continue
        if _fbPathsOverlapCaseInsensitive(sSourceAbs, sDestAbs):
            return False
    return True


def _fbNoCrossEntryOverlap(listEntries):
    """True when no entry's source/dest overlaps another entry's source/dest.

    Catches duplicate/case-colliding names (equal sources) and one repo's
    clone target silently becoming another's relocation target.
    """
    for iFirst, tFirst in enumerate(listEntries):
        listFirst = [sPath for sPath in tFirst if sPath is not None]
        for iSecond, tSecond in enumerate(listEntries):
            if iFirst == iSecond:
                continue
            listSecond = [sPath for sPath in tSecond if sPath is not None]
            for sPathFirst in listFirst:
                if any(
                    _fbPathsOverlapCaseInsensitive(sPathFirst, sPathSecond)
                    for sPathSecond in listSecond
                ):
                    return False
    return True


def _fbPathsOverlapCaseInsensitive(sFirst, sSecond):
    """Case-insensitive equal-or-nested overlap of two absolute paths."""
    return _fbContainerPathsOverlap(sFirst.lower(), sSecond.lower())


def _fbContainerPathsOverlap(sFirst, sSecond):
    """True when two absolute paths are equal or nest in either direction.

    Deleting ``sDestAbs`` harms a bind mount whether the mount IS that
    path, sits under it (recursively deleted), or contains it (its
    contents deleted) — so overlap is checked in both directions.
    """
    if sFirst == sSecond:
        return True
    return (
        sFirst.startswith(sSecond + "/")
        or sSecond.startswith(sFirst + "/")
    )


def _flistAbsoluteBindTargets(dictConfig):
    """Return every bind mount's container-side target as an absolute path.

    Unlike the earlier workspace-relative collector, this keeps a mount
    at the workspace root (and any target that is an ancestor of a
    customized workspace), so the overlap check can catch a relocation
    that would delete into it.
    """
    listTargets = []
    for dictMount in dictConfig.get("bindMounts") or []:
        if not isinstance(dictMount, dict):
            continue
        sTarget = dictMount.get("container") or ""
        if sTarget:
            listTargets.append(posixpath.normpath(sTarget))
    return listTargets


def _fdictReadYaml(sFilePath):
    """Read a YAML file and return its contents as a dictionary."""
    pathFile = Path(sFilePath)
    if not pathFile.exists():
        raise FileNotFoundError(
            f"Configuration file not found: '{sFilePath}'"
        )
    with open(pathFile, "r", encoding="utf-8") as fileHandle:
        dictContents = yaml.safe_load(fileHandle)
    if dictContents is None:
        return {}
    if not isinstance(dictContents, dict):
        raise TypeError(
            f"Expected YAML mapping in '{sFilePath}', "
            f"got {type(dictContents).__name__}."
        )
    return dictContents


def _fdictMergeWithDefaults(dictRaw):
    """Merge raw YAML dict with defaults, preserving user overrides."""
    dictDefaults = fdictLoadDefaults()
    dictMerged = copy.deepcopy(dictDefaults)
    for sKey, value in dictRaw.items():
        if sKey == "features" and isinstance(value, dict):
            dictMerged.setdefault("features", {})
            dictMerged["features"].update(value)
        elif sKey == "reproducibility" and isinstance(value, dict):
            _fnMergeReproducibility(dictMerged, value)
        else:
            dictMerged[sKey] = value
    return dictMerged


def _fnMergeReproducibility(dictMerged, dictReproUser):
    """Merge user reproducibility settings into merged config."""
    dictMerged.setdefault("reproducibility", {})
    for sKey, value in dictReproUser.items():
        if sKey == "overleaf" and isinstance(value, dict):
            dictMerged["reproducibility"].setdefault(
                "overleaf", {}
            )
            dictMerged["reproducibility"]["overleaf"].update(
                value
            )
        else:
            dictMerged["reproducibility"][sKey] = value


# The DOCKER-identifier rule: a name that is also a valid Docker object
# name, because a container project interpolates it into ``docker run
# --name``/``--hostname``, image tags and volume names, none of which
# admit a space. Container projects must satisfy it; it is enforced at
# container creation (registryRoutes), not here, because only a
# container turns the name into a Docker object.
#
# LOWERCASE, and that is the strictest of the three uses rather than an
# aesthetic preference: `docker run --name` accepts capitals, but an
# IMAGE REPOSITORY NAME does not, and the name becomes one of those
# too. This pattern admitted capitals until 2026-08-21, so vaibify
# accepted names it could never build: a project called
# "AI-Greenhouse" passed every validator, ran a conversion, rewrote its
# config, re-registered itself, and then died at `docker build -t
# AI-Greenhouse:base` with "repository name must be lowercase" -- after
# the researcher had answered every question the wizard asked.
_RE_DOCKER_SAFE_NAME = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,62}$")

# The STORAGE rule every mode must satisfy: safe to persist in
# vaibify.yml, to use as a host lock/keep-alive filename
# (containerLock.fsLockPathFor, keepAliveManager), as the host lease
# key, and to pass as a subprocess argv element. It ADMITS an internal
# space so a host sandbox can be named "AI Greenhouse", and still
# forbids the path separators, the container.conf record delimiters
# (``|`` and newlines), control characters and NUL that the Docker rule
# forbade. Every subprocess call in the package is argv-list, never
# ``shell=True``, so a space is never a command-injection vector; it is
# the path separators, record delimiters, control characters and NUL
# that an argv element must not carry into a filename or a delimited
# record.
_RE_STORAGE_SAFE_NAME = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9 _.-]{0,62}$")


def fbIsDockerSafeName(sName):
    """Return True iff the name is a valid Docker identifier."""
    return (
        isinstance(sName, str)
        and _RE_DOCKER_SAFE_NAME.match(sName) is not None
    )


def fbIsStorageSafeName(sName):
    """Return True iff the name is safe to store, lock on, and pass as argv.

    Admits an internal space (a host sandbox may be "AI Greenhouse") and
    forbids leading or trailing whitespace, path separators, the
    container.conf record delimiters, control characters and NUL. This
    is the rule for every mode; container mode additionally requires
    ``fbIsDockerSafeName``.
    """
    if not isinstance(sName, str) or not sName.strip():
        return False
    if sName != sName.strip():
        return False
    return _RE_STORAGE_SAFE_NAME.match(sName) is not None


def _fbValidateProjectName(dictConfig):
    """Check that projectName is safe to store, lock on, and pass as argv.

    A space is admitted so a host sandbox can be named "AI Greenhouse".
    The stricter Docker-identifier rule is not applied here: only a
    container turns the name into a Docker object, so container mode
    enforces ``fbIsDockerSafeName`` at creation instead. See
    ``fbIsStorageSafeName``.
    """
    return fbIsStorageSafeName(dictConfig.get("projectName", ""))


def _fbValidatePackageManager(dictConfig):
    """Check that packageManager is one of the allowed values."""
    sManager = dictConfig.get("packageManager", "pip")
    if sManager not in _VALID_PACKAGE_MANAGERS:
        return False
    return True


def _fbValidateCondaPackages(dictConfig):
    """Reject conda packages, which nothing would install.

    ``condaPackages`` is parsed, serialized, and round-tripped, and the
    image build then ignores it entirely: the Dockerfile installs
    Miniforge for a non-pip package manager but has no ``conda
    install`` step, and ``imageBuilder._flistBuildArgPairs`` passes no
    build argument carrying the list. Accepting the field silently
    produced a container without the requested packages.

    Refusing is the honest behaviour until the build wiring exists.
    Declaring packages that never arrive is the same defect class as a
    dashboard reporting a state the container is not in.
    """
    return not dictConfig.get("condaPackages")


def _fbValidateListFields(dictConfig):
    """Check that list-typed fields are actually lists.

    ``bindMounts`` gets extra inspection via
    :func:`bindMountValidator.fnValidateBindMountList`: any host
    path that escapes $HOME or hits a known sensitive prefix
    surfaces as a clear ``vaibify.yml`` validation error.
    """
    listKeys = [
        "repositories", "systemPackages", "pythonPackages",
        "condaPackages", "binaries", "ports",
        "bindMounts", "secrets",
    ]
    for sKey in listKeys:
        value = dictConfig.get(sKey)
        if value is not None and not isinstance(value, list):
            return False
    return _fbValidateBindMountSafety(dictConfig)


def _fbValidateBindMountSafety(dictConfig):
    """Apply the bind-mount allowlist check; return False on violation."""
    listMounts = dictConfig.get("bindMounts") or []
    try:
        fnValidateBindMountList(listMounts)
    except BindMountValidationError:
        return False
    return True


def _fbValidateDashboardPort(dictConfig):
    """Check that dashboardPort, if present, is a valid TCP port number.

    Zero means "not yet assigned" and is the default. A non-zero value
    must be a usable user-space port so a typo in vaibify.yml cannot
    point the dashboard at a privileged or out-of-range port.
    """
    iPort = dictConfig.get("dashboardPort", 0)
    if not isinstance(iPort, int) or isinstance(iPort, bool):
        return False
    if iPort == 0:
        return True
    return 1024 <= iPort <= 65535


def _fbValidateResourceLimits(dictConfig):
    """Check that cpuLimit and memoryLimitGigabytes, if present, are sane.

    Zero means "no explicit limit" and is the default for both. A
    non-zero cpuLimit must be a positive integer. A non-zero memory
    limit must be at least 0.25 GB, so a typo in vaibify.yml cannot
    produce a container that Docker refuses to start or that dies on
    its first Python import.
    """
    iCpuLimit = dictConfig.get("cpuLimit", 0)
    if not isinstance(iCpuLimit, int) or isinstance(iCpuLimit, bool):
        return False
    if iCpuLimit < 0:
        return False
    fMemory = dictConfig.get("memoryLimitGigabytes", 0.0)
    if isinstance(fMemory, bool) or not isinstance(
        fMemory, (int, float)
    ):
        return False
    if not (fMemory == 0 or fMemory >= 0.25):
        return False
    return _fbValidatePidsLimit(dictConfig)


def _fbValidatePidsLimit(dictConfig):
    """Check that pidsLimit, if present, is a positive integer.

    The limit bounds how many processes the container may hold, which
    is what stops a fork storm from taking the host down with it. There
    is no "unlimited" spelling: the default is generous (a 63-worker
    pool whose workers each run 63 BLAS threads needs about 4,000), and
    a researcher who needs more raises the number.
    """
    iPidsLimit = dictConfig.get("pidsLimit", I_DEFAULT_PIDS_LIMIT)
    if not isinstance(iPidsLimit, int) or isinstance(iPidsLimit, bool):
        return False
    return iPidsLimit > 0


def _fbValidateFeatures(dictConfig):
    """Check that features values are booleans."""
    dictFeatures = dictConfig.get("features")
    if dictFeatures is None:
        return True
    if not isinstance(dictFeatures, dict):
        return False
    for sKey, value in dictFeatures.items():
        if not isinstance(value, bool):
            return False
    return True


def _fconfigFromYamlDict(dictYaml):
    """Convert a camelCase YAML dict into a ProjectConfig instance."""
    dictHungarian = _fdictConvertTopLevel(dictYaml)
    featuresConfig = _ffeaturesFromDict(
        dictYaml.get("features", {})
    )
    reproConfig = _freproFromDict(
        dictYaml.get("reproducibility", {})
    )
    dictHungarian["features"] = featuresConfig
    dictHungarian["reproducibility"] = reproConfig
    dictHungarian["bNetworkIsolation"] = (
        dictHungarian.get("sNetworkMode", S_NETWORK_MODE_UNSTATED)
        == S_NETWORK_MODE_ISOLATED)
    return ProjectConfig(**dictHungarian)


def _fdictConvertTopLevel(dictYaml):
    """Map top-level camelCase keys to Hungarian field names."""
    dictResult = {}
    for sYamlKey, sHungarianKey in _YAML_TO_HUNGARIAN.items():
        if sYamlKey in dictYaml:
            dictResult[sHungarianKey] = dictYaml[sYamlKey]
    return dictResult


def _ffeaturesFromDict(dictFeatures):
    """Build a FeaturesConfig from a plain dict."""
    dictMapped = {}
    for sYamlKey, sField in _FEATURES_YAML_TO_HUNGARIAN.items():
        if sYamlKey in dictFeatures:
            dictMapped[sField] = dictFeatures[sYamlKey]
    return FeaturesConfig(**dictMapped)


def _freproFromDict(dictRepro):
    """Build a ReproducibilityConfig from a plain dict."""
    dictMapped = {}
    for sYamlKey, sField in _REPRO_YAML_TO_HUNGARIAN.items():
        if sYamlKey in dictRepro and sYamlKey != "overleaf":
            dictMapped[sField] = dictRepro[sYamlKey]
    dictMapped["overleaf"] = _foverleafFromDict(
        dictRepro.get("overleaf", {})
    )
    return ReproducibilityConfig(**dictMapped)


def _foverleafFromDict(dictOverleaf):
    """Build an OverleafConfig from a plain dict."""
    dictMapped = {}
    for sYamlKey, sField in _OVERLEAF_YAML_TO_HUNGARIAN.items():
        if sYamlKey in dictOverleaf:
            dictMapped[sField] = dictOverleaf[sYamlKey]
    return OverleafConfig(**dictMapped)


def _fdictConfigToYamlDict(config):
    """Convert a ProjectConfig instance to a camelCase YAML dict."""
    dictResult = _fdictScalarFieldsToYaml(config)
    dictResult["features"] = _fdictFeaturesToYaml(config.features)
    dictResult["reproducibility"] = _fdictReproToYaml(
        config.reproducibility
    )
    return dictResult


def _fdictScalarFieldsToYaml(config):
    """Convert scalar and list fields of ProjectConfig to YAML dict.

    An unstated network mode writes NO ``networkMode`` key: saving a
    loaded legacy file must not write ``networkMode: ''``, which
    validation would then refuse, and the absence is the whole fact.
    """
    dictFields = _fdictAllScalarFieldsToYaml(config)
    if config.sNetworkMode == S_NETWORK_MODE_UNSTATED:
        del dictFields["networkMode"]
    return dictFields


def _fdictAllScalarFieldsToYaml(config):
    """Return every scalar and list field as a YAML dict, in file order."""
    return {
        "projectName": config.sProjectName,
        "containerUser": config.sContainerUser,
        "pythonVersion": config.sPythonVersion,
        "baseImage": config.sBaseImage,
        "workspaceRoot": config.sWorkspaceRoot,
        "packageManager": config.sPackageManager,
        "repositories": config.listRepositories,
        "systemPackages": config.listSystemPackages,
        "pythonPackages": config.listPythonPackages,
        "pipInstallFlags": config.sPipInstallFlags,
        "condaPackages": config.listCondaPackages,
        "binaries": config.listBinaries,
        "ports": config.listPorts,
        "bindMounts": config.listBindMounts,
        "secrets": config.listSecrets,
        "networkIsolation": config.bNetworkIsolation,
        "networkMode": config.sNetworkMode,
        "allowedHosts": list(config.listAllowedHosts),
        "x11Forwarding": config.bX11Forwarding,
        "neverSleep": config.bNeverSleep,
        "dashboardPort": config.iDashboardPort,
        "cpuLimit": config.iCpuLimit,
        "memoryLimitGigabytes": config.fMemoryLimitGigabytes,
        "pidsLimit": config.iPidsLimit,
    }


def _fdictFeaturesToYaml(features):
    """Convert FeaturesConfig to a camelCase dict."""
    return {
        "jupyter": features.bJupyter,
        "rLanguage": features.bRLanguage,
        "julia": features.bJulia,
        "database": features.bDatabase,
        "dvc": features.bDvc,
        "nestedSampling": features.bNestedSampling,
        "latex": features.bLatex,
        "claude": features.bClaude,
        "claudeAutoUpdate": features.bClaudeAutoUpdate,
        "codex": features.bCodex,
        "codexAutoUpdate": features.bCodexAutoUpdate,
        "gemini": features.bGemini,
        "geminiAutoUpdate": features.bGeminiAutoUpdate,
        "antigravity": features.bAntigravity,
        "antigravityAutoUpdate": features.bAntigravityAutoUpdate,
        "opencode": features.bOpenCode,
        "opencodeAutoUpdate": features.bOpenCodeAutoUpdate,
        "cline": features.bCline,
        "clineAutoUpdate": features.bClineAutoUpdate,
        "openhands": features.bOpenHands,
        "openhandsAutoUpdate": features.bOpenHandsAutoUpdate,
        "pi": features.bPi,
        "piAutoUpdate": features.bPiAutoUpdate,
        "gpu": features.bGpu,
    }


def _fdictReproToYaml(configRepro):
    """Convert ReproducibilityConfig to a camelCase dict."""
    return {
        "zenodoService": configRepro.sZenodoService,
        "latexRoot": configRepro.sLatexRoot,
        "figuresRoot": configRepro.sFiguresRoot,
        "overleaf": _fdictOverleafToYaml(configRepro.overleaf),
    }


def _fdictOverleafToYaml(configOverleaf):
    """Convert OverleafConfig to a camelCase dict."""
    return {
        "projectId": configOverleaf.sProjectId,
        "figureDirectory": configOverleaf.sFigureDirectory,
        "pullPaths": configOverleaf.listPullPaths,
    }
