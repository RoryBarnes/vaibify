"""The container's Antigravity alias starts agy in accept-edits mode.

Measured in a vaibify container (agy 1.5.26): agy's default auto mode
always runs a command in its terminal sandbox, which cannot start there,
so every command failed once before the model re-ran it outside the
sandbox. In accept-edits mode agy asks before a command and then runs
it directly. The alias puts its flag FIRST, because agy honors the last
``--mode`` it is given (measured), so a researcher's own choice wins.
"""

import subprocess
from pathlib import Path

from tests.testAgentChatLifecycle import S_UUID_A, tBash  # noqa: F401


PATH_ENTRYPOINT = (
    Path(__file__).resolve().parents[1]
    / "vaibify" / "containerImage" / "entrypoint.sh"
)


def _fnConfigureShell(pathBashrc):
    subprocess.run(
        ["/bin/bash", "-euc",
         'source "$1"\nfnConfigureAntigravityShell "$2"',
         "_", str(PATH_ENTRYPOINT), str(pathBashrc)],
        capture_output=True, check=True, timeout=30,
    )


def testAntigravityAliasPreservesExistingConfigurationAndDoesNotAccumulate(
        tmp_path):
    pathBashrc = tmp_path / ".bashrc"
    sExisting = "alias researcherCommand='printf kept'\n"
    pathBashrc.write_text(sExisting, encoding="utf-8")
    _fnConfigureShell(pathBashrc)
    sConfigured = pathBashrc.read_text(encoding="utf-8")
    _fnConfigureShell(pathBashrc)
    assert pathBashrc.read_text(encoding="utf-8") == sConfigured
    assert sConfigured.startswith(sExisting)


def testAntigravityAliasStartsAcceptEditsAndLetsTheResearcherChoose(
        tmp_path, tBash):
    _fnConfigureShell(tmp_path / ".bashrc")
    processBash, _, _, _ = tBash("agy --mode plan 'a prompt'")
    assert processBash.stdout.strip() == (
        "[--mode][accept-edits][--mode][plan][a prompt]")
    assert processBash.returncode == 3


def testAntigravityAliasKeepsTheChatRecordAndItsArguments(tmp_path, tBash):
    _fnConfigureShell(tmp_path / ".bashrc")
    processBash, listEvents, _, _ = tBash(
        "agy --conversation " + S_UUID_A + " 'a prompt; $(printf no)'")
    listExpected = ["--mode", "accept-edits", "--conversation", S_UUID_A,
                    "a prompt; $(printf no)"]
    assert processBash.stdout.strip() == "".join(
        "[" + sArgument + "]" for sArgument in listExpected)
    assert listEvents[0]["sProvider"] == "antigravity"
    assert listEvents[0]["sSessionId"] == S_UUID_A
    assert listEvents[0]["listArguments"] == listExpected
    assert listEvents[1] == {"sEvent": "exit", "iStatus": 3}


def testAntigravityAliasKeepsItsUpdateOutOfTheChatRecord(tmp_path, tBash):
    _fnConfigureShell(tmp_path / ".bashrc")
    processBash, listEvents, _, _ = tBash("agy update")
    assert processBash.stdout.strip() == "[--mode][accept-edits][update]"
    assert listEvents == []
