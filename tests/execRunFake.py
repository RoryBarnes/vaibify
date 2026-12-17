"""A docker-py API fake whose execs run through a container's ``exec_run`` fake.

Vaibify no longer calls docker-py's ``Container.exec_run``: that call
creates and starts an exec in one step, leaving no moment to register
the exec id, so ``vaibify.docker.execRegistry.ftRunRegisteredExec``
makes the same two API calls with the registration between them. The
unit tests below were written against ``exec_run`` and assert on the
command, user and environment it received. :class:`ExecRunBackedApi`
answers ``exec_create`` / ``exec_start`` / ``exec_inspect`` by handing
the reassembled ``exec_run`` keywords to the container's own fake, so
those assertions keep reading the logical exec rather than its
transport. It is a model of how docker-py's ``exec_run`` decomposes,
nothing more: the registration ordering is asserted separately, in
``tests/testExecRegistrationSeam.py``, against a recording fake.
"""

from types import SimpleNamespace

__all__ = ["ExecRunBackedApi", "fnRouteExecsThroughExecRun"]

# The keywords docker-py's exec_run hands to exec_start rather than to
# exec_create; ``tty`` goes to both and is read from the create side.
_T_START_ONLY_KEYWORDS = ("detach", "stream", "socket", "demux")


class ExecRunBackedApi:
    """``client.api`` for one fake container, answered by its ``exec_run``."""

    def __init__(self, containerFake):
        self._containerFake = containerFake
        self.dictCreatedExecs = {}
        self.dictExitCodes = {}

    def exec_create(self, sContainer, *listArguments, **dictKeywords):
        sExecId = f"{len(self.dictCreatedExecs) + 1:064x}"
        self.dictCreatedExecs[sExecId] = (listArguments, dict(dictKeywords))
        return {"Id": sExecId}

    def exec_start(self, sExecId, **dictKeywords):
        listArguments, dictCreateKeywords = self.dictCreatedExecs[sExecId]
        dictRunKeywords = dict(dictCreateKeywords)
        for sKey in _T_START_ONLY_KEYWORDS:
            if sKey in dictKeywords:
                dictRunKeywords[sKey] = dictKeywords[sKey]
        iExitCode, outputExec = self._containerFake.exec_run(
            *listArguments, **dictRunKeywords,
        )
        self.dictExitCodes[sExecId] = iExitCode
        return outputExec

    def exec_inspect(self, sExecId):
        return {"ExitCode": self.dictExitCodes.get(sExecId)}


def fnRouteExecsThroughExecRun(containerFake):
    """Give a fake container the ``client.api`` the registered exec drives."""
    containerFake.client = SimpleNamespace(api=ExecRunBackedApi(containerFake))
    return containerFake
