"""The agents a researcher has installed on their own computer.

``vaibify agent`` starts one of them for the researcher, on the host,
in ask-before-acting mode. This module knows which agents exist, finds
the ones on ``PATH``, reads each one's own ``--help`` to learn how to
set that mode, and composes the arguments that start it. It installs
nothing and reads no agent's settings or credentials.

**Ask mode is read, never assumed.** Each vendor has renamed its modes
at least once (Claude Code's ask mode was ``default`` and is now
``manual``), so the value comes from the installed binary's help. An
agent whose help offers no ask-before-acting mode is reported disabled
with the reason, never launched in a mode the researcher did not
choose.

**The fence is one list.** :data:`TUPLE_CONTAINER_ENTRY_COMMANDS` names
every command that enters a container. Each agent that has a deny
mechanism receives a rule for every entry; an agent with none launches
with the fence reported absent. The fence stops an honest mistake, not
a steered agent: exec detection on the hub is the guarantee.
"""

__all__ = [
    "DICT_HOST_AGENT_VENDORS",
    "TUPLE_CONTAINER_ENTRY_COMMANDS",
    "S_CONTAINER_LOGIN_NOTE",
    "fdictReadAgentCapabilities",
    "fdictDetectHostAgent",
    "flistDetectHostAgents",
    "flistInstallGuides",
    "fsGeminiPolicyText",
    "fsWriteGeminiPolicyFile",
    "flistComposeAgentArguments",
    "fsDescribeLaunch",
]

import json
import os
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor

_S_HOST_AGENT_DIRECTORY = os.path.expanduser("~/.vaibify/hostAgent")
_S_GEMINI_POLICY_NAME = "geminiContainerEntryPolicy.toml"
_F_HELP_TIMEOUT_SECONDS = 20.0

DICT_HOST_AGENT_VENDORS = {
    "claude": {
        "sDisplayName": "Claude Code",
        "sExecutable": "claude",
        "sInstallUrl": "https://docs.claude.com/en/docs/claude-code/setup",
    },
    "gemini": {
        "sDisplayName": "Gemini CLI",
        "sExecutable": "gemini",
        "sInstallUrl": "https://github.com/google-gemini/gemini-cli",
    },
    "codex": {
        "sDisplayName": "Codex CLI",
        "sExecutable": "codex",
        "sInstallUrl": "https://github.com/openai/codex",
    },
    "antigravity": {
        "sDisplayName": "Antigravity",
        "sExecutable": "agy",
        "sInstallUrl": "https://antigravity.google/",
    },
}

# Every command that opens a process inside a container. The aliases
# matter: a deny rule matches a command prefix, so `docker container
# exec` slips past a rule written only for `docker exec`.
TUPLE_CONTAINER_ENTRY_COMMANDS = (
    "docker exec",
    "docker container exec",
    "docker attach",
    "docker container attach",
    "docker run",
    "docker container run",
    "docker compose exec",
    "docker-compose exec",
    "colima ssh",
    "limactl shell",
    "vaibify connect",
)

S_CONTAINER_LOGIN_NOTE = (
    "An agent you signed in to inside a container is not signed in on "
    "this computer: install it here and sign in here, following its "
    "own instructions."
)

_S_FENCE_REASON = (
    "Vaibify asks agents on this computer not to enter containers; "
    "ask the researcher to use the container's own terminal instead."
)

_RE_OPTION_LINE = re.compile(r"^ {0,6}-", re.MULTILINE)


def _fsOptionBlock(sHelpText, sOption):
    """Return the help text of one option's definition, or ''.

    An option is defined on a line indented at most six spaces, which
    is how every supported CLI lays out its option list; its block runs
    to the next such line. A mention of the option inside another
    option's description is not its definition and is skipped.
    """
    sDefinitionPattern = (
        r"^ {0,6}(?:-\w,\s*)?" + re.escape(sOption) + r"(?![\w-])"
    )
    matchDefinition = re.search(sDefinitionPattern, sHelpText, re.MULTILINE)
    if matchDefinition is None:
        return ""
    iStart = matchDefinition.start()
    matchNext = _RE_OPTION_LINE.search(sHelpText, matchDefinition.end())
    iEnd = matchNext.start() if matchNext else len(sHelpText)
    return sHelpText[iStart:iEnd]


def _flistQuotedChoices(sBlock):
    """Return the double-quoted words of a help block, in order."""
    return re.findall(r'"([A-Za-z_-]+)"', sBlock)


def _flistDashedValues(sBlock):
    """Return the ``- value:`` entries of a help block, in order."""
    return re.findall(r"^\s+-\s+([a-z][a-z-]*):", sBlock, re.MULTILINE)


def _flistBracketValues(sBlock):
    """Return the comma list inside ``[possible values: ...]``."""
    matchValues = re.search(r"possible values:\s*([^\]]+)\]", sBlock)
    if matchValues is None:
        return []
    return [sValue.strip() for sValue in matchValues.group(1).split(",")]


def _fdictCapabilities(
    listAskArguments, sAskDescription, sDisabledReason,
    bFenceAvailable, bSystemPromptOption,
):
    return {
        "listAskModeArguments": list(listAskArguments),
        "sAskModeDescription": sAskDescription,
        "sDisabledReason": sDisabledReason,
        "bEnabled": bool(listAskArguments),
        "bFenceAvailable": bFenceAvailable,
        "bSystemPromptOption": bSystemPromptOption,
    }


def _fdictReadClaudeCapabilities(sHelpText):
    """Claude Code: ``--permission-mode manual`` (``default`` before)."""
    listChoices = _flistQuotedChoices(
        _fsOptionBlock(sHelpText, "--permission-mode"),
    )
    bFence = bool(_fsOptionBlock(sHelpText, "--disallowedTools"))
    bPrompt = bool(_fsOptionBlock(sHelpText, "--append-system-prompt"))
    for sValue in ("manual", "default"):
        if sValue in listChoices:
            return _fdictCapabilities(
                ["--permission-mode", sValue],
                f"asks before acting (--permission-mode {sValue})",
                "", bFence, bPrompt,
            )
    return _fdictCapabilities(
        [], "", "its --permission-mode offers no ask-before-acting mode",
        bFence, bPrompt,
    )


def _fdictReadGeminiCapabilities(sHelpText):
    """Gemini CLI: ``--approval-mode default`` prompts for approval."""
    listChoices = _flistQuotedChoices(
        _fsOptionBlock(sHelpText, "--approval-mode"),
    )
    bFence = bool(_fsOptionBlock(sHelpText, "--policy"))
    if "default" in listChoices:
        return _fdictCapabilities(
            ["--approval-mode", "default"],
            "asks before acting (--approval-mode default)",
            "", bFence, False,
        )
    return _fdictCapabilities(
        [], "", "its --approval-mode offers no ask-before-acting mode",
        bFence, False,
    )


def _fdictReadCodexCapabilities(sHelpText):
    """Codex CLI: ``untrusted`` when offered, else a read-only sandbox."""
    listApprovals = _flistDashedValues(
        _fsOptionBlock(sHelpText, "--ask-for-approval"),
    )
    listSandboxes = _flistBracketValues(
        _fsOptionBlock(sHelpText, "--sandbox"),
    )
    if "untrusted" in listApprovals:
        return _fdictCapabilities(
            ["--ask-for-approval", "untrusted"],
            "asks before any command it does not trust "
            "(--ask-for-approval untrusted)", "", False, False,
        )
    if "on-request" in listApprovals and "read-only" in listSandboxes:
        return _fdictCapabilities(
            ["--sandbox", "read-only", "--ask-for-approval", "on-request"],
            "can only read until you approve more (--sandbox read-only "
            "--ask-for-approval on-request)", "", False, False,
        )
    return _fdictCapabilities(
        [], "", "its --ask-for-approval and --sandbox offer no "
        "ask-before-acting combination", False, False,
    )


def _fdictReadAntigravityCapabilities(sHelpText):
    """Antigravity: ``--mode`` has no ask-before-acting value today."""
    sBlock = _fsOptionBlock(sHelpText, "--mode")
    matchModes = re.search(r"\(([^)]*)\)", sBlock)
    sModes = matchModes.group(1) if matchModes else "none listed"
    return _fdictCapabilities(
        [], "", f"its --mode offers no ask-before-acting mode "
        f"({sModes})", False, False,
    )


_DICT_CAPABILITY_READERS = {
    "claude": _fdictReadClaudeCapabilities,
    "gemini": _fdictReadGeminiCapabilities,
    "codex": _fdictReadCodexCapabilities,
    "antigravity": _fdictReadAntigravityCapabilities,
}


def fdictReadAgentCapabilities(sAgent, sHelpText):
    """Return what an agent's own ``--help`` says vaibify can set."""
    return _DICT_CAPABILITY_READERS[sAgent](sHelpText or "")


def _fsReadHelpText(sExecutablePath):
    """Return the agent's ``--help`` output, or '' when it cannot run."""
    try:
        processHelp = subprocess.run(
            [sExecutablePath, "--help"], stdin=subprocess.DEVNULL,
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=_F_HELP_TIMEOUT_SECONDS, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return processHelp.stdout + processHelp.stderr


def fdictDetectHostAgent(sAgent):
    """Return one agent's detection record, or None when not on PATH."""
    dictVendor = DICT_HOST_AGENT_VENDORS[sAgent]
    sExecutablePath = shutil.which(dictVendor["sExecutable"])
    if not sExecutablePath:
        return None
    sHelpText = _fsReadHelpText(sExecutablePath)
    if not sHelpText:
        dictCapabilities = _fdictCapabilities(
            [], "", f"`{dictVendor['sExecutable']} --help` did not run",
            False, False,
        )
    else:
        dictCapabilities = fdictReadAgentCapabilities(sAgent, sHelpText)
    return dict(
        dictCapabilities, sAgent=sAgent,
        sDisplayName=dictVendor["sDisplayName"],
        sExecutablePath=sExecutablePath,
    )


def flistDetectHostAgents():
    """Return every installed agent's record, in vendor-table order.

    The help commands run concurrently: one CLI takes over a second to
    print its help, and the chooser waits for all of them.
    """
    listAgents = list(DICT_HOST_AGENT_VENDORS)
    with ThreadPoolExecutor(max_workers=len(listAgents)) as executor:
        listRecords = list(executor.map(fdictDetectHostAgent, listAgents))
    return [dictRecord for dictRecord in listRecords if dictRecord]


def flistInstallGuides():
    """Return each vendor's own install-and-sign-in page."""
    return [
        {"sAgent": sAgent, "sDisplayName": dictVendor["sDisplayName"],
         "sInstallUrl": dictVendor["sInstallUrl"]}
        for sAgent, dictVendor in DICT_HOST_AGENT_VENDORS.items()
    ]


def _fsTomlString(sText):
    """Return a TOML basic string; JSON's escaping is a subset of it."""
    return json.dumps(sText, ensure_ascii=True)


def fsGeminiPolicyText():
    """Return the Gemini policy that denies every container entry."""
    sPrefixes = ", ".join(
        _fsTomlString(sCommand) for sCommand in TUPLE_CONTAINER_ENTRY_COMMANDS
    )
    return (
        "# Written by `vaibify agent` on every launch; edits are replaced.\n"
        "[[rule]]\n"
        'toolName = "run_shell_command"\n'
        f"commandPrefix = [{sPrefixes}]\n"
        'decision = "deny"\n'
        "priority = 999\n"
        f"denyMessage = {_fsTomlString(_S_FENCE_REASON)}\n"
    )


def fsWriteGeminiPolicyFile():
    """Write the policy privately and atomically; return its path."""
    os.makedirs(_S_HOST_AGENT_DIRECTORY, mode=0o700, exist_ok=True)
    sPath = os.path.join(_S_HOST_AGENT_DIRECTORY, _S_GEMINI_POLICY_NAME)
    iHandle, sTemporaryPath = tempfile.mkstemp(
        dir=_S_HOST_AGENT_DIRECTORY, prefix=".policy-",
    )
    try:
        with os.fdopen(iHandle, "w", encoding="utf-8") as fileHandle:
            fileHandle.write(fsGeminiPolicyText())
        os.chmod(sTemporaryPath, 0o600)
        os.replace(sTemporaryPath, sPath)
    except BaseException:
        if os.path.exists(sTemporaryPath):
            os.unlink(sTemporaryPath)
        raise
    return sPath


def _flistClaudeDenyRules():
    return [
        f"Bash({sCommand} *)" for sCommand in TUPLE_CONTAINER_ENTRY_COMMANDS
    ]


def flistComposeAgentArguments(
    dictAgent, sGuideText, sOpeningMessage, sPolicyPath="",
):
    """Return the argv that starts one detected, enabled agent.

    The guide rides the agent's system-prompt option where it has one
    and heads the opening message otherwise. Claude's deny option takes
    any number of values, so the opening message follows ``--``; without
    it the message would be read as one more deny rule.
    """
    if not dictAgent.get("bEnabled"):
        raise ValueError(
            f"{dictAgent['sDisplayName']} cannot be started in ask mode: "
            f"{dictAgent['sDisabledReason']}"
        )
    listArguments = [dictAgent["sExecutablePath"]]
    listArguments += dictAgent["listAskModeArguments"]
    sAgent = dictAgent["sAgent"]
    if dictAgent["bSystemPromptOption"] and sAgent == "claude":
        listArguments += ["--append-system-prompt", sGuideText]
        sPrompt = sOpeningMessage
    else:
        sPrompt = sGuideText + "\n\n" + sOpeningMessage
    if sAgent == "claude":
        if dictAgent["bFenceAvailable"]:
            listArguments += ["--disallowedTools"] + _flistClaudeDenyRules()
        return listArguments + ["--", sPrompt]
    if sAgent == "gemini":
        if dictAgent["bFenceAvailable"] and sPolicyPath:
            listArguments.append("--policy=" + sPolicyPath)
        return listArguments + ["--prompt-interactive", sPrompt]
    return listArguments + [sPrompt]


def fsDescribeLaunch(dictAgent, sWorkingDirectory):
    """Return the plain-English line printed before the agent starts."""
    sName = dictAgent["sDisplayName"]
    if dictAgent["bFenceAvailable"]:
        sFence = (
            "Its own rules deny commands that enter a container (a guard "
            "against mistakes, not a guarantee)."
        )
    else:
        sFence = (
            f"{sName} has no rule vaibify can set to deny commands that "
            f"enter a container, so that guard is off for it."
        )
    return (
        f"Starting {sName} on this computer, not in a container, in "
        f"{sWorkingDirectory}. It {dictAgent['sAskModeDescription']}. "
        f"{sFence} Allow rules in {sName}'s own settings still apply."
    )
