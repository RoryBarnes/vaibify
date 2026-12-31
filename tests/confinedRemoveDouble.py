"""Answer the confined delete for a test double that holds its files in memory.

The route's doubles keep a container's files in a dictionary, so the
real program has no directory to walk there. This models the program's
CONTRACT over that dictionary and nothing more: a file goes when it is
present and, where a digest was recorded, its bytes hash to it; a group
goes whole or not at all; a protected name that is the same path is
never removed. Links, identity by inode and the walk itself cannot be
modelled in a dictionary and are not: ``tests/testConfinedRemove.py``
proves those against real directories, with the real program.
"""

import hashlib
import json

from vaibify.docker import confinedRemove
from vaibify.docker.dockerConnection import ExecResult

_T_SETTLED = ("ready", confinedRemove.S_STATUS_ABSENT)


def fbIsTheConfinedRemoveProgram(listCommand):
    """True when an argument vector runs the confined delete's program."""
    return bool(listCommand) and listCommand[-1] == (
        confinedRemove.flistRemoveProgramArguments()[-1])


def _fsJudgeInMemory(dictFiles, sPath, dictFile, listProtectedPaths):
    if sPath not in dictFiles:
        return confinedRemove.S_STATUS_ABSENT
    if sPath in listProtectedPaths:
        return confinedRemove.S_STATUS_SAME_FILE
    if dictFile["sSha256"] is not None and hashlib.sha256(
            dictFiles[sPath]).hexdigest() != dictFile["sSha256"]:
        return confinedRemove.S_STATUS_CHANGED
    return "ready"


def _flistSettleInMemory(dictFiles, dictRemoval, fnForgetPath):
    sDirectory = dictRemoval["sDirectory"]
    listPaths = [sDirectory + "/" + dictFile["sName"]
                 for dictFile in dictRemoval["listFiles"]]
    listStatuses = [
        _fsJudgeInMemory(dictFiles, sPath, dictFile, [
            sDirectory + "/" + sName
            for sName in dictRemoval["listProtectedNames"]])
        for sPath, dictFile in zip(listPaths, dictRemoval["listFiles"])]
    bGroupReady = all(sStatus in _T_SETTLED for sStatus in listStatuses)
    for iFile, sStatus in enumerate(listStatuses):
        if sStatus != "ready":
            continue
        listStatuses[iFile] = (
            confinedRemove.S_STATUS_REMOVED if bGroupReady
            else confinedRemove.S_STATUS_KEPT_WITH_ITS_GROUP)
        if bGroupReady:
            fnForgetPath(listPaths[iFile])
    return listStatuses


def ftAnswerConfinedRemove(dictFiles, baStdin, fnForgetPath=None):
    """Apply a confined-delete request to ``dictFiles``; return the answer.

    ``fnForgetPath`` removes one path from the double; the default
    deletes it from ``dictFiles``.
    """
    fnForgetPath = fnForgetPath or dictFiles.__delitem__
    listRemovals = json.loads(baStdin.decode("utf-8"))["listRemovals"]
    return ExecResult(iExitCode=0, sStderr="", sStdout=json.dumps({
        "listOutcomes": [
            _flistSettleInMemory(dictFiles, dictRemoval, fnForgetPath)
            for dictRemoval in listRemovals]}))
