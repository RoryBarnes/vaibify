# Security Model

vaibify assumes that the code running inside a container may be
adversarial. An AI agent writes and runs code there, acts on data the
researcher owns, and may hold credentials for GitHub, Zenodo and
Overleaf. The security posture is defensive by design: the container
receives only what is explicitly granted, credentials live in hardened
stores rather than in the environment, and every command an agent
sends is checked against the container it names at the moment it runs.

This page describes what each control does, what it does not do, and
how the controls are kept from silently eroding.

## The threat model

The defenses are designed to contain four things:

- **Escape to the host file system.** No wholesale host mount and no
  Docker socket. The host paths that *are* mounted are listed under
  [Container isolation](#container-isolation).
- **Exfiltration over the network.** The network mode decides what the
  container can reach: `web` (the default for a new project) gives it no
  route off the host and one way out, a proxy that reaches any public
  host but nothing on your machine or your network; `allowlist` narrows
  that proxy to the hosts the project needs and the hosts you allow;
  `isolated` blocks all traffic in and out; `open` is the whole network
  (see [Network modes](#network-modes)). A reachable host is still a
  channel: in `web` mode that is any public server, and even in
  `allowlist` mode an agent allowed to reach GitHub can push to its own
  fork.
- **Privilege escalation inside the container.** Your code runs as an
  unprivileged user, with no `sudo` and a minimal capability set.
- **One container acting on another.** Each container's agent holds its
  own token, which authorizes that container and no other.
- **The container forging what the dashboard reports.** The programs the
  hub runs inside a container to hash files, read markers and probe
  processes resolve through a fixed system PATH, run Python isolated
  from the agent's user site, and read as a separate read-only user, so
  a program the agent plants cannot answer in their place (see
  [What the hub runs inside the container](#what-the-hub-runs-inside-the-container)).

Credential theft is contained only **partially**: a secret you choose to
mount into a container can be read by every process in it (see
[How secrets are handled](#how-secrets-are-handled)).

vaibify does **not** defend against kernel-level container escapes, and
every control here rests on the container runtime being current:
`runc` and Docker Engine have each had container-breakout fixes, and an
engine behind those fixes makes the seal a courtesy. `vaibify doctor`
reports the engine version; keep it patched. For high-security
workloads, run vaibify inside a virtual machine or use a hardened
container runtime such as gVisor.

**What stays readable inside the container**, by design: the GitHub
token when the project declares that secret (a researcher is not kept
from any repository they normally reach), the coding agents' own
logins and settings on the workspace volume, every `secrets` entry you
declare, and the per-container session token `vaibify-do` uses. Zenodo
and Overleaf tokens are not among them; they never enter the container.

## Container isolation

Every containerized project runs inside a Docker container started with
these restrictions:

| Control | What it means |
|---|---|
| Unprivileged user | The image creates a non-root user with UID 1000 and sets it as the image's default `USER`, so every `docker exec` lands unprivileged. |
| No `sudo` | The image installs no `sudo` binary and writes no sudoers entry. |
| Root only at startup, then `gosu` | The entrypoint starts as root to write a few system paths and fix workspace ownership, then `exec`s itself through `gosu` as the container user. Root exists at container start, but nothing you or an agent run inherits it. |
| Minimal capabilities | The container starts with `--cap-drop ALL` and adds back only the five capabilities the entrypoint needs for that ownership fix and the `gosu` drop. `no-new-privileges` is set, so no setuid binary can regain privileges after the drop. |
| No Docker socket | The daemon socket is never mounted. A bind mount that resolves to a Docker endpoint, is a socket, or contains one is refused (see below). |
| Few host mounts | Files enter and leave through vaibify's own transfer commands, not a shared host directory. Four kinds of host path can be mounted: resolved secret files (read-only, under `/run/secrets`), the repository list a container started on a pinned image syncs from (read-only, at `/etc/vaibify/container.conf`), any `bindMounts` you declare in `vaibify.yml` (read-only unless an entry sets `readWrite: true`), and, only for a project that opts in to `x11Forwarding`, that container's own X authorization directory (read-only) and, on Linux, the X11 socket directory (read-only). |
| Workspace volume | A Docker named volume holds `/workspace` (or your configured `workspaceRoot`). It is not part of the host directory tree. |
| Loopback-only ports | Every forwarded container port is bound to `127.0.0.1` unless that port's entry sets `lanExpose: true`. |
| Network modes | `networkMode: web` (the default for a new project) seals the container behind a proxy that reaches any public host and nothing on the host, the VM or the LAN. `allowlist` uses the same seal with the proxy limited to the enabled agents' services, GitHub, the package indexes, arXiv, the project's repositories and the hosts you allow. `isolated` (the old `networkIsolation: true`) starts the container with `--network none`. `open` is the whole network. No sealing mode can be combined with `x11Forwarding`. |

### Declared bind mounts

Each `bindMounts` entry is validated when the configuration loads and
again when the run arguments are built. Every mount is read-only inside
the container unless its entry sets `readWrite: true`; the retired
`readOnly` key and any other unknown key are refused, so a file written
against the old schema cannot mount read-write by accident. A mount is
refused if it leaves your home directory, contains `..`, or touches
`/etc`, `/root`, your SSH, cloud, GnuPG, Docker or Kubernetes
configuration, all of `~/.config`, an agent CLI's home (`~/.claude`,
`~/.codex`, `~/.gemini`), `~/.gitconfig`, `~/.netrc`, `~/.pypirc`,
`~/.npmrc`, a shell start-up file, `~/Library/LaunchAgents`,
`~/Library/Keychains`, or anything under `~/.vaibify`. A `readWrite`
mount may not be, or contain, the directory holding the project's
`vaibify.yml`: a container that could edit the file declaring its own
mounts and secrets would choose its own confinement at the next start.
A mount's mode is fixed when the container is created, so the readiness
banner and `vaibify doctor` compare the running container's `RW` flag
with the file and say when they differ.
The Docker socket is refused by **resolution and file type**, not by
spelling: every endpoint your Docker configuration names, and any path
that is a socket or contains one, is denied (on Colima, Rancher and
rootless installs the live socket sits inside your home directory).
Mounts are passed with `--mount`, so a missing source stops the start
with a message naming the path instead of becoming an empty directory.
This validation cannot catch a daemon reached over `tcp://` (network
isolation is the control there), or a socket created inside a mounted
directory after validation.

## The hub and the browser

The vaibify hub (the backend that serves the dashboard) runs on the
host, because it orchestrates containers. It binds `127.0.0.1`. On
Linux, when it serves in-container agents, it also binds the Docker
bridge gateway address the daemon reports, because a container's
packets arrive on the bridge interface, not on loopback; on macOS the
daemon's virtual machine forwards them to loopback. A remote session
(see [Connecting to External Resources](externalResources.md)) reaches
a hub on another machine through an SSH tunnel between the two
loopback addresses.

A browser request must carry a per-browser credential obtained through
a one-time capability exchange, and its `Host` header must name a
loopback host and the hub's own port, which blocks DNS rebinding.
Responses carry a Content-Security-Policy. Any path that originates
from a request body, a `project.json` field or a configuration file is
validated against its intended root before the hub opens it. Project
files writable from inside the container (`project.json`, `state.json`,
directory names, the dependency diagram) are treated as untrusted
markup: wrongly typed fields are refused by name, the frontend escapes
through one quote-safe function, and the diagram is shown as an image.

## An agent on the researcher's computer

**Ask an agent** (see [Ask an Agent](askAnAgent.md)) opens a shell on
the host that runs a coding agent with the researcher's own authority.
It is a new host surface, and it is sealed from the containers:

- **Only the browser can open it.** The socket `/ws/host-agent` refuses
  any request carrying an in-container agent's credential before it
  builds anything, whatever origin that request claims, and otherwise
  requires a loopback origin and the browser's own credential. The
  route that lists installed agents refuses the agent lane too, and
  returns names and reasons, never a launch argument or a path.
- **The page sends names, not text.** Which agent, which Hub, which
  environment, which notice, and for a build warning its catalog code
  and repository. Each is checked against a closed set or the
  registry, and an unknown one is refused with its name. The working
  folder comes from the registry, never from the request.
- **The hub writes the opening message.** It is composed from the
  hub's own text: the notice's description, and for a warning its
  meaning from vaibify's catalog. A warning's sentence was written in
  the container and is never passed on. A subject is kept only if the
  environment's `vaibify.yml` lists it as a repository.
- **The hub's own vaibify runs it.** The shell runs `vaibify agent`
  from the package the hub was started from, with every word quoted,
  never a `vaibify` found in the working folder.
- **Ask mode is forced.** Vaibify starts each agent in its
  ask-before-acting mode, and an agent whose mode it cannot set is not
  offered. Allow rules the researcher wrote into an agent's own
  settings still apply; vaibify neither reads nor changes them.
- **The shell is journaled** under a per-session identity no
  environment name can spell, so its record never quarantines, drains
  or reports on an environment.

An agent on the host can still run `docker exec` itself. Where an agent
supports a deny list, vaibify denies every command that enters a
container (`docker exec`, `docker attach`, `docker run`,
`docker compose exec`, `colima ssh`, `limactl shell`, `vaibify
connect`, and their aliases), which stops mistakes but not a determined or misled agent.
The backstop is detection: every exec vaibify creates is registered by
id before it starts, and each hub follows the daemon's exec events for
the containers it manages. An exec no vaibify process registered marks
that environment's quiescence **unproven** until the container stops or
restarts. Attribution is by exec id alone; the reported command is
shown to the researcher as text and never used to decide.

## What the hub runs inside the container

The hub performs its own work in a container through `docker exec`:
git questions, the five-second poll's hashes, test-marker reads,
containment probes. The image's `PATH` leads with the container user's
`~/.local/bin` so that a researcher's pip-installed tools resolve from a
step command, and that directory, like the user site-packages beside
it, belongs to the in-container agent. Until 2026-10-28 the hub's
programs resolved through it too, and two of them ran as root.

Every exec the hub performs now declares one of three lanes
(`vaibify/docker/execLane.py`):

| Lane | Identity | Environment | Used for |
|---|---|---|---|
| hub-internal (default) | the container user | the fixed system PATH (`/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin`, with `/opt/conda/bin` first in a conda image); Python runs as `python3 -I` | git operations, markers, directory probes, the containment probes (these run as root with the same PATH) |
| integrity-read | UID 65532 in the container user's group, `HOME=/` | the hub-internal environment | everything the dashboard poll and the level gates read: the snapshot hasher, typed file reads, marker and plot digests, repository status |
| researcher-command | the container user | the image's own environment, `~/.local/bin` included | step runs, test runs, the terminal, agent CLIs, and the probes that must see the researcher's installed packages |

The read-only user needs no account in the image, so no image is
rebuilt. It reads through the container user's GROUP: the directories
on the way to a file must grant the group its traversal bit, which
Ubuntu's `useradd` gives a home directory (mode 750) and which `/workspace`
has by construction. A project kept under a directory that is private
to the container user (mode 700, Debian's default home) reads as
unknown, never as absent: the existence probes exit non-zero when the
reader is refused, and every gate reports "could not check". What the
reader buys is bounded, and stated: a process the agent
controls cannot ptrace, signal or read the `/proc` entry of a program
that hashes a file for the dashboard, and cannot alter the root-owned
interpreter it runs. The agent can still change a file, which the
dashboard reports as changed, or make one unreadable, which the
dashboard reports as unknown and never as unchanged or deleted. Three
typed reads stay with the container user because they read that
user's private files: the container keyring (read only to move a
Zenodo token out of it), an agent login document and the size of
`/tmp`. The set of execs that opt into the researcher
lane is enumerated in `tests/testExecLaneInvariant.py`; adding one is
a security decision.

A file pulled out of a container (`vaibify pull`, or the dashboard's
pull) is researcher-only. It is read through the confined reader as
the container user, never through the daemon as root, and written on
the host by a confined writer that opens the destination directory
once and refuses a final name that is a link or a directory, so a
read-write bind mount cannot redirect the researcher's copy.

## The per-container agent token

An in-container agent asks the hub to act through `vaibify-do`. When the
dashboard connects to a container, the hub mints a random token for
that container alone and writes it, with the container's ID, into a
file readable only by the container user. The token is distinct from
every other container's token and from any browser credential.

Every agent command names its container in the request path. At the
moment the request arrives, the hub checks that the presented token
belongs to the owner record that currently serves that container ID.
A token minted for one container never authorizes another, an empty
token or an unnamed container fails closed, and a request whose token
does not match is refused without falling through to any other check.

An authorized agent request is then filtered through the action
catalog. Every state-changing route is either marked agent-safe or
explicitly excluded, and the check runs on the server, so an action
refused by `vaibify-do` cannot be reached by calling the hub directly.
Actions that grant trust are researcher-only: clearing a quarantine,
choosing how an image may run, and writing host preferences, among
others.

## How secrets are handled

vaibify never asks you to put a credential in an environment variable,
in shell history, in Git configuration or in a committed file.

1. **Names, not values.** The `secrets` field in `vaibify.yml` lists
   secret *names* and a retrieval method. Values are resolved on demand
   through an established credential manager: `gh auth`, the operating
   system keyring, or Docker secrets.
2. **Read-only files, not variables.** A resolved secret is written to
   a host file with mode 600 inside a per-user directory with mode 700
   in vaibify's own state, then bind-mounted read-only under
   `/run/secrets` in the container. Inside the container, Git reaches
   GitHub through a credential helper that reads the mounted file at
   request time, answers only for `github.com`, and never writes the
   token to disk.
3. **A host file lives exactly as long as some container mounts it.**
   Some Docker setups re-resolve bind-mount sources during later
   operations, and a missing source then breaks the container, so a
   file is never removed while any container, running or stopped,
   mounts it. Each container start writes a new file. When a container
   is removed and the daemon confirms it is gone, its files are deleted
   unless another container mounts them; and every ten minutes the hub
   removes any file in the directory that nothing mounts and that is
   more than an hour old. If vaibify cannot enumerate the live mounts,
   it removes nothing and the Environment Hub says so.
4. **No token in a URL.** Zenodo and GitHub API requests use an
   `Authorization: Bearer` header. Git operations against Overleaf and
   GitHub use a one-shot credential helper that first resets any helper
   list, so the supplied token is the only one Git can use and it never
   appears in a URL.
5. **A secret this host cannot resolve degrades loudly.** The container
   starts without it, and vaibify names the secret, its method and the
   remedy, never its value or where it would be stored.

**Publishing tokens never enter the container.** A Zenodo token lives
only in the host keyring, in an active slot named for the project's
registry identity and the instance; every deposit, publish and token
check runs on the host, and the container keyring holds none. The
Overleaf token likewise stays on the host: a push stages the figures
out through the confined reader and commits from the host, a pull
clones on the host and lands the sources through the confined tree
write, and no container program is handed the token on any channel. A token
an older container still holds is moved out at the next open: staged
on the host as *pending* with a verified read-back, deleted from the
container only once that is recorded, checked against Zenodo from the
host, and spent by nothing until the researcher confirms it in the
dashboard or with `vaibify do decide-migrated-zenodo-token` (the
container keyring is agent-writable, so the token may not be theirs).
Where a token is spent is the researcher's too: each Overleaf project,
Zenodo project record and environment archive is confirmed in a
host-side binding record, on evidence the hub fetched with the
researcher's own token, and pinned to what was reviewed, so an agent
that edits `project.json` cannot redirect a token
([External Resources](externalResources.md)).
No credentials volume is created for a new container; an existing one
is still mounted at every start, because it may hold a token not yet
moved out, until **Delete environment…** on the environment's tile
menu removes it.

**Agent logins inside the container are persistent and shared.** Each
coding agent's login and settings live on the workspace volume. All
agents run as the same container user, so file permissions isolate
nothing between them: treat "one agent was compromised" as "every
configured provider's session was exposed."

## Network modes

A project's `networkMode` in `vaibify.yml` is `web`, `allowlist`,
`open` or `isolated`; `networkIsolation: true` is the old spelling of
`isolated` and is still read (a file that sets the two to disagree is
refused). Every new project is created with `web`, by the wizard and by
`vaibify init`. A file that names no mode, or names only
`networkIsolation: false`, loads and appears on the dashboard but
cannot start a container until one line is written: nothing is read
into it in either direction, neither `open` (which earlier versions
read it as) nor `web`. The start, the build and `vaibify doctor` all
say so with the same sentence, and the settings dialog shows "Choose a
network mode" in its place.

**Open mode** is the whole network. Measured on macOS under Colima
(Docker Engine 28.4.0), a container in open mode reaches every TCP
service on this computer, those listening on loopback only included,
and your network, as well as the public internet. It gives no shell on
the host, no Docker socket and no capabilities; the container is still
a container. Because any unauthenticated or vulnerable service on this
computer could be used by anything running in the container, an AI
agent included, choosing `open` asks first (in the wizard and the
settings dialog), and starting with it needs your approval on this
computer (see [Settings that widen the container's
reach](#settings-that-widen-the-containers-reach)). Choose it only
when the container must talk to a service running here; `web` reaches
the public internet without exposing this computer. The dashboard's
Network row and `vaibify doctor` say when a running container is open,
whatever the file says now: a container created `open` under the old
default stays open until it is created again.

**Web mode** is allowlist mode, described below, with one difference:
its proxy serves `CONNECT` to any host name rather than to a list. The
network, the black-holed resolver, the hub's one pinned destination and
every other refusal are the same, so a raw address and a name that
resolves to a non-public address are still refused, and that address
check is the whole boundary. What it does not close: any public server
is a channel an agent could send data to.

**Allowlist mode** gives the container no route off the host at all and
one way out: an HTTP CONNECT proxy that vaibify runs beside it.

- **The network.** The container joins a Docker network created
  `--internal` with the bridge's gateway mode `isolated` (Docker Engine
  28 or later; an older engine refuses both sealed modes, web and
  allowlist, by name, and there is no fallback to a gatewayed network;
  update the engine, or set `networkMode: open`). `--internal` alone is not the
  seal: such a network's bridge has an address, and every host service
  listening on `0.0.0.0` answers on it. In `isolated` mode the bridge
  has no address and the container no route, so a direct dial to your
  machine, the VM, the LAN or another container fails before a packet
  leaves the machine. The container's resolver points at an address
  that is never routed, so it cannot even look names up.
- **The proxy sidecar.** A digest-pinned `python:3.10-slim` container
  running vaibify's own proxy script (`vaibify/docker/egressProxy.py`,
  shared with the Agent Council) from a read-only bind mount, as an
  unprivileged user with every capability dropped, a read-only root and
  memory, CPU and PID bounds. It sits on the sealed network, bound to
  its address there alone, and on the default bridge. It serves
  `CONNECT` to the allowlisted names on the allowed ports, and refuses:
  anything else, a raw address, an unlisted host or port, an allowed
  name that resolves to a loopback, private, link-local, carrier-grade
  NAT, multicast or 6to4 address, and a tunnel past its concurrency cap.
- **The allowlist** is computed, with every entry's reason in
  `vaibify/docker/egressAllowlist.py`: the enabled agents' login and API
  hosts (the four secondary agents get only their login hosts), GitHub,
  PyPI, the conda channels when the package manager is conda, the npm
  registry when an agent auto-updates, every repository the project
  clones, arXiv (so an agent can read papers), and `allowedHosts`
  (`host` or `host:port`). Zenodo and Overleaf are absent on purpose:
  those operations run on the host.
- **The hub.** `vaibify-do` reaches the hub through the proxy, which
  pins exactly `host.docker.internal:<hub port>`: no other port on that
  name, and no raw address. The port is the one of the hub that
  connected to the container most recently. That hub writes it into a
  host file the proxy mounts read-only, before it tells the agent which
  hub to dial, so a container taken over by a second hub serves that
  hub without a restart. A freshly launched proxy serves no hub until
  one connects. The container's published ports (`ports`, Jupyter) are
  published on the sidecar and relayed to the container.
- **The dashboard** shows the Network row only when there is something
  to act on or to know: a proxy that is down (said in so many words,
  never silent), the destinations the proxy refused recently with their
  counts, a proxy serving a different hub than the dashboard you are
  using (named with both ports, and the remedy), an open container, a
  container whose network disagrees with its file, or a file that names
  no mode. A sealed project whose proxy is running with nothing refused
  shows no row at all. The researcher-only **Allow host** action adds
  one to `allowedHosts` (also `vaibify do allow-network-host`); it takes
  effect when the container is created again. It is not offered for a
  refusal of `host.docker.internal`, which the allowlist never judges.
  Agents cannot extend the allowlist. When the proxy refuses a call
  `vaibify-do` makes, `vaibify-do` exits with code 6 and the proxy's
  reason, and does not tell its agent to reconnect.
- **What it does not close.** Allowed hosts are multi-tenant: an agent
  can push to its own GitHub fork, or send data to the model API it is
  allowed to use.
- **What breaks.** Tools that ignore the proxy variables cannot reach
  the network; git over SSH to hosts other than GitHub is not relayed
  (use HTTPS); a data archive not on the list must be allowed first.
  A pinned image whose `vaibify-do` predates this release cannot stream
  pipeline runs from inside a web- or allowlist-mode container until the image
  is rebuilt; its plain HTTP actions work through the proxy unchanged.

## X11 display forwarding

Graphical programs in the container (a PDF viewer, an interactive plot
window) need the host's X display. Forwarding is **off by default** and
is enabled per project with `x11Forwarding: true` in `vaibify.yml`.

It is opt-in because an X client connected to your display can read
what is drawn on the screen and send keystrokes and mouse events to
other windows. A program in the container that you do not trust,
including a compromised agent, then has a channel out of the container
that the file-system and network controls do not cover. For the same
reason vaibify refuses to start a project that sets `x11Forwarding`
with a sealed network mode, `isolated` (or `networkIsolation: true`),
`web` or `allowlist`: a display channel would defeat the seal.

How a container is admitted to your display:

- **Its own authorization, never a host-wide grant.** When an opted-in
  container starts, vaibify asks the X server (through the X SECURITY
  extension) for an *untrusted* authorization for that one container
  and mounts it read-only at `/run/vaibify/x11/Xauthority`, with
  `XAUTHORITY` pointing there. An untrusted client cannot read other
  windows' contents, grab keystrokes aimed at them, or synthesize input
  through XTEST: what remains is its own windows on your screen. The
  authorization is revoked when the container stops, when the project
  turns `x11Forwarding` off, when the environment is deleted, and when
  the hub finds a recorded container gone. No `xhost` entry is made,
  and the hub withdraws the `+localhost` and `+SI:localuser:$USER`
  entries earlier versions made, so a container without a cookie is
  refused however it reaches the server.
- **What the record holds.** `~/.vaibify/x11/authorizations.json`
  names each container's authorization id, display and directory; the
  cookie itself lives only in the container's own directory, mode 600,
  which no bind mount may reach.
- **The fallback, and what it costs.** XQuartz and the MacPorts X
  server do not implement the SECURITY extension. For such a server,
  or when this computer lacks the libX11 or libXext library vaibify
  asks through, vaibify copies the server's own cookie into the
  container's directory instead. That is full display access, the same a program
  on your Mac has, revocable only by restarting the X server; the
  dashboard's readiness banner and `vaibify doctor` say so for every
  container that holds one.
- **A server restart.** Generated authorizations do not survive an X
  server restart. The hub probes each container's cookie every minute
  and, when the server has lost it, generates a new one and replaces
  the mounted file, so a running container regains its display without
  being created again; the banner reports the renewal.

What vaibify changes on the host when forwarding is on:

- **Linux:** mounts `/tmp/.X11-unix` read-only, beside the
  authorization directory.
- **macOS:** the container reaches the X server over TCP at
  `host.docker.internal`, so the server (XQuartz or the MacPorts X11
  application) must accept network clients. At the first opt-in
  vaibify turns the server's network-client setting on
  (`defaults write <domain> nolisten_tcp -bool false`), starts the
  server, and tells you when it must be quit and started again for the
  setting to take effect. vaibify never turns the setting back off,
  because it cannot know what else you use it for; `vaibify doctor`
  warns when the server accepts network clients and no registered
  project forwards, and prints the command that turns it off.

The display setting is fixed when a container is created. After you
turn `x11Forwarding` on, or install or reconfigure the X server, stop
and start the container so it is created again. A command-line check
reports a running container that was created without it; see [CLI
Reference](cli.md).

## Host mode

A host project has no image, no container and no volume: its pipeline
runs directly in a directory on your machine. Every protection above
that comes from the container is therefore absent. Pipeline commands,
and any AI agent you run there, execute with your full user authority:
your files, your network, your stored credentials, and vaibify's own
state. The dashboard says so before you enter a host project.

What vaibify still does in host mode: every host subprocess is started
in its own process group and journaled, and Cancel signals only the
groups it recorded. What it cannot do: prove that a finished run left
nothing behind (a process can leave its group), reach PROOF Level 3,
provide Supervised attribution, or run the Agent Council. There is no
agent lane, because on the host the agent *is* the user, so no agent
token is minted. Use host mode on a machine dedicated to the work, or
to try vaibify before building an image; for contained, attestable work,
create a containerized project. See
[Environments and Projects](environmentsAndProjects.md).

## Settings that widen the container's reach

Four fields of `vaibify.yml` let the container reach something it
otherwise could not: `networkMode: open` (services on this computer and
your network), `x11Forwarding` (your display), `bindMounts` (a host
path) and `allowedHosts` (a network host). They are read when the
container is created, and that file can be changed by a hand that is
not vaibify's: a text editor, or a commit an agent made in its clone
that you then pulled. The [Declared bind mounts](#declared-bind-mounts)
rule names the class: a container that could edit the file declaring
its own confinement would choose that confinement at the next start.
It closed the bind-mount path; this closes the git path the same way
images vaibify did not build are handled.

A configuration that widens nothing needs no approval. One that widens
anything is refused by every launch path until the host registry holds
your approval of exactly its current values: a record keyed by the
project, carrying a SHA-256 fingerprint of the four fields, the values
in plain form and the time, compared at every creation. The approval
is recorded only through a route the in-container agent cannot reach,
and `vaibify start --approve-reach` records the same one; without a
terminal, an unapproved file stops the start naming that flag, and with
one, the question is asked with a default of no. The prompt names each
field that applies, what it exposes, and whether it is not yet
approved or changed since you approved it, so a change to one of them
is a new question and an unchanged one is not asked again.

Vaibify's own writes record the approval as they write, because each
of those routes already refuses the agent lane: the settings dialog,
the allow-host button on the Network row, project creation and
containerizing a host project. You therefore never meet the prompt for
a change you made in vaibify; a file edited any other way prompts once
per change, and that is the point. The record lives on this computer,
so the same project on a second computer asks once there. The
project's settings show the approval's date beside the network mode,
and `vaibify doctor` reports the approval's state as `reach-approval`.

## Images vaibify did not build

An image vaibify built (its build labels are present and the project
did not obtain it) never asks anything. An image the project obtained
(a published environment, a tarball, a registry reference), or one
whose provenance vaibify cannot establish, carries an entrypoint and a
`USER` its author chose, so a persistent container is not created from
it until you have chosen how it may run. The question is asked in the
dashboard before the start (the command line asks it too; see [CLI
Reference](cli.md)). Both read one text, in
`vaibify/config/imageTrust.py`. Nothing is preselected.

The answer is recorded in the host registry against the image's content
digest with the time it was given, never against a name or tag, so an
image that changes under the same tag asks again. The launch path
refuses an unanswered digest, so skipping the dashboard skips nothing.
The answer is set only through a route the in-container agent cannot
reach, and the project's settings show it, beside the button that
changes it. Changing it asks for confirmation because the container is
recreated.

| Choice | What runs |
|---|---|
| Run it restricted | The idle entrypoint and the unprivileged user described below. |
| Run it as its author built it | The image's own entrypoint, started the way vaibify starts its own images (as root, with the entrypoint capabilities, so an entrypoint that drops to its own `USER` can). |
| Inspect only | Nothing persistent. The image runs only in the disposable verification lane: restricted, no credentials, network off. |

Stored credentials are a separate choice, off by default and
unavailable under Inspect only. "Credentials" means the project's
configured secrets (mounted read-only under `/run/secrets`), an
existing credentials volume (the container keyring an older container
still holds a Zenodo token in), and the host bridge an in-container
agent uses to call back to vaibify. Unchecked, none of them is
attached.

### Restricted mode compatibility contract

A restricted launch differs from vaibify's own launch in exactly these
ways:

| | vaibify's own image | restricted |
|---|---|---|
| Entrypoint | the image's (vaibify's root phase, then `gosu`) | `/bin/sh`, the same keep-alive the disposable lane uses |
| Command | `sleep infinity` | `sh -c "sleep 2147483647"` |
| User | `--user 0`, dropped by the entrypoint | `--user 1000:1000` from the start, never root |
| Capabilities | all dropped, five entrypoint capabilities added | all dropped, none added |
| `no-new-privileges` | set | set |
| Credentials | per the project's configuration | only if you said so |

An image runs under it only if all of these hold:

- It contains an executable `/bin/sh` and a `sleep` that user 1000 can
  run. A distroless or scratch image, or one whose utilities only root
  can run, does not stay running, and vaibify says so.
- Whatever you need inside it works as an unprivileged user with no
  entrypoint having run. Services the entrypoint would have started are
  not running; anything the entrypoint would have created, changed
  ownership of, or configured is as the image left it.
- The workspace volume is owned by user 1000. The image cannot change
  that.
- Commands vaibify runs in the container run as the image's declared
  `USER`, or as `researcher` when it declares none. That user must
  exist in the image.

When a restricted container does not start, vaibify reports the failure
and offers the other options. It never retries silently, and never
shows a container that did not start as running. Outputs from a
restricted run can differ from the author's for reasons unrelated to
the science (file ownership, `HOME`, paths), so a Level 3 comparison of
a restricted run against the author's can diverge.

## The isolation audit

The isolation audit, run from the command line (see [CLI
Reference](cli.md)), runs `checkIsolation.sh` inside the container. It
performs exactly four checks:

- **Mounts.** Anything that is not a Docker named volume, an overlay or
  tmpfs, a secret, or a known system path fails as a possible host bind
  mount.
- **Docker socket.** Fails if a socket exists at `/var/run/docker.sock`;
  no other location is searched.
- **Privileged mode.** A heuristic: fails if `/dev` holds more entries
  than an unprivileged container normally exposes.
- **Listening ports.** Information only; from inside, the script cannot
  tell whether a port is published, so it prints the `docker port`
  command that can.

Read "All checks passed" as "no host bind mount, no socket at the
standard path, not obviously privileged", not as a general statement
about the container's security. The audit does **not** check for
privilege-escalation paths (`sudo`, setuid binaries), whether listening
ports are reachable from the host, or secrets in environment variables
or process listings.

## How security is enforced in CI

A decision that is not enforced is forgotten by the next agent that
edits the code, so these controls are pinned by tests that fail the
build (see [Testing Model](testing.md)):

- **The security lane** (`security.yml`) runs the security-boundary
  suite on every pull request, on Ubuntu and macOS with the oldest and
  newest supported Python: browser and agent authorization, per-container
  agent tokens, ownership and lease arbitration, WebSocket
  authorization, GitHub authentication, and the Content-Security-Policy.
  It is its own named check so a green architectural badge can never
  hide a red security one.
- **Architectural invariants** enforce, among others, that every
  state-changing route is registered with the agent-action catalog or
  explicitly excluded.
- **Image hardening tests** assert that the Dockerfile installs no
  `sudo`, writes no sudoers entry, and pins the default user to the
  container user. The weekly fresh image build confirms on a real image
  that the default user is neither root nor UID 0.
- **Falsification tests** prove that many of these guards are actually
  defended: each was shown to fail when its guard is deliberately
  broken (bind-mount denial, credential redaction, agent-lane refusal,
  path traversal and others).
- **The container-acceptance lane** checks the unprivileged
  container-user declaration against a real container every night.
