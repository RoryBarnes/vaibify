"""No container can be given the exec registrations or the foreign-exec records.

A container that could write ``~/.vaibify/execRegistry`` could register
its own execs and pass as Vaibify; one that could write
``~/.vaibify/foreignExecs`` could erase the evidence of a foreign exec.
Both live under ``~/.vaibify``, which the bind-mount validator refuses
to mount (``vaibify/config/bindMountValidator.py``). The paths are taken
from each store's own resolver, loaded fresh so the suite's redirect of
the live module does not stand in for the real location, with HOME on a
surrogate so nothing here touches the researcher's home.
"""

import importlib.util
import pathlib

import pytest

from vaibify.config.bindMountValidator import (
    BindMountValidationError, fnValidateBindMount,
)

PATH_PACKAGE = pathlib.Path(__file__).resolve().parent.parent / "vaibify"

T_RECORD_RESOLVERS = (
    ("docker/execRegistry.py", "fsRegistryDirectory"),
    ("config/foreignExecRecords.py", "fsForeignExecDirectory"),
)


def _fsResolveUnredirected(sRelativePath, sResolverName):
    """Return a store's directory from a fresh copy of its module."""
    specModule = importlib.util.spec_from_file_location(
        "unredirected_" + sResolverName, PATH_PACKAGE / sRelativePath)
    moduleFresh = importlib.util.module_from_spec(specModule)
    specModule.loader.exec_module(moduleFresh)
    return getattr(moduleFresh, sResolverName)()


@pytest.mark.falsification
@pytest.mark.parametrize("sRelativePath, sResolverName", T_RECORD_RESOLVERS,
                         ids=[tResolver[1] for tResolver in T_RECORD_RESOLVERS])
def testTheExecRecordsAreRefusedAsABindMount(
    sRelativePath, sResolverName, tmp_path, monkeypatch,
):
    """Kills: removing ``.vaibify`` from the home-relative denylist."""
    sSurrogateHome = str(tmp_path / "surrogateHome")
    monkeypatch.setenv("HOME", sSurrogateHome)
    sDirectory = _fsResolveUnredirected(sRelativePath, sResolverName)
    assert sDirectory.startswith(sSurrogateHome + "/.vaibify/")
    for sHostPath in (sDirectory, sDirectory + "/anExecId"):
        with pytest.raises(BindMountValidationError, match="overlaps the denied"):
            fnValidateBindMount({"host": sHostPath, "container": "/mnt/records"})
