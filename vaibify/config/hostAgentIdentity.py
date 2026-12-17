"""The resource identity a Hub's host-agent shell is journaled under.

A host-agent shell is a terminal like any other: it is journaled with
the ``terminal`` kind before its first instruction, drained when its
panel closes, and probed by the journal's automatic resolution if a hub
dies under it. What it is NOT is a shell in an environment, so its
journal key must be one no environment can own. A shared key would put
the agent's record in that environment's journal, where a record that
could not be proven would quarantine the environment, and the
environment's release would drain a shell it never opened.

The two validators differ by exactly one character of length. The
operation journal admits a key of up to 64 characters
(``pidFileRegistry.fbIsSafeRegistryName``), while every environment
name is storage-safe (``projectConfig.fbIsStorageSafeName``), which caps
it at 63. A key of exactly 64 characters is therefore one the journal
accepts and no environment can spell; the falsification test in
``tests/testHostAgentSocket.py`` holds both bounds to that.

Each session mints its own key. Two hubs on one machine then never
write the same journal file, and one record that could not be proven
never blocks the next panel from opening.
"""

__all__ = [
    "S_HOST_AGENT_RESOURCE_PREFIX",
    "I_HOST_AGENT_RESOURCE_LENGTH",
    "fsMintHostAgentResourceId",
    "fbIsHostAgentResourceId",
]

import re
import secrets

S_HOST_AGENT_RESOURCE_PREFIX = "vaibify-host-agent-"
I_HOST_AGENT_RESOURCE_LENGTH = 64
_I_SUFFIX_LENGTH = I_HOST_AGENT_RESOURCE_LENGTH - len(
    S_HOST_AGENT_RESOURCE_PREFIX
)
_RE_HOST_AGENT_RESOURCE_ID = re.compile(
    "^" + re.escape(S_HOST_AGENT_RESOURCE_PREFIX)
    + "[0-9a-f]{" + str(_I_SUFFIX_LENGTH) + "}$"
)


def fsMintHostAgentResourceId():
    """Return a fresh 64-character journal key for one host-agent shell."""
    sSuffix = secrets.token_hex((_I_SUFFIX_LENGTH + 1) // 2)
    return S_HOST_AGENT_RESOURCE_PREFIX + sSuffix[:_I_SUFFIX_LENGTH]


def fbIsHostAgentResourceId(sResourceId):
    """Return True when a key is one this module minted's shape."""
    return isinstance(sResourceId, str) and (
        _RE_HOST_AGENT_RESOURCE_ID.match(sResourceId) is not None
    )
