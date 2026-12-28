"""A host command or shell starts only on the exact approval.

The hub starts each child suspended, writes its identity to the journal,
and only then approves it. A hub that died in between closed the pipe,
and both launch stubs took the closed pipe for the approval: the command
ran with nobody left to name, stop or account for it.
"""

import os
import pty
import subprocess
import sys
import threading

import pytest

from vaibify.host import hostConnection

pytestmark = pytest.mark.falsification

F_SECONDS = 20


def _fiRunCommandStub(tmp_path, baApproval):
    processChild = subprocess.run(
        ["/bin/bash", "-c", hostConnection._S_GATED_LAUNCH_STUB,
         "vaibifyGatedLaunch", "cat > received; touch ran"],
        input=baApproval, cwd=tmp_path, timeout=F_SECONDS, check=False)
    return processChild.returncode


@pytest.mark.parametrize("baApproval", [
    b"", b"\n", b"GO", b"G\n", b"GOING\n", b" GO\n", b"NO\nGO\n",
])
def test_a_command_never_runs_without_the_exact_approval(
    tmp_path, baApproval,
):
    """End of file, half a line, or any other line: the child exits.

    Kills: running the command whatever the approval line said
    """
    assert _fiRunCommandStub(tmp_path, baApproval) == 126
    assert not (tmp_path / "ran").exists()


def test_an_approved_command_runs_and_gets_its_own_input(tmp_path):
    """The rest of the input belongs to the command, byte for byte.

    Kills: refusing every approval
    """
    assert _fiRunCommandStub(tmp_path, b"GO\n  first\nlast") == 0
    assert (tmp_path / "ran").exists()
    assert (tmp_path / "received").read_bytes() == b"  first\nlast"


def _fnReadTerminalUntilItCloses(iMaster):
    """Read what the shell prints, as the hub does.

    On macOS a shell cannot finish while its output lies unread.
    """
    try:
        while os.read(iMaster, 4096):
            pass
    except OSError:
        pass


def _fiRunTerminalStub(tmp_path, baApproval):
    """Return the exit code of the stub, or of the shell it became."""
    iMaster, iSlave = pty.openpty()
    iGateRead, iGateWrite = os.pipe()
    os.set_inheritable(iGateRead, True)
    processChild = subprocess.Popen(
        [sys.executable, "-I", "-c", hostConnection._S_TERMINAL_LAUNCH_STUB,
         str(iGateRead), "touch shellStarted\n"],
        stdin=iSlave, stdout=iSlave, stderr=iSlave, cwd=tmp_path,
        pass_fds=(iGateRead,), close_fds=True)
    os.close(iSlave)
    os.close(iGateRead)
    threadReader = threading.Thread(
        target=_fnReadTerminalUntilItCloses, args=(iMaster,), daemon=True)
    threadReader.start()
    try:
        if baApproval:
            os.write(iGateWrite, baApproval)
        os.close(iGateWrite)
        os.write(iMaster, b"exit 7\n")
        return processChild.wait(timeout=F_SECONDS)
    finally:
        if processChild.poll() is None:
            processChild.kill()
            processChild.wait(timeout=F_SECONDS)
        threadReader.join(timeout=F_SECONDS)
        os.close(iMaster)


@pytest.mark.parametrize("baApproval", [b"", b"X", b"\0"])
def test_a_shell_never_starts_without_the_exact_approval(
    tmp_path, baApproval,
):
    """The terminal's stub refuses a closed pipe and a wrong byte.

    Kills: starting the shell whatever the approval byte was
    """
    assert _fiRunTerminalStub(tmp_path, baApproval) == 126
    assert not (tmp_path / "shellStarted").exists()


def test_an_approved_shell_starts(tmp_path):
    """The other side, so refusing is not simply what the stub does.

    Kills: refusing every approval byte
    """
    assert _fiRunTerminalStub(tmp_path, b"G") == 7
    assert (tmp_path / "shellStarted").exists()
