"""File integrity helpers: path normalization and script-path extraction."""

import posixpath

from .commandUtilities import flistExtractScripts as _flistCommandScripts

__all__ = [
    "flistExtractAllScriptPaths",
]


def _fsNormalizePath(sDirectory, sScript, sRepoRoot=""):
    """Return a script's path, from its step folder in the project repo.

    The container reads file times from its own working folder, so a path
    left relative names no file there and an edited script goes unseen.
    """
    if sScript.startswith("/"):
        return sScript
    sJoined = posixpath.join(sRepoRoot, sDirectory, sScript)
    return posixpath.normpath(sJoined)


def flistExtractAllScriptPaths(dictWorkflow):
    """Extract all unique script paths from all steps."""
    listAllPaths = []
    sRepoRoot = dictWorkflow.get("sProjectRepoPath", "")
    setAdded = set()
    for dictStep in dictWorkflow.get("listSteps", []):
        sDirectory = dictStep.get("sDirectory", "")
        for sKey in ("saDataCommands", "saPlotCommands",
                     "saSetupCommands", "saCommands"):
            for sScript in _flistCommandScripts(
                dictStep.get(sKey, [])
            ):
                sPath = _fsNormalizePath(sDirectory, sScript, sRepoRoot)
                if sPath not in setAdded:
                    listAllPaths.append(sPath)
                    setAdded.add(sPath)
    return listAllPaths
