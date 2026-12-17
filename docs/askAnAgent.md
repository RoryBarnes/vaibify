# Ask an Agent

When something on a Hub stops you, such as a build warning, a drift
notice or a failed start, vaibify can open a coding agent to help. The
agent runs on **your own computer**, not inside a container, in the
folder of the environment you are working in. It starts in the mode
that asks before every action, and vaibify has already told it what
you were looking at and how to use vaibify's own commands to fix it.

## QuickStart

1. Click the **?** on a notice, **Help** on either Hub, or look at the
   end of a diagnosis report.
2. Click **Ask an agent**.
3. Choose an agent. Every coding agent vaibify finds on your computer is
   listed, every time; vaibify never remembers a choice for you. An
   agent vaibify cannot start in its ask-before-acting mode is shown
   grayed out, with the reason.
4. A panel opens along the bottom of the window with the agent running.
   It stays open as you move between the Environment Hub, the Project
   Hub and a dashboard. **Hide** shrinks it to its title bar.
5. Answer the agent's questions. It asks before it runs a command or
   changes a file.
6. Click **Close** to end the agent. Vaibify asks first, because closing
   ends the agent and the shell it runs in. Anything the agent started
   in the background on your computer may keep running.

If vaibify finds no coding agent, the chooser links to each vendor's
own installation and sign-in page. Vaibify installs nothing. Signing in
to an agent inside a container does not sign you in on your computer.

## Example Usage

A build warning says a repository could not be cloned. Click the **?**
on the warning, then **Ask an agent**, then **Claude Code**. The agent
starts in the environment's folder already knowing which warning you
were looking at and which repository it names. It might run
`vaibify doctor`, read `vaibify.yml`, and propose correcting the
repository's address there and rebuilding; you approve or refuse each
step.

From a terminal, the same thing is:

```bash
vaibify agent --environment myEnvironment --about buildWarningsBanner \
    --warning clone-auth:analysisPipeline --agent claude
```

## Which agents

Vaibify reads each installed agent's `--help` when you open the chooser,
so what it offers follows the version you have installed.

| Agent | How vaibify sets ask mode | Refuses commands that enter a container |
|-------|---------------------------|------------------------------------------|
| Claude Code | `--permission-mode manual` (`default` on older versions) | Yes, through `--disallowedTools` |
| Gemini CLI | `--approval-mode default` | Yes, through a `--policy` file |
| Codex CLI | `--sandbox read-only --ask-for-approval on-request` | No: Codex has no deny list |
| Antigravity | Not offered: it has no ask-before-acting mode | — |

An agent whose installed version does not offer the option vaibify
needs is listed grayed out, with that reason.

## What the agent can reach

The agent runs with your permissions: your files, your network and your
stored credentials. That is why it can fix problems a container agent
cannot, such as an entry in `vaibify.yml`, a host setting or a Docker
problem, and also why it starts in ask-before-acting mode. Read what it
proposes before you approve it.

It starts in the environment's folder, the one you registered the
environment from. Opened from the Environment Hub with no environment
selected, it starts in your home folder.

Ask mode has one limit to know about: rules you have already written
into that agent's own settings to allow commands without asking still
apply. Vaibify sets the mode; it does not read or rewrite your settings.

## What the agent is told

The opening message is written by the hub from its own text. It names
the Hub you opened it from, the environment, the notice you were
looking at in vaibify's own words, and for a build warning the
warning's meaning from vaibify's catalog and the repository it
concerns. Every agent is also given this guide, which
`vaibify agent --print-guide` prints:

```{include} ../vaibify/hostAgent/guide.md
:heading-offset: 2
```

## The seal

Nothing inside a container can start, steer or write the opening
message of an agent on your computer. The page sends the hub only
names: which agent, which Hub, which environment, which notice, and for
a build warning its catalog code and the repository it concerns. The
hub checks each name against its own records and refuses one it does
not know. The sentence a build warning shows was written inside the
container, so it is never passed on. A repository name is kept only if
it is one the environment's `vaibify.yml` lists, and an unrecognized
warning reaches the agent as "an unrecognized warning" and nothing
more.

Only this browser can start an agent. An agent inside a container,
which holds its own credential for the hub, is refused before anything
is started, and it cannot list which agents are installed.

## Commands run inside a container

An agent on your computer could run commands inside a container with
`docker exec`, and so could you or your editor. Vaibify cannot prevent
that, so it watches for it. Every command vaibify itself runs in a
container is recorded before it starts, and while vaibify's hub is
running it follows Docker's own record of every command started in a
container it manages. A command vaibify did not start puts an
**outside command** chip on that environment's tile. Click it to see
what ran and when. Nothing is locked: the chip says that vaibify can no
longer prove the container is quiet, because it cannot see when what
that command started ends. Stopping or restarting the container clears
it, and `vaibify reconcile <environment>` lists what is still open.

The agents that allow it are also told to refuse commands that enter a
container. That stops mistakes, not a determined or misled agent, which
is why vaibify watches as well.

## Using `vaibify agent` from a terminal

The **Ask an agent** button runs this command in a shell on your
computer, and you can run it yourself.

| Option | Meaning |
|--------|---------|
| `--environment NAME` | A registered environment; the agent starts in its folder. Without one, it starts in your home folder. |
| `--agent NAME` | `claude`, `gemini`, `codex` or `antigravity`. Without it you are asked which installed agent to start. |
| `--about NOTICE` | The Hub notice you were looking at, such as `buildWarningsBanner` or `doctorReport`; `vaibify agent --help` lists them. |
| `--warning CODE:SUBJECT` | A startup warning by its catalog code. The subject is kept only when it names a repository in the environment's `vaibify.yml`. Repeatable. |
| `--hub environment\|project` | The Hub this was opened from, for the opening message. |
| `--print-guide` | Print the guide every agent is given, and exit. |

## Output

The agent's own terminal is the only output: vaibify writes nothing
for it. While the agent's shell is open, vaibify keeps a journal record
of it, as it does for every terminal, under a name of its own that no
environment can have, so the agent's shell never affects an
environment's record.

If the hub stops unexpectedly with the panel open, the shell ends with
its terminal, and so does any agent that exits when its terminal hangs
up; the next hub start proves that and removes the record. An agent
that ignores the hangup keeps running, and its record stays unsettled
rather than being reported as ended. Once you have ended that agent
yourself, `vaibify reconcile vaibify-host-agent-…` (the record's name,
from `~/.vaibify/journal`) proves it and removes the record.

## Limits

- Vaibify sees outside commands only while its hub is running. A
  command started before then, or while no hub was running, is not
  seen, and the chip's window says when watching began.
- When Docker is reached through anything but this computer's own
  socket, another computer's vaibify may have started commands this one
  cannot tell from outside ones, so detection reports itself
  unavailable rather than guess.
- A shell an editor attaches to the container, your own `docker exec`,
  and a hub or CLI running an older vaibify all read as outside
  commands, because none of them records its commands first.
- A command that exits does not clear the chip: what it started may
  still be running. Only a stop or restart of the container clears it.
