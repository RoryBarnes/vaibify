"""An environment's name and its vaibify.yml's ``projectName`` must agree.

The registry is the authority on WHICH environment a name means, and
``vaibify.yml`` on its settings. A ``git pull`` can bring in a file that
names the environment differently -- a rename made on another computer,
or a rename reverted here -- and every resource Docker keys by name is
created from the file. ``projectConfig.fconfigLoadFromFile`` therefore
refuses such a file (``EnvironmentNameDisagreementError``), and this
module is the hub's half: the environments listing SHOWS the
disagreement on the tile, with its two remedies, rather than letting
the researcher meet it as a refused start, and a refused start answers
with the refusal's own sentence.
"""

__all__ = [
    "fdictRestoreRegisteredName",
    "fnAnnotateListingWithNameDisagreements",
    "fsDescribeConfigLoadFailure",
]

import os

from vaibify.config import containerLock, projectConfig
from vaibify.config.durableFile import fnWriteFileDurably


def fnAnnotateListingWithNameDisagreements(listContainers):
    """Add ``dictNameDisagreement`` to each tile whose file names it otherwise.

    A tile mid-rename or mid-conversion is skipped: there the file
    legitimately leads the registry until the operation commits, and
    the tile already says what is happening.
    """
    for dictContainer in listContainers:
        dictDisagreement = _fdictNameDisagreementFor(dictContainer)
        if dictDisagreement is not None:
            dictContainer["dictNameDisagreement"] = dictDisagreement


def _fdictNameDisagreementFor(dictContainer):
    """Return the tile's disagreement, or None when the names agree."""
    if (dictContainer.get("dictPendingRename")
            or dictContainer.get("dictPendingConversion")):
        return None
    sName = dictContainer.get("sName") or ""
    sConfigPath = dictContainer.get("sConfigPath") or ""
    if not sName or not sConfigPath:
        return None
    sFileName = projectConfig.fsReadDeclaredProjectName(sConfigPath)
    if not sFileName or sFileName == sName:
        return None
    return {
        "sEnvironmentName": sName,
        "sFileName": sFileName,
        "sMessage": (
            f"vaibify.yml names this environment '{sFileName}', but this "
            f"computer has it registered as '{sName}'. Nothing can start "
            "or build until they agree."
        ),
    }


def fdictRestoreRegisteredName(dictProject):
    """Write the registered name back over the file's ``projectName`` line.

    The second remedy for a disagreement, for a file whose name was
    reverted here (a checkout, a reset) rather than renamed elsewhere.
    One line, like a rename, so it merges; never committed, because the
    name in the file may be a rename someone meant, and committing over
    it would spread the revert. Held under the name's lifecycle lock so
    it cannot interleave with a rename or a start of the same name.
    Raises ``LifecycleLockedError`` while another operation holds the
    name and ``ValueError`` for a file the one-line rewrite refuses.
    """
    sName, sConfigPath = dictProject["sName"], dictProject["sConfigPath"]
    with containerLock.fcontextHoldLifecycleLock(sName, "renamed"):
        with open(sConfigPath, "rb") as fileConfig:
            baConfig = fileConfig.read()
        baRestored = projectConfig.fbaRenderConfigWithProjectName(
            baConfig, sName)
        if baRestored != baConfig:
            fnWriteFileDurably(sConfigPath, baRestored,
                               iMode=os.stat(sConfigPath).st_mode & 0o777)
    return {"bSuccess": True, "sName": sName,
            "bChanged": baRestored != baConfig}


def fsDescribeConfigLoadFailure(dictProject, error):
    """Return the 409 sentence for a vaibify.yml the hub could not load.

    A name disagreement answers with its own sentence, whose remedies
    are a rename or a one-line restore, never "fix the file".
    """
    if isinstance(error, projectConfig.EnvironmentNameDisagreementError):
        return str(error)
    return (
        f"The vaibify.yml for '{dictProject.get('sName', '')}' could "
        f"not be loaded: {error} Fix the file at "
        f"{dictProject['sConfigPath']}, then try again."
    )
