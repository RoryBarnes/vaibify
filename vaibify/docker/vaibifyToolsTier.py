"""The tools tier: vaibify's own files, above the pinned environment.

An image has three tiers. The ENVIRONMENT (the base Dockerfile and the
environment overlays) is what a Level 3 envelope pins and a reader
reproduces with. The TOOLS tier holds vaibify's own shipped files --
the container's startup script, ``vaibify-do``, the isolation check,
the in-container skills and docs, and the Overleaf, LaTeX and Zenodo
helpers. The AGENTS tier holds the coding agents and their
prerequisites. Until the tools had a tier of their own they sat inside
the environment, so updating vaibify meant rebuilding the environment
and losing the Level 3 pin; neither Level 3 lane runs them (the shadow
rerun and ``reproduce.sh`` both bypass the startup script).

This module names the tier and fingerprints what it holds. The image
labels are written by ``imageBuilder``; the closed list of paths the
tools stage may overwrite in an environment is the layer-separation
rule's (``agentLayerSeparation.T_VAIBIFY_TOOL_PATHS``).
"""

import hashlib
import os
import pathlib


__all__ = [
    "S_TOOLS_OVERLAY", "S_TOOLS_FINGERPRINT_LABEL", "S_TOOLS_IMAGE_LABEL",
    "S_TOOLS_DOCKERFILE", "T_EXECUTABLE_TOOL_FILES", "flistToolsSourceFiles",
    "fsComputeVaibifyToolsFingerprint", "fnMarkToolsExecutable",
]

S_TOOLS_OVERLAY = "tools"
S_TOOLS_DOCKERFILE = "Dockerfile.tools"

# A sha256 over Dockerfile.tools and every file it copies. The recipe
# label fingerprints Dockerfile TEXTS only, so it cannot see an edit to
# vaibify-do; this one can, and a container's tools are stale exactly
# when its label differs from the installed vaibify's.
S_TOOLS_FINGERPRINT_LABEL = "vaibify-tools-sha256"

# Stamped on every stage ABOVE the tools stage with the tools stage's
# image ID, and empty on the tools stage itself, so the layer check can
# tell the tools stage's layers from the agents' above them.
S_TOOLS_IMAGE_LABEL = "vaibify-tools-image-id"

# The files of the image's build context that the tools stage copies,
# named as the context names them, beside the package source each is
# staged from.
_T_CONTAINER_IMAGE_TOOL_FILES = (
    S_TOOLS_DOCKERFILE, "entrypoint.sh", "checkIsolation.sh", "vaibifyDo.py",
)
_S_SKILLS_DIRECTORY = "skills"

# The tools a container runs as programs. The tools stage only COPYs,
# and COPY keeps a file's mode, so these are marked in the staged
# context; the package ships them without the executable bit.
T_EXECUTABLE_TOOL_FILES = ("entrypoint.sh", "checkIsolation.sh", "vaibifyDo.py")
_S_STAGED_DOCS_DIRECTORY = "docs-staged"


def flistToolsSourceFiles():
    """Return ``(sContextPath, pathSource)`` for every file the tools stage copies.

    Read from the INSTALLED package, the same sources a build stages, so
    a build and the stale check fingerprint one file set.
    """
    from vaibify.cli.commandBuild import (
        T_CONTAINER_SCRIPT_SOURCES, T_STAGED_DOCS,
    )
    from vaibify.resources import fpathContainerImageRoot
    pathImage = pathlib.Path(fpathContainerImageRoot())
    pathPackage = pathImage.parent
    listFiles = [(s, pathImage / s) for s in _T_CONTAINER_IMAGE_TOOL_FILES]
    listFiles += _flistFilesBelow(pathImage / _S_SKILLS_DIRECTORY,
                                  _S_SKILLS_DIRECTORY)
    listFiles += [(s, pathPackage / "reproducibility" / s)
                  for s in T_CONTAINER_SCRIPT_SOURCES]
    listFiles += [(f"{_S_STAGED_DOCS_DIRECTORY}/{sDestination}",
                   pathPackage.parent / sSource)
                  for sSource, sDestination in T_STAGED_DOCS]
    return sorted(listFiles, key=lambda tFile: tFile[0])


def _flistFilesBelow(pathDirectory, sContextPrefix):
    """Return every regular file under a directory, context-named."""
    listFiles = []
    for sRoot, listDirectories, listNames in os.walk(pathDirectory):
        listDirectories.sort()
        for sName in sorted(listNames):
            pathFile = pathlib.Path(sRoot) / sName
            sRelative = pathFile.relative_to(pathDirectory).as_posix()
            listFiles.append((f"{sContextPrefix}/{sRelative}", pathFile))
    return listFiles


def fnMarkToolsExecutable(sContextDirectory):
    """Give the staged tools the executable bit the tools stage cannot set."""
    for sName in T_EXECUTABLE_TOOL_FILES:
        os.chmod(os.path.join(sContextDirectory, sName), 0o755)


def fsComputeVaibifyToolsFingerprint():
    """Return the sha256 of the tools this vaibify installs, in path order.

    A source that cannot be read is hashed as absent, by name, so a
    missing curated doc changes the fingerprint rather than vanishing
    from it.
    """
    hasherTools = hashlib.sha256()
    for sContextPath, pathSource in flistToolsSourceFiles():
        hasherTools.update(sContextPath.encode("utf-8") + b"\0")
        try:
            hasherTools.update(hashlib.sha256(pathSource.read_bytes()).digest())
        except OSError:
            hasherTools.update(b"absent")
        hasherTools.update(b"\0")
    return hasherTools.hexdigest()
