"""Startup observation fixes, ad-hoc package diffing, and build-config patches.

Exercises:
- ``startupObservations`` meanings for ``pip-not-a-package`` and
  ``requirements-dropped``, plus structured warning-line parsing.
- The real ``S_TYPED_READ_AD_HOC_PACKAGES`` and ``S_TYPED_READ_REPO_IMPORTS``
  programs under ``python3 -I``.
- Comment-preserving YAML list appending (including indented block lists)
  and repository field updates.
- Hub control-plane routes in ``configPatchRoutes`` over real FastAPI
  ``TestClient`` with distinct container name and id, including
  kill-confirmed security guards.
"""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from vaibify.config import containerLock
from vaibify.config.projectConfig import fconfigLoadFromFile
from vaibify.docker import dockerConnection
from vaibify.gui import buildConfigPatch, startupObservations
from vaibify.gui.registryRoutes import fnRegisterRegistryRoutes
from vaibify.gui.routes import configPatchRoutes

S_PROJECT_NAME = "demo-build-project"
S_CONTAINER_ID = (
    "7b2f000000000000000000000000000000000000000000000000000000000abc"
)
PATH_DOCKERFILE = (
    Path(__file__).resolve().parent.parent
    / "vaibify" / "containerImage" / "Dockerfile"
)


class _DockerDouble:
    """Minimal DockerConnection double returning canned typed-read answers."""

    def __init__(self, dictSnapshot=None, dictImports=None, sLogs=""):
        self.dictSnapshot = dictSnapshot
        self.dictImports = dictImports
        self.sLogs = sLogs
        self.listSnapshotIds = []
        self.listImportCalls = []
        self.listLogCalls = []

    def fdictReadAdHocPackageSnapshot(self, sContainerId):
        self.listSnapshotIds.append(sContainerId)
        return self.dictSnapshot

    def fdictReadRepositoryImports(self, sContainerId, sRepositoryPath):
        self.listImportCalls.append((sContainerId, sRepositoryPath))
        return self.dictImports

    def fsReadContainerLogsTail(self, sContainerId, iTailLines=400):
        self.listLogCalls.append((sContainerId, iTailLines))
        return self.sLogs


def _fclientBuildHub(tmp_path, sYamlBody, connectionDocker=None):
    pathProject = tmp_path / S_PROJECT_NAME
    pathProject.mkdir(parents=True, exist_ok=True)
    pathConfig = pathProject / "vaibify.yml"
    pathConfig.write_text(
        f"projectName: {S_PROJECT_NAME}\n{sYamlBody}", encoding="utf-8",
    )
    app = FastAPI()
    dictCtx = {"require": lambda *aArgs: None, "docker": connectionDocker}
    configPatchRoutes.fnRegisterAll(app, dictCtx)
    fnRegisterRegistryRoutes(app, dictCtx)
    dictProject = {
        "sName": S_PROJECT_NAME,
        "sDirectory": str(pathProject),
        "sConfigPath": str(pathConfig),
        "sContainerName": S_PROJECT_NAME,
    }
    return TestClient(app), pathConfig, dictProject


def _fsRunTypedRead(sOperation, sPathValue, dictEnv=None):
    sTemplate = dockerConnection._DICT_TYPED_READ_PROGRAMS[sOperation]
    sProgram = sTemplate.replace(
        dockerConnection._S_TYPED_READ_PATH_SLOT,
        dockerConnection._fsTypedReadPathLiteral(sPathValue),
    )
    processResult = subprocess.run(
        [sys.executable, "-I", "-c", sProgram],
        capture_output=True, text=True, env=dictEnv,
    )
    assert processResult.returncode == 0, processResult.stderr
    return processResult.stdout


# ---------------------------------------------------------------------
# Startup observations fixes & parser
# ---------------------------------------------------------------------


def testPipNotAPackageIsRecognizedInObservationCatalog():
    listDescribed = startupObservations.flistDescribeStartupObservations([
        {"sCode": "pip-not-a-package", "sSubject": "sample-repo",
         "sIso": "2026-12-08T00:00:00Z", "sVerdict": "warn"},
    ])
    assert len(listDescribed) == 1
    assert listDescribed[0]["bRecognised"] is True
    assert "installMethod: reference" in listDescribed[0]["sRemedy"]


def testRequirementsDroppedDescriptionMatchesMirrorBehavior():
    sSummary, sRemedy = (
        startupObservations.DICT_OBSERVATION_MEANINGS["requirements-dropped"]
    )
    assert "skipped entirely" not in sSummary
    assert ".vaibify/requirements.txt" in sSummary
    assert "pythonPackages" in sRemedy


def testParseStartupWarningsClassifiesKnownCodesAndIgnoresProse():
    listParsed = startupObservations.flistParseStartupWarnings([
        "sample-repo: requirements-dropped: declared only in the repo file, "
        "absent from the image, no longer installed: Alpha_Pkg beta-tool alpha-pkg",
        "helper-repo: pip-not-a-package: no setup.py or pyproject.toml",
        "helper-repo: clone-branch: remote branch missing",
        "engine-repo: c-build: make opt succeeded but bin/ has no executables",
        "engine-repo: pip-install: pip install -e failed",
        "Secret github_token is not available: run gh auth login.",
    ])
    assert listParsed[0]["sAction"] == "add-packages"
    assert listParsed[0]["listDroppedPackages"] == ["alpha-pkg", "beta-tool"]
    assert listParsed[1]["sAction"] == "set-reference"
    assert listParsed[1]["sSubject"] == "helper-repo"
    assert listParsed[2]["sAction"] == "change-branch"
    assert listParsed[3]["sAction"] == "view-log"
    assert listParsed[4]["sAction"] == "view-log"
    assert listParsed[5]["sAction"] == ""
    assert listParsed[5]["sCode"] == ""


# ---------------------------------------------------------------------
# Dockerfile baseline & live typed-read programs
# ---------------------------------------------------------------------


def testDockerfileRecordsBuildTimePackageBaseline():
    sText = PATH_DOCKERFILE.read_text(encoding="utf-8")
    assert "/etc/vaibify/image-packages.txt" in sText
    assert "chmod 0644 /etc/vaibify/image-packages.txt" in sText


def testTypedReadAdHocPackagesReportsMissingBaselineHonestly(tmp_path):
    sOut = _fsRunTypedRead(
        dockerConnection.S_TYPED_READ_AD_HOC_PACKAGES,
        str(tmp_path / "missing-baseline.txt"),
    )
    dictPayload = json.loads(sOut)
    assert dictPayload["bHasBaseline"] is False
    assert dictPayload["listDistributions"] == []


def testTypedReadAdHocPackagesReadsBaselineAndDistributions(tmp_path):
    pathBaseline = tmp_path / "image-packages.txt"
    pathBaseline.write_text("Alpha_Base\nbeta-base\n", encoding="utf-8")
    sOut = _fsRunTypedRead(
        dockerConnection.S_TYPED_READ_AD_HOC_PACKAGES, str(pathBaseline),
    )
    dictPayload = json.loads(sOut)
    assert dictPayload["bHasBaseline"] is True
    assert dictPayload["listBaseline"] == ["alpha-base", "beta-base"]
    assert isinstance(dictPayload["listDistributions"], list)


def testTypedReadRepoImportsScansSafelyAndSkipsSymlinksAndBadSyntax(tmp_path):
    (tmp_path / "ownpkg").mkdir()
    (tmp_path / "ownpkg" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "run.py").write_text(
        "import yaml\nfrom sklearn.metrics import r2_score\n"
        "import ownpkg\nfrom . import sibling\n",
        encoding="utf-8",
    )
    (tmp_path / "broken.py").write_text("def oops(:\n", encoding="utf-8")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "hook.py").write_text(
        "import hidden_git_mod\n", encoding="utf-8",
    )
    pathOutside = tmp_path.parent / "outside_symlink_target.py"
    pathOutside.write_text("import leaked_symlink_mod\n", encoding="utf-8")
    (tmp_path / "linked.py").symlink_to(pathOutside)
    sOut = _fsRunTypedRead(
        dockerConnection.S_TYPED_READ_REPO_IMPORTS, str(tmp_path),
    )
    dictPayload = json.loads(sOut)
    assert "yaml" in dictPayload["listModules"]
    assert "sklearn" in dictPayload["listModules"]
    assert "hidden_git_mod" not in dictPayload["listModules"]
    assert "leaked_symlink_mod" not in dictPayload["listModules"]
    assert "ownpkg" in dictPayload["listOwn"]
    listMatched = buildConfigPatch.flistMatchImportedPackages(
        ["pyyaml", "scikit-learn", "ownpkg", "unused-pkg"], dictPayload,
    )
    assert listMatched == ["pyyaml", "scikit-learn"]


# ---------------------------------------------------------------------
# Ad-hoc package diff & startup log slicing
# ---------------------------------------------------------------------


def testComputeAdHocPackagesSeparatesTopLevelTransitiveEditableAndDeclared():
    dictSnapshot = {
        "bHasBaseline": True,
        "listBaseline": ["base-pkg"],
        "listDistributions": [
            {"sName": "base-pkg", "bEditable": False, "listRequires": []},
            {"sName": "already_declared", "bEditable": False, "listRequires": []},
            {"sName": "local-repo", "bEditable": True, "listRequires": []},
            {"sName": "top-tool", "bEditable": False,
             "listRequires": ["helper-dep", "base-pkg"]},
            {"sName": "helper-dep", "bEditable": False, "listRequires": []},
        ],
    }
    dictResult = buildConfigPatch.fdictComputeAdHocPackages(
        dictSnapshot, listDeclaredPackages=["already-declared>=1.0"],
    )
    assert dictResult["sState"] == buildConfigPatch.S_PACKAGE_STATE_MEASURED
    assert dictResult["listTopLevel"] == ["top-tool"]
    assert dictResult["listTransitive"] == ["helper-dep"]


def testSliceStartupLogsRedactsTokensAndFiltersAroundSubject():
    sToken = "ghp_1234567890abcdefghijklmnopqrstuvwxyzABCD"
    sRaw = "\n".join([
        "[vaib] start",
        "[vaib] Building other-repo...",
        f"Authorization: Bearer {sToken}",
        "[vaib] Building target-repo...",
        "gcc: error: missing header",
        "[vaib] done",
    ])
    dictFiltered = buildConfigPatch.fdictSliceStartupLogs(
        sRaw, sSubject="target-repo",
    )
    assert dictFiltered["bFiltered"] is True
    assert sToken not in dictFiltered["sLog"]
    assert "gcc: error: missing header" in dictFiltered["sLog"]
    dictFallback = buildConfigPatch.fdictSliceStartupLogs(
        sRaw, sSubject="absent-repo",
    )
    assert dictFallback["bFiltered"] is False
    assert sToken not in dictFallback["sLog"]


# ---------------------------------------------------------------------
# Comment-preserving YAML editing & validation
# ---------------------------------------------------------------------


def testAppendPreservesIndentedBlockListsAndComments(tmp_path):
    sOriginal = (
        f"projectName: {S_PROJECT_NAME}\n"
        "# Hand-written package comment\n"
        "pythonPackages:\n"
        "  - alpha-pkg>=1.0\n"
        "  - beta-tool\n"
        "\n"
        "# Keep this comment before the next key\n"
        "systemPackages: []\n"
    )
    pathConfig = tmp_path / "vaibify.yml"
    pathConfig.write_text(sOriginal, encoding="utf-8")
    os.chmod(str(pathConfig), 0o640)
    dictResult = buildConfigPatch.fdictApplyBuildConfigPatch(
        str(pathConfig),
        listAddPythonPackages=["Alpha_Pkg", "gamma-lib>=2.0"],
        listAddSystemPackages=["libffi-dev"],
    )
    assert dictResult["bApplied"] is True
    assert dictResult["listAddedPythonPackages"] == ["gamma-lib>=2.0"]
    assert dictResult["listSkippedAlreadyPresent"] == ["Alpha_Pkg"]
    assert dictResult["listAddedSystemPackages"] == ["libffi-dev"]
    sAfter = pathConfig.read_text(encoding="utf-8")
    assert "# Hand-written package comment\n" in sAfter
    assert "  - beta-tool\n  - gamma-lib>=2.0\n\n# Keep this comment" in sAfter
    assert "systemPackages:\n- libffi-dev\n" in sAfter
    assert stat.S_IMODE(os.stat(str(pathConfig)).st_mode) == 0o640
    configLoaded = fconfigLoadFromFile(str(pathConfig))
    assert "gamma-lib>=2.0" in configLoaded.listPythonPackages
    assert "libffi-dev" in configLoaded.listSystemPackages


def testAllowHostRoutePreservesIndentedAllowedHostsList(tmp_path):
    clientHttp, pathConfig, dictProject = _fclientBuildHub(
        tmp_path,
        "networkMode: allowlist\nallowedHosts:\n  - first.example.org\n",
    )
    with patch(
        "vaibify.config.registryManager.fdictGetProject",
        return_value=dictProject,
    ), patch(
        "vaibify.config.registryManager.fnRecordReachApproval",
        lambda sName, dictRecord: None,
    ):
        responseHttp = clientHttp.post(
            f"/api/containers/{S_PROJECT_NAME}/network/allow-host",
            json={"sHost": "second.example.org"},
        )
    assert responseHttp.status_code == 200, responseHttp.text
    sText = pathConfig.read_text(encoding="utf-8")
    assert "  - first.example.org\n  - second.example.org\n" in sText


def testRepositoryUpdatesHandleQuotedAndBodyNamesAndInsertMissingFields(tmp_path):
    sOriginal = (
        f"projectName: {S_PROJECT_NAME}\n"
        "repositories:\n"
        '  - url: https://example.org/one.git\n'
        '    name: "repo-one"\n'
        "    branch: old-branch\n"
        "  - name: repo-two\n"
        "    url: https://example.org/two.git\n"
        "    installMethod: pip_editable\n"
    )
    pathConfig = tmp_path / "vaibify.yml"
    pathConfig.write_text(sOriginal, encoding="utf-8")
    dictResult = buildConfigPatch.fdictApplyBuildConfigPatch(
        str(pathConfig),
        listRepositoryUpdates=[
            {"sName": "repo-one", "sBranch": "main",
             "sInstallMethod": "reference"},
            {"sName": "repo-two", "sInstallMethod": "scripts_only"},
        ],
    )
    assert dictResult["bApplied"] is True
    configLoaded = fconfigLoadFromFile(str(pathConfig))
    dictByName = {d["name"]: d for d in configLoaded.listRepositories}
    assert dictByName["repo-one"]["branch"] == "main"
    assert dictByName["repo-one"]["installMethod"] == "reference"
    assert dictByName["repo-two"]["installMethod"] == "scripts_only"


@pytest.mark.parametrize("sBadPackage", [
    "--index-url=https://evil.example",
    "-e .",
    "pkg; rm -rf /",
    "pkg\nnetworkMode: open",
    "https://evil.example/pkg.whl",
    "",
])
def testUnsafePythonPackageSpecificationsAreRejected(sBadPackage):
    assert buildConfigPatch.fbIsSafePythonPackageSpecification(sBadPackage) is False


def testInlineNonEmptyPackageListRaisesConflict(tmp_path):
    pathConfig = tmp_path / "vaibify.yml"
    pathConfig.write_text(
        f"projectName: {S_PROJECT_NAME}\npythonPackages: [alpha-pkg]\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="edit it by hand"):
        buildConfigPatch.fdictPlanBuildConfigPatch(
            str(pathConfig), listAddPythonPackages=["beta-tool"],
        )


# ---------------------------------------------------------------------
# Hub routes & kill-confirmed falsification guards
# ---------------------------------------------------------------------


def testRouteModuleExportsCallableRegisterAll():
    assert callable(configPatchRoutes.fnRegisterAll)


@pytest.mark.falsification
def testAgentLaneCannotPatchBuildConfig(tmp_path):
    """In-container agents have no standing to rewrite host vaibify.yml.

    Kills: dropping fnRejectAgentTokenLane from fdictPatchBuildConfig.
    """
    clientHttp, pathConfig, dictProject = _fclientBuildHub(
        tmp_path, "pythonPackages: []\n",
    )
    sBefore = pathConfig.read_text(encoding="utf-8")
    with patch(
        "vaibify.gui.routes.configPatchRoutes.fdictGetProject",
        return_value=dictProject,
    ):
        responseHttp = clientHttp.post(
            f"/api/containers/{S_PROJECT_NAME}/config-patch",
            json={"listAddPythonPackages": ["gamma-lib"]},
            headers={"X-Vaibify-Session": "agent-token"},
        )
    assert responseHttp.status_code == 403
    assert pathConfig.read_text(encoding="utf-8") == sBefore


@pytest.mark.falsification
def testConfigPatchRejectsNonBuildFields(tmp_path):
    """Only build fields may be sent to /config-patch; reach fields return 422.

    Kills: disabling the unknown-key refusal inside _fnRejectUnknownPatchKeys.
    """
    clientHttp, pathConfig, dictProject = _fclientBuildHub(
        tmp_path, "networkMode: allowlist\npythonPackages: []\n",
    )
    sBefore = pathConfig.read_text(encoding="utf-8")
    with patch(
        "vaibify.gui.routes.configPatchRoutes.fdictGetProject",
        return_value=dictProject,
    ):
        responseHttp = clientHttp.post(
            f"/api/containers/{S_PROJECT_NAME}/config-patch",
            json={
                "listAddPythonPackages": ["gamma-lib"],
                "networkMode": "open",
            },
        )
    assert responseHttp.status_code == 422
    assert pathConfig.read_text(encoding="utf-8") == sBefore


@pytest.mark.falsification
def testDryRunNeverModifiesVaibifyYaml(tmp_path):
    """Dry-run previews return a unified diff without touching vaibify.yml.

    Kills: ignoring bDryRun inside fdictApplyBuildConfigPatch.
    """
    clientHttp, pathConfig, dictProject = _fclientBuildHub(
        tmp_path, "pythonPackages:\n  - alpha-pkg\n",
    )
    sBefore = pathConfig.read_text(encoding="utf-8")
    with patch(
        "vaibify.gui.routes.configPatchRoutes.fdictGetProject",
        return_value=dictProject,
    ):
        responseHttp = clientHttp.post(
            f"/api/containers/{S_PROJECT_NAME}/config-patch",
            json={"listAddPythonPackages": ["beta-tool"], "bDryRun": True},
        )
    assert responseHttp.status_code == 200, responseHttp.text
    dictBody = responseHttp.json()
    assert dictBody["bApplied"] is False
    assert dictBody["bChanged"] is True
    assert "+  - beta-tool" in dictBody["sDiff"]
    assert pathConfig.read_text(encoding="utf-8") == sBefore


@pytest.mark.falsification
def testConfigPatchRespectsLifecycleLock(tmp_path):
    """A held per-name lifecycle lock refuses the write with 409.

    Kills: bypassing fcontextHoldLifecycleLock when applying a patch.
    """
    clientHttp, pathConfig, dictProject = _fclientBuildHub(
        tmp_path, "pythonPackages: []\n",
    )
    sBefore = pathConfig.read_text(encoding="utf-8")
    with patch(
        "vaibify.gui.routes.configPatchRoutes.fdictGetProject",
        return_value=dictProject,
    ), containerLock.fcontextHoldLifecycleLock(S_PROJECT_NAME, "build"):
        responseHttp = clientHttp.post(
            f"/api/containers/{S_PROJECT_NAME}/config-patch",
            json={"listAddPythonPackages": ["beta-tool"], "bDryRun": False},
        )
    assert responseHttp.status_code == 409
    assert pathConfig.read_text(encoding="utf-8") == sBefore


@pytest.mark.falsification
def testAgentLaneCannotReadStartupLogs(tmp_path):
    """Daemon startup logs are denied on the in-container agent lane.

    Kills: dropping fnRejectAgentTokenLane from fdictGetStartupLogs.
    """
    connectionDouble = _DockerDouble(sLogs="[vaib] boot\n")
    clientHttp, _, dictProject = _fclientBuildHub(
        tmp_path, "pythonPackages: []\n", connectionDocker=connectionDouble,
    )
    with patch(
        "vaibify.gui.routes.configPatchRoutes.fdictGetProject",
        return_value=dictProject,
    ), patch(
        "vaibify.gui.routes.configPatchRoutes.fbIsHostProject",
        return_value=False,
    ), patch(
        "vaibify.docker.containerManager.fjsonInspectContainer",
        return_value={"Id": S_CONTAINER_ID, "State": {"Running": True}},
    ):
        responseHttp = clientHttp.get(
            f"/api/containers/{S_PROJECT_NAME}/startup-logs",
            headers={"X-Vaibify-Session": "agent-token"},
        )
    assert responseHttp.status_code == 403
    assert connectionDouble.listLogCalls == []


def testAdHocPackagesRouteUsesInspectedIdDistinctFromName(tmp_path):
    connectionDouble = _DockerDouble(dictSnapshot={
        "bHasBaseline": True,
        "listBaseline": ["base-lib"],
        "listDistributions": [
            {"sName": "base-lib", "bEditable": False, "listRequires": []},
            {"sName": "declared-lib", "bEditable": False, "listRequires": []},
            {"sName": "new-pkg", "bEditable": False, "listRequires": ["sub-pkg"]},
            {"sName": "sub-pkg", "bEditable": False, "listRequires": []},
        ],
    })
    clientHttp, _, dictProject = _fclientBuildHub(
        tmp_path, "pythonPackages:\n  - declared-lib\n",
        connectionDocker=connectionDouble,
    )
    with patch(
        "vaibify.gui.routes.configPatchRoutes.fdictGetProject",
        return_value=dictProject,
    ), patch(
        "vaibify.gui.routes.configPatchRoutes.fbIsHostProject",
        return_value=False,
    ), patch(
        "vaibify.docker.containerManager.fjsonInspectContainer",
        return_value={"Id": S_CONTAINER_ID, "State": {"Running": True}},
    ):
        responseHttp = clientHttp.get(
            f"/api/containers/{S_PROJECT_NAME}/ad-hoc-packages",
        )
    assert responseHttp.status_code == 200, responseHttp.text
    assert connectionDouble.listSnapshotIds == [S_CONTAINER_ID]
    dictBody = responseHttp.json()
    assert dictBody["sState"] == "measured"
    assert dictBody["listTopLevel"] == ["new-pkg"]
    assert dictBody["listTransitive"] == ["sub-pkg"]


def testWarningPackageHintsRefusesTraversalSubjectWithoutDockerCall(tmp_path):
    connectionDouble = _DockerDouble(dictImports={
        "listModules": ["yaml"], "listOwn": [],
    })
    clientHttp, _, dictProject = _fclientBuildHub(
        tmp_path, "pythonPackages: []\n", connectionDocker=connectionDouble,
    )
    with patch(
        "vaibify.gui.routes.configPatchRoutes.fdictGetProject",
        return_value=dictProject,
    ), patch(
        "vaibify.gui.routes.configPatchRoutes.fbIsHostProject",
        return_value=False,
    ):
        responseBad = clientHttp.get(
            f"/api/containers/{S_PROJECT_NAME}/warning-package-hints",
            params={"sSubject": "../etc", "sPackages": "pyyaml"},
        )
    assert responseBad.status_code == 200
    assert responseBad.json() == {"bChecked": False, "listImported": []}
    assert connectionDouble.listImportCalls == []


@pytest.mark.falsification
def testBadPythonPackageIsRefusedBeforeWrite(tmp_path):
    """Unsafe Python package strings fail validation before touching disk.

    Kills: disabling fbIsSafePythonPackageSpecification in _fnValidateAndCollectPythonPackages.
    """
    pathConfig = tmp_path / "vaibify.yml"
    sOriginal = f"projectName: {S_PROJECT_NAME}\npythonPackages: []\n"
    pathConfig.write_text(sOriginal, encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid Python package"):
        buildConfigPatch.fdictApplyBuildConfigPatch(
            str(pathConfig),
            listAddPythonPackages=["--index-url=https://evil.example"],
        )
    assert pathConfig.read_text(encoding="utf-8") == sOriginal


@pytest.mark.falsification
def testBadSystemPackageIsRefusedBeforeWrite(tmp_path):
    """Unsafe system package names fail validation before touching disk.

    Kills: disabling fbIsSafeSystemPackageName in _fnValidateAndCollectSystemPackages.
    """
    pathConfig = tmp_path / "vaibify.yml"
    sOriginal = f"projectName: {S_PROJECT_NAME}\nsystemPackages: []\n"
    pathConfig.write_text(sOriginal, encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid system package"):
        buildConfigPatch.fdictApplyBuildConfigPatch(
            str(pathConfig),
            listAddSystemPackages=["bad;rm -rf /"],
        )
    assert pathConfig.read_text(encoding="utf-8") == sOriginal


@pytest.mark.falsification
def testInvalidRepositoryInstallMethodIsRefusedBeforeWrite(tmp_path):
    """Unknown installMethod values fail validation before touching disk.

    Kills: disabling _SET_VALID_INSTALL_METHODS check in _flistValidateRepositoryUpdates.
    """
    pathConfig = tmp_path / "vaibify.yml"
    sOriginal = (
        f"projectName: {S_PROJECT_NAME}\n"
        "repositories:\n"
        "  - name: repo-one\n"
        "    url: https://example.org/one.git\n"
        "    branch: main\n"
        "    installMethod: pip_editable\n"
    )
    pathConfig.write_text(sOriginal, encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid installMethod"):
        buildConfigPatch.fdictApplyBuildConfigPatch(
            str(pathConfig),
            listRepositoryUpdates=[
                {"sName": "repo-one", "sInstallMethod": "arbitrary_shell"},
            ],
        )
    assert pathConfig.read_text(encoding="utf-8") == sOriginal


@pytest.mark.falsification
def testInvalidRenderedYamlIsRefusedBeforeApply():
    """Rendered YAML failing fbValidateConfig is refused before disk write.

    Kills: disabling fbValidateConfig in _fnValidateRenderedYamlText.
    """
    sBadYaml = f"projectName: {S_PROJECT_NAME}\nnetworkMode: bogus-mode\n"
    with pytest.raises(ValueError, match="failed configuration validation"):
        buildConfigPatch._fnValidateRenderedYamlText(sBadYaml)


@pytest.mark.falsification
def testAtomicWriteValidatesTemporaryFileBeforeReplacing(tmp_path):
    """Atomic replacement refuses and cleans up if temp-file validation fails.

    Kills: skipping fconfigLoadFromFile(sTemporaryPath) in _fnWriteAtomicallyValidated.
    """
    pathConfig = tmp_path / "vaibify.yml"
    sOriginal = f"projectName: {S_PROJECT_NAME}\npythonPackages: []\n"
    pathConfig.write_text(sOriginal, encoding="utf-8")
    with patch(
        "vaibify.config.projectConfig.fconfigLoadFromFile",
        side_effect=ValueError("corrupt candidate"),
    ):
        with pytest.raises(ValueError, match="corrupt candidate"):
            buildConfigPatch._fnWriteAtomicallyValidated(
                str(pathConfig), f"projectName: {S_PROJECT_NAME}\n",
            )
    assert pathConfig.read_text(encoding="utf-8") == sOriginal
    assert not list(tmp_path.glob(".vaibify-yml-*.tmp"))
