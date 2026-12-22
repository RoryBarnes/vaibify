"""The exec registrations and foreign-exec records find their home when asked.

A ``vaibify connect`` child launched by the live CLI lane registered its
exec in the researcher's real ``~/.vaibify/execRegistry`` (2026-12-17):
the registry's directory was a module constant, fixed from the real HOME
when the module was imported, and the suite's redirect never reached the
child. Both stores now resolve the directory from HOME each time they
use it, as every other ``~/.vaibify`` store does, and conftest redirects
the resolvers. These tests fail if either directory is fixed at import,
or resolves outside the test home under the suite's redirect.
"""

import os
import pathlib
import pwd
import subprocess
import sys
import textwrap

import pytest

from vaibify.config import foreignExecRecords
from vaibify.docker import execRegistry

PATH_REPOSITORY = pathlib.Path(__file__).resolve().parent.parent

# Imported under one HOME; HOME then moves before anything is written.
S_CHILD_PROGRAM = textwrap.dedent("""
    import os, sys
    from vaibify.config import foreignExecRecords
    from vaibify.docker import execRegistry
    os.environ["HOME"] = sys.argv[1]
    execRegistry.fnRegisterExecId("a" * 64)
    foreignExecRecords.fnRecordForeignExec("execHomeProbe", "c" * 64, {
        "sExecId": "b" * 64, "sCommand": "true",
        "sStartedIso": "2026-12-17T00:00:00.000000+00:00"})
""")


def _flistFilesUnder(sDirectory):
    return sorted(
        os.path.relpath(os.path.join(sParent, sName), sDirectory)
        for sParent, _, listNames in os.walk(sDirectory) for sName in listNames
    )


@pytest.mark.falsification
def testTheRecordDirectoriesResolveWhenUsedNotWhenImported(tmp_path):
    """Writes follow HOME as it is when they happen.

    Kills: fsRegistryDirectory returning a path fixed at import.
    """
    sImportHome, sUseHome = str(tmp_path / "importHome"), str(tmp_path / "useHome")
    os.makedirs(sImportHome)
    os.makedirs(sUseHome)
    processChild = subprocess.run(
        [sys.executable, "-c", S_CHILD_PROGRAM, sUseHome],
        env=dict(os.environ, HOME=sImportHome, PYTHONPATH=str(PATH_REPOSITORY)),
        cwd=str(tmp_path), capture_output=True, text=True, timeout=120,
    )
    assert processChild.returncode == 0, processChild.stderr
    assert _flistFilesUnder(sImportHome) == [], (
        "a record went where HOME pointed at import, not when it was written")
    listWritten = _flistFilesUnder(os.path.join(sUseHome, ".vaibify"))
    assert os.path.join("execRegistry", "a" * 64) in listWritten
    assert os.path.join("foreignExecs", "execHomeProbe.json") in listWritten


def testTheRecordDirectoriesResolveIntoTheTestHomeUnderTheRedirect(
    fnIsolateVaibifyStateDirectories,
):
    sRealStateRoot = os.path.join(pwd.getpwuid(os.getuid()).pw_dir, ".vaibify")
    for fsResolveDirectory, sSubpath in (
        (execRegistry.fsRegistryDirectory, "execRegistry"),
        (foreignExecRecords.fsForeignExecDirectory, "foreignExecs"),
    ):
        sResolved = fsResolveDirectory()
        assert sResolved == os.path.join(fnIsolateVaibifyStateDirectories, sSubpath)
        assert not (sResolved + os.sep).startswith(sRealStateRoot + os.sep)
    execRegistry.fnRegisterExecId("d" * 64)
    assert execRegistry.fbIsExecRegistered("d" * 64)
    assert os.path.isfile(os.path.join(
        fnIsolateVaibifyStateDirectories, "execRegistry", "d" * 64))
