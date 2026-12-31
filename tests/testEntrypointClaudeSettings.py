"""Claude-settings bash helpers in the container entrypoint.

Source: ``vaibify/containerImage/entrypoint.sh``.
"""

import json
import os
import subprocess

import pytest


_S_ENTRYPOINT = os.path.abspath(
    os.path.join(
        os.path.dirname(__file__), "..", "vaibify",
        "containerImage", "entrypoint.sh",
    )
)


def _fsReadEntrypoint():
    with open(_S_ENTRYPOINT) as fileHandle:
        return fileHandle.read()


def test_auto_update_function_is_defined():
    """Confirm fnConfigureClaudeAutoUpdate exists and reads its flag."""
    sContent = _fsReadEntrypoint()
    assert "fnConfigureClaudeAutoUpdate()" in sContent
    assert "VAIBIFY_CLAUDE_AUTO_UPDATE" in sContent


def _fsMainBlock(sContent):
    """Return the text of the main if-BASH_SOURCE block."""
    iMainStart = sContent.find('"${BASH_SOURCE[0]}" == "${0}"')
    assert iMainStart != -1
    return sContent[iMainStart:]


def _fsWorkspacePhaseBody(sContent):
    """Return the body of the fnRunWorkspacePhase function."""
    iFuncStart = sContent.find("fnRunWorkspacePhase()")
    assert iFuncStart != -1
    return sContent[iFuncStart:iFuncStart + 1200]


def test_workspace_phase_invokes_auto_update_inside_claude_guard():
    """fnConfigureClaudeAutoUpdate must be guarded by command -v claude."""
    sContent = _fsReadEntrypoint()
    sBody = _fsWorkspacePhaseBody(sContent)
    iGuardStart = sBody.find("command -v claude")
    assert iGuardStart != -1
    sAfterGuard = sBody[iGuardStart:iGuardStart + 400]
    assert "fnConfigureClaudeAutoUpdate" in sAfterGuard


def test_persist_runs_before_theme_in_workspace_phase():
    """Symlink must be established before theme writes settings.json."""
    sContent = _fsReadEntrypoint()
    sBody = _fsWorkspacePhaseBody(sContent)
    iPersist = sBody.find("fnPersistInstalledAgentConfigs")
    iGuardStart = sBody.find("command -v claude")
    iTheme = sBody.find("fnConfigureClaudeTheme", iGuardStart)
    iAutoUpdate = sBody.find("fnConfigureClaudeAutoUpdate", iGuardStart)
    assert 0 <= iPersist < iTheme < iAutoUpdate


def test_main_block_invokes_both_phases():
    """The BASH_SOURCE guard must call fnRunRootPhase and fnRunWorkspacePhase."""
    sContent = _fsReadEntrypoint()
    sMain = _fsMainBlock(sContent)
    assert "fnRunRootPhase" in sMain
    assert "fnRunWorkspacePhase" in sMain


def test_theme_function_uses_container_user_home():
    """Theme must write to /home/${CONTAINER_USER}, not ${HOME}."""
    sContent = _fsReadEntrypoint()
    iFunc = sContent.find("fnConfigureClaudeTheme()")
    assert iFunc != -1
    sBody = sContent[iFunc:iFunc + 400]
    assert "/home/${CONTAINER_USER}/.claude" in sBody


def test_auto_update_function_uses_container_user_home():
    """Auto-update must also write under /home/${CONTAINER_USER}."""
    sContent = _fsReadEntrypoint()
    iFunc = sContent.find("fnConfigureClaudeAutoUpdate()")
    assert iFunc != -1
    sBody = sContent[iFunc:iFunc + 600]
    assert "/home/${CONTAINER_USER}/.claude" in sBody


def test_provider_config_migration_replaces_existing_home_directory():
    """A real config directory must become a volume symlink, not nest one."""
    sContent = _fsReadEntrypoint()
    iFunc = sContent.find("fnPersistAgentConfig()")
    sBody = sContent[iFunc:sContent.find("\n}", iFunc)]
    assert 'rm -rf "${sHomeConfig}"' in sBody
    assert 'ln -sfn "${sVolumeConfig}" "${sHomeConfig}"' in sBody


def test_persisting_absent_agent_configs_succeeds():
    """An image without optional CLIs must complete the workspace phase."""
    sScript = (
        'source "' + _S_ENTRYPOINT + '"\n'
        'PATH=/usr/bin:/bin\n'
        'fnPersistInstalledAgentConfigs\n'
    )
    subprocess.run(
        ["bash", "-euc", sScript],
        check=True,
        capture_output=True,
    )


def _fdictConfigureUpdates(tmp_path, sFlag, dictSettings, **dictExtra):
    """Run the real fnConfigureClaudeAutoUpdate against a stand-in claude.

    Returns the settings it left, the arguments claude was started with,
    and the startup warnings. Only the home directory is redirected.
    """
    pathHome = tmp_path / "home"
    (pathHome / ".claude").mkdir(parents=True)
    pathSettings = pathHome / ".claude" / "settings.json"
    pathSettings.write_text(json.dumps(dictSettings))
    pathScript = tmp_path / "entrypoint.sh"
    pathScript.write_text(_fsReadEntrypoint().replace(
        "/home/${CONTAINER_USER}", str(pathHome)))
    pathCalls = tmp_path / "calls"
    pathPrograms = tmp_path / "programs"
    pathPrograms.mkdir()
    pathClaude = pathPrograms / "claude"
    pathClaude.write_text(
        '#!/bin/sh\necho "$@" >> "$CALLS"\nexit "${CLAUDE_EXIT:-0}"\n')
    pathClaude.chmod(0o755)
    dictEnvironment = dict(
        os.environ, CALLS=str(pathCalls), VAIBIFY_CLAUDE_AUTO_UPDATE=sFlag,
        PATH=f"{pathPrograms}{os.pathsep}{os.environ['PATH']}",
        S_CLAUDE_ARM_DIRECTORY=str(tmp_path / "absent"),
    )
    dictEnvironment.update(dictExtra)
    resultProc = subprocess.run(
        ["bash", "-c",
         'source "$1"; set -euo pipefail; fnConfigureClaudeAutoUpdate; '
         'printf "WARNING:%s\\n" "${saStartupWarnings[@]:-}"',
         "bash", str(pathScript)],
        capture_output=True, text=True, env=dictEnvironment,
    )
    assert resultProc.returncode == 0, resultProc.stderr
    return {
        "dictSettings": json.loads(pathSettings.read_text()),
        "sCalls": pathCalls.read_text().strip() if pathCalls.exists() else "",
        "sWarnings": resultProc.stdout.split("WARNING:", 1)[1].strip(),
    }


@pytest.mark.falsification
def test_claude_is_updated_at_start_when_its_own_updater_is_off(tmp_path):
    """A sealed container turns off Claude Code's background updater
    along with its telemetry, so the start must run the update itself.

    Kills: writing the preference and leaving the update to Claude Code.
    """
    dictResult = _fdictConfigureUpdates(
        tmp_path, "true",
        {"theme": "dark", "autoUpdates": True,
         "env": {"DISABLE_AUTOUPDATER": "1", "OTHER": "kept"}},
        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
    )
    assert dictResult["sCalls"] == "update"
    assert dictResult["sWarnings"] == ""
    assert dictResult["dictSettings"] == {
        "theme": "dark", "env": {"OTHER": "kept"}}


@pytest.mark.falsification
def test_auto_update_off_also_stops_the_background_updater(tmp_path):
    """Kills: skipping the start's update but leaving Claude Code free to
    update itself in a container whose network is open."""
    dictResult = _fdictConfigureUpdates(tmp_path, "false", {"theme": "dark"})
    assert dictResult["sCalls"] == ""
    assert dictResult["dictSettings"] == {
        "theme": "dark", "env": {"DISABLE_AUTOUPDATER": "1"}}


@pytest.mark.falsification
def test_the_arm_build_in_an_intel_image_is_never_updated(tmp_path):
    """Kills: replacing the patched build with one that cannot start."""
    dictResult = _fdictConfigureUpdates(
        tmp_path, "true", {}, S_CLAUDE_ARM_DIRECTORY=str(tmp_path))
    assert dictResult["sCalls"] == ""


def test_a_failed_update_is_reported_and_the_start_goes_on(tmp_path):
    dictResult = _fdictConfigureUpdates(tmp_path, "true", {}, CLAUDE_EXIT="3")
    assert dictResult["sWarnings"].startswith("Claude Code: agent-update-failed")


def test_an_isolated_container_defers_the_update(tmp_path):
    dictResult = _fdictConfigureUpdates(
        tmp_path, "true", {}, VAIBIFY_NETWORK_ISOLATED="true")
    assert dictResult["sCalls"] == ""
    assert "agent-update-deferred" in dictResult["sWarnings"]


def test_the_arm_directory_is_the_one_the_overlay_installs_into():
    """The entrypoint recognizes that build only by this path."""
    with open(os.path.join(
        os.path.dirname(_S_ENTRYPOINT), "Dockerfile.claudeArmOnIntel",
    )) as fileHandle:
        sOverlay = fileHandle.read()
    sPath = "/opt/vaibify/claudeArmNative"
    assert f"ARG CLAUDE_ARM_DIRECTORY={sPath}\n" in sOverlay
    assert "${S_CLAUDE_ARM_DIRECTORY:-" + sPath + "}" in _fsReadEntrypoint()
