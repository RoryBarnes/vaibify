"""The rename's one commit cannot move any PROOF level.

A rename commits exactly one file, ``vaibify.yml``, into the repository
vaibify reads. That is safe for the levels only while no level compares
that file: Level 2's remote verifies compare the paths
``publicationScope.flistCollectComparisonPaths`` names, Level 3 the
envelope, and the dashboard's uncommitted-canonical-files check the
root config files. If ``vaibify.yml`` ever joins one of those sets, a
rename would diverge a published copy and drop the project a rung --
the class ``testAdvancingALevelNeverLowersOne`` guards -- and this
test fails first.
"""

import os

import pytest

from vaibify.gui import stateContract
from vaibify.reproducibility import publicationScope
from vaibify.reproducibility.repoFiles import HostRepoFiles


S_CONFIG_FILE = "vaibify.yml"


def _fdictWorkflowDeclaringOutputs():
    return {"listSteps": [{
        "sName": "Fit The Model", "sDirectory": "FitTheModel",
        "saOutputDataFiles": ["fit.json"], "saPlotFiles": ["fit.pdf"],
    }]}


@pytest.mark.falsification
def testNoRemoteVerifyComparesVaibifyYml(tmp_path):
    """Kills: vaibify.yml joining the files every remote verify compares."""
    with open(os.path.join(str(tmp_path), S_CONFIG_FILE), "w",
              encoding="utf-8") as fileConfig:
        fileConfig.write("projectName: envalpha\n")
    listCompared = publicationScope.flistCollectComparisonPaths(
        _fdictWorkflowDeclaringOutputs(), HostRepoFiles(str(tmp_path)))
    assert listCompared, "the scope compares nothing; the test proves nothing"
    assert S_CONFIG_FILE not in listCompared


def testVaibifyYmlIsNotInTheLevelThreeEnvelope():
    assert S_CONFIG_FILE not in publicationScope.TUPLE_LEVEL3_ENVELOPE_PATHS


def testVaibifyYmlIsNotACanonicalRootConfigFile():
    assert S_CONFIG_FILE not in stateContract.TUPLE_ROOT_CONFIG_FILES
