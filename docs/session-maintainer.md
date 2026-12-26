# The maintainer seat's hooks and starter

A store's maintainer seat is `STORE+maintainer`. atom asks three
questions about it through hook files: may this caller turn a store's
maintainer on, is the store's maintainer seat live, and does Claude Code
trust the seat's folder. A fourth hook file tells sessionkit that atom
turned a maintainer on or off, so the seat is set up or taken down.
`session maintainer` answers all four, and links the
hook files into the folder where atom looks for them. Its starter,
`session maintainer start`, runs after each mail arrival and starts a
store's seat when an ask waits and no seat holds it.

atom runs a hook file as `HOOK ARGV...`, with stdin from `/dev/null` and
`ATOM_HOOK`, `ATOM_STORE` and `ATOM_SEAT` in its environment. Exit 0 is
yes, exit 1 is no, and any other exit is broken: atom refuses.

## The hook files

Each file is two lines of `sh` that run the sub-verb:

```sh
#!/bin/sh
# atom's privileged hook: exit 0 when $ATOM_SEAT may turn a maintainer on.
exec session maintainer privileged "$@"
```

They ship inside the package (`sessiontools/maintainer/files/hooks/`),
so a host that installed a wheel has them. `session` is found on PATH on
purpose: where it is not, the file exits 127, which atom reads as broken.

## `session maintainer privileged`

atom asks it before `atom store maintainer on`, and before it sets a
privileged field of a store. It reads `ATOM_SEAT`, the caller's seat. The
seat is privileged when `session operator` lists it. `SEAT` and
`SEAT@HOST` are one seat when HOST names this host (its short name, or a
name under it), in the list and in `ATOM_SEAT` alike: the list may hold
`you@host.example` and atom give `you`. See
[operator and privileged seats][operator].

- Exit 0, `privileged: SEAT`: the seat is privileged.
- Exit 0, `privileged: no seat`: `ATOM_SEAT` is empty or unset, so the
  shell is the operator's own.
- Exit 1, `not privileged: SEAT`: the seat is not privileged.
- Exit 2: a usage error.

## `session maintainer changed STORE on|off`

atom runs the `maintainer-changed` hook file after its own write, on
every `atom store maintainer on STORE` and `atom store maintainer off STORE`, a rerun
included. What followed `--` on atom's line comes after STORE and the
action, untouched. This line makes atom run
`session maintainer changed foobar on --repo ~/git/scratch/foobar`:

```sh
atom store maintainer on foobar -- --repo ~/git/scratch/foobar
```

- `--repo PATH`: the store's repository. The seat works in a clone of
  it, `STORE` under the maintainer agent's home, as with no `--repo`.
- `--agent NAME`: the seat's agent. Not given, it is the record's, else
  `maintainer`.

Each part skips what is done already and prints one line on stdout:
`DONE PART` when it was done, `did PART` when this run did it. A part
that fails stops the run. Every line of the failure goes to stderr, the
last one saying what to mend, and a rerun finishes the work. Where that
line says to run it again, it gives atom's whole line, the words after
`--` too, so a paste of it is right:
`then run atom store maintainer on foobar -- --repo PATH again`.

### The record is the memory

atom hands on only what followed `--`, so a plain `atom store maintainer on
foobar` reaches the hook with no `--repo`. A store that has a record
(part 5 of `on`) keeps its record's folder, repository and agent on
every later `on`, with the words after `--` or without them.

A `--repo` or `--agent` that differs from the record is exit 1, and
nothing is changed. The line says how to move the seat, which is off and
then on:

```sh
atom store maintainer off foobar
atom store maintainer on foobar -- --repo ~/git/elsewhere/foobar
```

Only a store with no record takes what it is given: a folder under the
agent's home, a clone of `--repo` when one is given. A record with no
repository takes a `--repo` it is given, and keeps its folder, agent and
`at`. A record that is there
and cannot be read is exit 1 too: it is never read as none. So is one
whose folder, repo or agent is neither text nor null.

### What `on` does

1. **times**: the agent file's `settings:` block must set
   `session.maintainer.start_min`, `session.maintainer.answer_min`,
   `session.idle.nudge_min` and `session.idle.close_min`. A missing file
   or key fails here, and nothing else is done.
2. **rules**: six pager rules for `STORE+maintainer`, added with
   `pager rule add RULE --seat --for STORE+maintainer`, in this order
   (the first match wins):

   ```text
   ride atom-type:ask from:STORE+maintainer@*
   wake atom-type:ask askee:STORE
   wake atom-type:ask askee:STORE+maintainer
   ride atom-type:ask askee:*
   wake atom-type:ask to:STORE@*
   wake atom-type:ask to:STORE+ask@*
   ```

   The sixth is there because atom sends an ask with no askee To
   `STORE+ask`, which the fifth does not match.

   A rule that is there already is fine. Any other refusal from pager
   fails here, with pager's text.
3. **folder**: `STORE` under the maintainer agent's home. With
   `--repo`: no folder, or an empty one, is a `git clone
   --no-recurse-submodules` of REPO, with `.scratch/` in its
   `.git/info/exclude`, and `uv sync` when it has a `uv.lock` (a failed
   sync is said, and is no failure). A folder whose `.git` is a
   directory, and clean, is kept with its branches: its origin is pointed
   at REPO. Clean means only the config keys a plain clone writes (no
   `core.fsmonitor`, no `core.hooksPath`), no hook but the `.sample`
   ones, no `commondir` and no `config.worktree`; git never runs with
   the folder as its repository to find out. Anything else fails here,
   each reason named: move it away. With no `--repo` the folder is made
   when it is not there.
4. **fence**: `maintainer-fence/STORE.json` in the state directory, the
   Claude Code settings file the seat runs inside
   ([the fence](#the-fence)). It is rendered from a template: the
   store's agent's own `fence.json` when the agent's folder holds one,
   else the maintainer's. Each `{folder}` in it becomes the seat's
   folder. A template that is not a fence (the sandbox off, a way out of
   it, or a mode other than dontAsk) fails here, and no record is
   written. A rerun that changes nothing leaves the file as it is.
   Nothing is written inside the folder, nor in a repository's exclude
   file.
5. **record**: `maintainer/STORE.json` in the state directory holds the
   store, the folder, the repository (or null), the agent and the time.
   A rerun that changes nothing leaves the file as it is. It comes after
   the fence: a store with no fence has no record, so the starter never
   sees it.
6. **start file**: a start file the starter left is removed
   ([the start file](#the-start-file)), and the window it names is
   closed when every pane of it is dead. So `on` is what lets the
   starter try again after two starts failed. A file that cannot be
   read is removed too. This part never fails.
7. **trust**: whether Claude Code trusts the folder: its global config
   holds a yes for the folder, or for the main repository of a worktree.
   It is read, never written, and it never fails: `DONE trust`, or
   `LATER trust: Claude Code trusts FOLDER at its seat's first start`.
   The starter's first start answers Claude's trust dialog there (the
   judge's [step 9](#the-judge)). Not measured: a worktree of a bare
   repository. For one, `on` reads the worktree's own entry and the
   entry of the folder that holds the bare repository; what Claude Code
   itself asks there is not known.

### What `off` does

1. **rules**: the six rules are removed. A rule that was not there is
   fine.
2. **seat**: a live `STORE+maintainer` seat is closed now, through the
   idle close (`session reap --class idle --now`). A seat the close keeps
   (unsaved work or a running job) fails here, with what reap printed,
   and the record stays. The idle close takes it later, or mend it and
   run `atom store maintainer off STORE` again.
3. **record**: the record is removed. The folder, a clone or not, stays.
   The memory goes with the record: the next `on` is a new set-up, and
   takes the `--repo` it is given, or none.
4. **fence**: the store's fence file is removed.
5. **start file**: the store's start file is removed. No window is
   closed.

A rerun of `off` with nothing left exits 0.

### Exits

- Exit 0: every part is done.
- Exit 1: a part failed; stderr says what to mend, and a rerun
  finishes. Or `--repo` or `--agent` differs from the record: nothing is
  changed, a rerun does not finish, and stderr says how to move the seat
  (off, then on). atom then prints that stderr and exits 3.
- Exit 2: a usage error.

## `session maintainer seat-status STORE`

Asks the live listing, fresh, whether a session holds `STORE+maintainer`.

```console
$ session maintainer seat-status atomkit
3f2a9c1b atomkit+maintainer idle pane %12
```

- Exit 0, `SHORT NAME STATE pane PANE`: the seat is live (`-` for no
  pane).
- Exit 1, `no live seat STORE+maintainer`: no session holds the seat.
- Exit 2: a usage error.
- While the host's starter is off, either line ends `; starter is off`
  (`no live seat atomkit+maintainer; starter is off`). The exits stand.

## `session maintainer folder-trust STORE`

atom's `folder-trust` hook: whether Claude Code trusts the folder of
STORE's maintainer seat. `atom store maintainer status` asks it, and its first
line is that status's `trust` line.

```console
$ session maintainer folder-trust atomkit
not yet: the next start answers the dialog
```

- Exit 0, `yes`: Claude Code trusts the folder.
- Exit 1: it does not. `not yet: the next start answers the dialog` when
  the folder is the one the record should name, so the starter's next
  START answers it. Else `no: FOLDER is not EXPECTED, so no start
  answers its dialog`.
- Exit 2: no record (`STORE: no record here: its maintainer is not on`),
  a record that cannot be read, or a folder that is not there.

## `session maintainer install [--dry-run]`

Links each hook file into atom's hooks folder, which is the first of:

1. `$ATOMNOTE_HOOKS`, read as atom reads it: stripped, and not empty
   after that; a leading `~` is the home
2. `$XDG_CONFIG_HOME/atomnote/hooks`
3. `$HOME/.config/atomnote/hooks`

Then it links the maintainer's agent folder (see
[The agent file](#the-agent-file)) as `maintainer` in the agent leaf's
`config/`. When the launcher's agents folder is another folder
(`$AGENTS_DIR`, or an old flat folder), it links `maintainer` there too:
to the first link, by a relative path such as
`../agent/config/maintainer`. So one link names the package, and one
link moves when the package does.

Last, it links the starter's job (see [The job](#the-job)) as
`60-maintainer-start` in the mail post-new folder,
`~/.sessionkit/mail/post-new.d/`.

A symlink that already points at its target is kept, and an empty place
is linked. Anything else at that path is in the way: install replaces
nothing. A link that an older install left pointing somewhere else is
refused like any other. Move that one link away by hand, to a place
outside the agent folders, and run install again.

```console
$ session maintainer install --dry-run
TODO link /Users/you/.config/atomnote/hooks/privileged -> .../hooks/privileged
TODO link /Users/you/.config/atomnote/hooks/maintainer-changed -> .../hooks/maintainer-changed
TODO link /Users/you/.config/atomnote/hooks/seat-status -> .../hooks/seat-status
TODO link /Users/you/.config/atomnote/hooks/folder-trust -> .../hooks/folder-trust
TODO link /Users/you/.sessionkit/tools/state/agent/config/maintainer -> .../agent
TODO link /Users/you/.sessionkit/mail/post-new.d/60-maintainer-start -> .../post-new/maintainer-start
```

- `--dry-run` prints `DONE link ...` or `TODO link ...` for each link and
  writes nothing.
- Exit 0: each link is made (`linked: LINK -> TARGET`) or kept
  (`kept: LINK -> TARGET`).
- Exit 2: something is in the way
  (`refused: LINK is there and is not a link to TARGET`), a hook file
  or the job is missing or not executable, or the agent file is missing
  (`refused: .../agent/maintainer.md is missing`). One line is printed
  for each, and nothing is written, not even the links that were free.

## The agent file

The maintainer's agent file ships inside the package, as
`sessiontools/maintainer/files/agent/maintainer.md`. One file serves
every store: the store is the seat, `SESSION_SEAT=STORE+maintainer`.

`session maintainer install` links its folder, as an agent with a folder
of its own is kept, in two places:

1. `maintainer` in the agent leaf's `config/`. The settings reader reads
   an agent's `settings:` block from there and nowhere else, so the
   seat's times and model are found.
2. `maintainer` in the launcher's agents folder, when that is another
   folder: `$AGENTS_DIR` when it is set, or an old flat agents folder a
   host still has. `session start` looks for an agent there.

On a host with neither, the two are one folder, and there is one link.

The file reads no setting sources, so no user-scope plugin or hook
reaches an unattended seat. It names no plugin either, since a plugin's
folder is a host's own path. A launch by hand types one
`--plugin-dir DIR` for each plugin, the pager's and atom's, after the
agent's name, and the store's fence as `--settings`. The starter passes
the host's `maintainer.plugin_dirs` the same way
([its settings](#its-settings)).

```sh
session start --seat STORE+maintainer --subscribe STORE --subscribe STORE+maintainer --directory FOLDER maintainer --model sonnet --plugin-dir PAGER-PLUGIN --plugin-dir ATOM-PLUGIN --settings STATE/maintainer-fence/STORE.json 'Wake read: run atom store maintainer asks.'
```

Its `start:` block runs two generators into the system prompt:
`launch-info` and `session maintainer wake`.

## The fence

The seat runs in dontAsk mode inside Claude Code's sandbox. It reads and
writes its own folder alone, and has no network. Four commands run
outside the sandbox: `atom`, `message list`, `message mark` and
`session park`. No setting sources are read: the fence is the seat's
only settings file.

A store's fence is `maintainer-fence/STORE.json` in the state directory.
`on` writes it from the agent's template, with the seat's folder in it
([what `on` does](#what-on-does), part 4), and `off` removes it. To
change a store's fence, change the template and run
`atom store maintainer on STORE` again.

A template holds only what the check knows. Each of `sandbox`,
`sandbox.filesystem`, `sandbox.network` and `permissions` holds only
its listed keys. `env` holds only `UV_OFFLINE` and `GIT_CONFIG_GLOBAL`,
each at its shipped value. A write is `~/.cache/uv`, `{folder}` or a
path under it. Every shipped deny is kept: each of the shipped
`permissions.deny` rules, and `~/` in `sandbox.filesystem.denyRead`; more
may be added. An `allowRead` never reaches the home folder or above it,
nor a folder the deny list keeps (`~/.ssh`, `~/.config`, `~/.local/state`
and the rest), under one or above one: an `allowRead` outranks
`denyRead`, and the deny rules bind the Read tool, not the shell.
`permissions.allow` holds only `Bash(...)`, `Read(...)` and write tools
(Edit, Write) rooted at `./`: no bare `Bash`, no web or MCP tool. A key
not listed is refused, and so is the template and the store's fence;
adding one is a change to the code, not to the template. The fence `on`
renders is judged again against the seat's folder before it is written.

The starter passes the fence on its line as `--settings`. A launch by
hand passes the same `--settings`: without it the seat can run no
command.

A seat that needs what its fence refuses sends an ask whose askee is
`STORE+powers`, titled "Power wanted: THING". The ask goes To the store's
`+powers` tag, so it stays in the store, open. A seat that looks after
the store hears it with `message subscription add STORE+powers`. A power
is a line added to the template by a seat outside the fence; the seat's
next life runs inside the new fence, after `atom store maintainer on STORE`.

## `session maintainer wake`

The agent file's generator. `session start` runs it before Claude Code
starts, and its output rides the seat's system prompt.

It reads the seat's four times down the settings cascade, as
`session settings` does: the session from `CLAUDE_SESSION_ID`, the agent
from `CLAUDE_CODE_AGENT` and the seat from `SESSION_SEAT`, the three
that `session start` gives a generator. The four are
`maintainer.answer_min`, `maintainer.start_min`, `idle.nudge_min` and
`idle.close_min`. A time that is not set, or is not a whole number above
zero, is left out.

It exports them in `ATOMNOTE_MAINTAINER_TIMES`, `key=value` pairs split
by single spaces:

```text
maintainer.answer_min=10 maintainer.start_min=3 idle.nudge_min=40 idle.close_min=50
```

and runs `atom store maintainer wake`, with stdin from `/dev/null`. The pane
does not take the caller's environment, so this is how the times reach
atom. With no times, a value the caller set already stands. Settings it
cannot read print one line on stderr
(`session maintainer wake: the seat's times could not be read: WHY`),
and atom is run all the same: a seat with no times still needs its
letter and its asks.

- Exit: `atom store maintainer wake`'s own.
- Exit 127, `session maintainer wake: no atom on PATH`: there is no
  `atom` to run.
- Exit 2: a usage error (it takes no arguments).

## `session maintainer starter on|off|status`

A host's starter starts no seat until the host is turned on. The switch is
one file, `maintainer-switch.json`, in the state folder:
`{"on": true, "by": SEAT, "at": TIME}`. No file, or a file that is not
that, reads as off, and an old job link does not turn it on. `start` obeys
it, a start typed by hand too.

```console
$ session maintainer starter on
starter on  by a caller with no seat at 2026-12-07T00:10:28+11:00
$ session maintainer starter status
starter on  by a caller with no seat at 2026-12-07T00:10:28+11:00
store  atomkit
pane PATH  /opt/homebrew/bin:/usr/bin:/bin
ok    tmux  /opt/homebrew/bin/tmux
ok    session  /Users/you/.local/bin/session
ok    claude  /Users/you/.local/bin/claude
ok    session-key-init  /Users/you/.claude/agents/lib/session-keys/session-key-init
ok    lamp-check  /Users/you/.claude/agents/lib/session-keys/lamp-check
ok    ssh-agent  /usr/bin/ssh-agent
ok    ssh-add  /usr/bin/ssh-add
ok    python3  /opt/homebrew/bin/python3 (imports cryptography)
```

- `on` and `off` are gated as `atom store maintainer on` is: the caller's seat
  (`ATOM_SEAT`, else `CLAUDE_CODE_AGENT`) must be privileged
  (`session operator`). No seat is the operator's own shell, written as
  `a caller with no seat`. A refusal is `refused: SEAT is not privileged
  here (session operator)`, and nothing is written.
- `on` then checks the parts (below). Any part that FAILs: its line on
  stderr, exit 2, and the switch is left as it was (an `on` stays on).
  `off` checks nothing.
- Already in that state: `starter on (already)  by ...`, the file
  untouched.
- `status`: the first line is the switch (`starter off  never turned on
  here`, or `starter off  its file PATH cannot be read (WHY); ...`), then
  `store  NAME` for each store set up here, or `store  none set up here`,
  then `pane PATH  VALUE` (`-` when tmux cannot be read), then a line for
  each part.
- Exit 0: done, already so, or status. Exit 1: the file cannot be written,
  or `status` while the switch is on and a part FAILs. Exit 2: refused, a
  part that FAILs at `on`, or a usage error.

Run `session maintainer starter status` after a reboot: tmux's global
PATH is whoever started the server.

### The PATH a seat gets

A pane that `new-window` or `new-session` makes takes the PATH of the
CALLER, and every other variable from tmux's global environment
(measured, tmux 3.8). Run by the mail job, the starter's PATH is the
job's; typed, it is the typer's. So the starter does not hand on its own:
it runs `session start` with tmux's global PATH (`tmux show-environment
-g`), the PATH a pane on that server would get from a shell. When that
cannot be read, nothing is launched; the line is `tmux's global PATH
cannot be read; it counts as start N`, and the start file counts it as a
failed start.

### The parts

`on` and `status` check what a keyed start runs, in the environment a
new pane gets: tmux's global environment, removed names dropped, then
without the caller's session identity and venv (`VIRTUAL_ENV` and its
`bin` on PATH go), as the key tool's own birth runs. Each name is looked
up on that PATH, in this order:

1. `tmux`: a server answers. None: `FAIL  tmux  -: no tmux server answers
   here; the starter never starts one`, and nothing else is checked.
2. `session`, which the pane re-runs.
3. `claude`.
4. The key parts, when no store is set up or any store's agent is keyed:
   - `session-key-init`: `SESSION_KEY_INIT`, else
     `~/.claude/agents/lib/session-keys/session-key-init`, executable.
   - `lamp-check`, executable, in the key tool's folder.
   - `ssh-agent` and `ssh-add`.
   - `python3`, the first on the PATH, and it must `import cryptography`
     (the key tool's `keybirth.py` does), in 10 s at most.

A store whose agent is not keyed (its agent file's `start: keyed:`) is a
line of its own, `skip  keys: STORE's agent AGENT is not keyed`. An agent
that cannot be read counts as keyed. With no keyed store, the key parts
are not run.

Each line is `ok    NAME  PATH`, `FAIL  NAME  PATH: WHY` (`-` when nothing
was found), or `skip  NAME: WHY`.

## `session maintainer start [--dry-run]`

The starter. After each mail arrival it starts a store's maintainer seat
when an ask waits and no seat holds it. It launches the seat into tmux
and returns. The seat outlives it. While the host's starter is off (see
`starter on|off|status` above), it starts nothing: it prints the off line
and returns 0 before it reads atom, settings or tmux. A dry run prints the
off line, then goes on.

Run a dry run by hand first. It prints what a real run would do, and
launches, writes and mails nothing:

```sh
session maintainer start --dry-run
```

### No store set up here

A store is set up here when it has a record: `changed STORE on` writes
one. With none, the starter reads nothing else: no atom, no tmux, no
settings. A dry run prints `no store is set up here`. A real run prints
nothing. Both exit 0. This is the common case, and it stays cheap: the
job runs it on every arrival.

### The judge

Else it asks atom once, `atom store maintainer waiting --format json`, for each
store's asks and its moves (a row with no `moves` has none), and judges
each store in name order. The verdict is START, NOTHING or SKIP. The
steps run in this order. The first step that holds decides, and nothing
after it is read.

1. **The record.** It cannot be read: SKIP, `its record PATH cannot be
   read (WHY); mend it or move it away`.
2. **What waits.** atom could not read the store: SKIP,
   `atom could not read its asks (WHY)`. No ask and no move waits:
   NOTHING, `nothing waits`.
3. **The holder.** The seat is live: NOTHING,
   `its seat is live (SHORT)`. While its park sleeps its hearing
   ([the `park_close` key][park-close]), `its seat parked at T, asleep
   until T; the tick closes it`, the last clause only when that park is
   clean. Its claim cannot be read: SKIP, with the claim's own error.
   A launch that holds the claim is noted here, and step 5 decides
   for it.
4. **The agent and its settings.** The agent file lacks the seat's
   times: SKIP, with the line `changed STORE on` would print. The
   settings cannot be read: SKIP, with their first error line.
   `maintainer.start_min` is not whole minutes: SKIP,
   `maintainer.start_min is VALUE: not whole minutes above 0`.
5. **The start file.** It cannot be read: SKIP,
   `its start file PATH cannot be read (WHY); move it away`. A launch
   holds the claim: NOTHING, `a launch holds its claim (pid PID)`; once
   it has held it `maintainer.start_min` minutes,
   `a launch has held its claim N s and no seat is live (pid PID);
   start_min M`. Then the last seat's park, before the file's age: the
   claim's session parked clean (`tree` and `work` PASS) after the
   file's `at`, by a claim taken since, or with no file at all. Such a
   park spends the start, `spent (parked HH:MM)`, whatever its age; when
   every ask and move waiting was in that park's `shown`: NOTHING,
   `its last seat parked on these at HH:MM`. With no such park, a start
   is young: NOTHING, `a start is under way: N s old, start_min M`. Two
   starts failed: NOTHING,
   `two starts failed; atom store maintainer on STORE clears it`.
6. **The model.** A model with `fable` in its name: SKIP,
   `maintainer.model is MODEL: no seat is launched on Fable`.
7. **The folder.** It is not there: SKIP,
   `its folder FOLDER is not there; run atom store maintainer on STORE again`.
8. **The fence.** The store's fence file is missing, cannot be read, or
   is not a fence: SKIP, its first error line, then
   `; run atom store maintainer on STORE again`. For a missing one:
   `STATE/maintainer-fence/STORE.json is not there; run atom store maintainer on STORE again`.
   The file is read on every run, and never written here.
9. **Trust.** Claude Code trusts the folder, or the main repository of
   a worktree: the dry run says `trust yes`. It does not, and the folder
   is the one the store's record should name: `trust not yet: this start
   answers Claude's dialog`, and the START's line gains `--trust`, so
   `session start` answers the dialog. Any other folder: SKIP,
   `FOLDER is not EXPECTED, the folder its record should name; the
   starter answers Claude's dialog only there`.
10. **tmux.** No server answers: SKIP,
    `no tmux server; none is born from here`.
11. **Start.** The host's settings cannot be read: SKIP, with their first
    error line. Else START, `N asks wait and no seat holds
    STORE+maintainer` (`1 ask waits` for one). Moves are counted beside
    them: `1 move waits`, `N moves wait`, `1 ask and 2 moves wait`. A
    second start adds `; start 2, the first failed`.

Where a line names `atom store maintainer on STORE`, it is atom's whole line,
with the record's `--repo` and `--agent` after `--` when it has them.

A store atom could not read is SKIP, and the others still run. atom's
own line on stderr is passed on.

### The dry run

A dry run prints a block for each store. For a START:

```text
foobar
  waiting     2  <ask-1> <ask-2>
  moves       1  <move-1>
  holder      none
  start file  spent (parked 01:09)
  trust       yes
  verdict     START: 2 asks and 1 move wait and no seat holds foobar+maintainer
  window      foobar:maintainer, on the default tmux server
  line        session start --in-tmux --tmux-target foobar:maintainer --no-switch --seat foobar+maintainer --subscribe foobar --subscribe foobar+maintainer --directory /Users/you/.sessionkit/tools/state/agent/home/maintainer/foobar maintainer --model opus --settings /Users/you/.sessionkit/tools/state/maintainer-fence/foobar.json 'Wake read: run atom store maintainer asks.'
  pane PATH   /opt/homebrew/bin:/usr/bin:/bin
  fetch       /Users/you/git/foobar main at abc1234; the clone's origin/main at def5678
  session start --dry-run prints:
    session start: DRY RUN -- nothing is launched, no secret is resolved
    agent:    maintainer  (/Users/you/.sessionkit/tools/state/agent/config/maintainer/maintainer.md)
    ...
```

`pane PATH` is tmux's global PATH, the one the launch hands `session
start` ([the PATH a seat gets](#the-path-a-seat-gets)). The last part is
what `session start --dry-run` prints for that line, run with that PATH.
When tmux's PATH cannot be read, the block ends `pane PATH   -` and a line
saying so. Any other verdict stops after its `verdict` line. The `moves`
line is there only when moves wait. The `trust` line is there when the
judge reached step 9, so every START has one: `yes`, or
`not yet: this start answers Claude's dialog`.

### The start file

Each start writes `maintainer-start/STORE.json` in the state directory,
before the launch. It holds:

- `at`: when, in whole seconds
- `attempt`: 1 or 2
- `window`: tmux's id for the window, from `session start`'s receipt;
  null until the launch answers, or when it gave none
- `mailed`: whether the failure mail went
- `gone`: the second of the claim whose holder was seen gone inside
  `maintainer.start_min`; null when none was

A start has `maintainer.start_min` minutes to bring up a seat that
stays. While the seat is live, or a launch holds its claim, the file is
left as it is. With no holder, the file is one of three:

- **Spent.** The seat's claim is dated at or after `at`, and the file is
  `start_min` minutes old or more. A spent file is removed, and the next
  start is start 1.
- **A start under way.** No claim is dated at or after `at`, and the
  file is younger than that. Nothing starts.
- **A start that failed.** No claim is dated at or after `at` and the
  file is that old. Or one is, and its holder is gone while the file is
  still younger: it took its claim and did not last.

A clean park spends the file first, at any age: the claim is dated at or
after `at`, and its session parked clean after `at`. That file is not
removed. The next START writes over it, as start 1.

A holder gone that soon is written to the file as `gone`, when no new
start replaces the file. So the start is still failed once the file is
`start_min` old, and that claim does not spend it. A newer claim does: a
seat started by hand since.

A start that took its claim and died is counted only when an arrival
comes inside `start_min`. Seen later, its file reads spent.

A launch that holds its claim, with no live seat, is still coming up,
or it waits at a prompt. Once it has held the claim `start_min` minutes
it is mailed, once, to the seat that turned the store on. Its window is
left as it is, and nothing more starts while it holds the claim. Only a
launch the starter made is mailed: one with a start file. In a dry run
the start file's line gives the file's age, `N s old`.

After a start that failed:

1. After the first failure, it starts once more. It closes the first
   start's window if that window is dead.
2. After the second, it mails the seat that turned the store on, once.
   With nobody named, it mails the store's own box. The mail names the
   window and the asks. Nothing more starts until
   `atom store maintainer on STORE` runs again.

Each mail is From `STORE+maintainer`, and is not signed, when the
starter's environment names no seat: the job's does not. Run by a seat,
the starter sends as that seat. A mail that could not be sent is tried
again at the next arrival.

`on` removes the file and closes its dead window. `off` removes the file.

### The line it runs

```sh
session start --in-tmux --tmux-target STORE:maintainer --no-switch --seat STORE+maintainer --subscribe STORE --subscribe STORE+maintainer --directory FOLDER AGENT [--model MODEL] [--plugin-dir DIR]... --settings FENCE 'Wake read: run atom store maintainer asks.'
```

- FOLDER and AGENT are the record's.
- FENCE is the store's fence file, `maintainer-fence/STORE.json` in the
  state directory ([the fence](#the-fence)).
- MODEL is the setting `maintainer.model`. A model with `fable` in its
  name is never launched.
- Each DIR is one of the host setting `maintainer.plugin_dirs`.
- A `.` or `:` in a store's name is `_` in the tmux session's name.

### The fetch before the start

A START for a store with a repository fetches REPO's branch into the
clone first, so the seat starts on what REPO has: `git -C FOLDER fetch
--no-recurse-submodules --no-auto-maintenance -q REPO
+refs/heads/B:refs/remotes/origin/B`, B the branch REPO's `origin/HEAD`
names, else REPO's own. REPO is the record's path, never `origin`. Its
one line is in what the run prints, and the seat starts whatever it
says: `fetched origin/B: OLD to NEW`, `origin/B at NEW, nothing new`,
`no fetch: FOLDER is not clean (...)`, or `fetch failed (exit N)`. A
fetch has 60 s. The dry run fetches nothing; its `fetch` line says both
shas.

### On the default tmux server

The tmux session is named for the store, and made if it is missing. The
window is `maintainer`. The starter never starts a tmux server. A
project whose tmux session sits on a server of its own does not get its
maintainer as a window there.

The seat's environment is that server's, not the job's: its global
environment, its `USER`, and none of the job's own variables. Its PATH is
the server's global PATH too, because the starter hands it to `session
start` ([the PATH a seat gets](#the-path-a-seat-gets)). A server born with
no `USER` starts a seat that is not logged in.

### Its settings

Two settings are read from the host's layer only:

- `maintainer.atom`: the atom command, a name on PATH or a path. A
  leading `~` is the home. Not set, it is `atom` on PATH.
- `maintainer.plugin_dirs`: a list of plugin folders, each passed as
  `--plugin-dir`.

In `~/.sessionkit/tools/settings/session.json` (see [settings]):

```json
{
  "maintainer": {
    "atom": "~/.local/bin/atom",
    "plugin_dirs": ["/Users/you/plugins/pager", "/Users/you/plugins/atom"]
  }
}
```

### Inside an atom hook

It refuses to run from inside an atom hook (`ATOM_HOOK` set), exit 2.
What it starts would outlive the hook.

### What a run prints

A run that is not a dry run prints only what it did, a line each, led by
the store's name. A store with nothing to do prints nothing. On stdout:

```text
STORE: started STORE+maintainer in SESSION:maintainer (WINDOW), start N
STORE: started STORE+maintainer in SESSION:maintainer (WINDOW), start N; Claude trusts FOLDER now
STORE: session start left a dialog standing (exit 4): WHY
STORE: mailed TO: a dialog stands
STORE: Claude trusts FOLDER now: the dialog was answered by another hand; no mail
STORE: session start is slow (exit 5): WHY; its window SESSION:maintainer (WINDOW) is kept, start N
STORE: session start failed (exit CODE): WHY; it counts as start N
STORE: closed the first start's dead window (WINDOW)
STORE: removed its start file: spent
STORE: mailed TO: two starts failed
STORE: mailed TO: a launch holds its claim and no seat is live
STORE: could not mail TO (WHY)
```

On stderr:

```text
STORE: SKIP: WHY
STORE: failed: ERROR
```

A SKIP is said on every run until it is mended. `failed` is a step of
the run itself that broke, such as a start file that could not be
written. The exit is then 1.

Run by the job, both go to the log of the mail post-new runner.

### A dialog left standing

`session start` exits 4 when a dialog it could not answer still stands
in the new window, such as an MCP server's approval. The window is left
up, and the start file keeps its window. One mail goes to the seat that
turned the store on (else the store's own box), subject `STORE's
maintainer waits at a dialog`, with the dialog's line, the window and
the asks waiting. The start file records it as `mailed`, so it goes
once. Nothing more starts while the launch holds the claim. When Claude
trusts the folder by then, and the dialog was not an MCP approval,
another hand answered it: no mail.

Exit 5 is a start that is slow to come up: its window is kept, and the
start counts.

### Exits

- Exit 0: done. A SKIP is said on stderr, and is still 0. So is a
  `session start` that failed: the start file counts it.
- Exit 1: `atom store maintainer waiting` failed. Or a store's own step
  failed: its line goes on stderr, and the other stores still run.
- Exit 2: a usage error, or run inside an atom hook.

### The job

`session maintainer install` links the job as
`~/.sessionkit/mail/post-new.d/60-maintainer-start`. The mail dispatcher
runs each job in that folder after every mail arrival, in name order.
`60` sorts after `50-atom-state`, so an arrival's state tags move before
the starter reads what waits.

The dispatcher gives a bare environment: `HOME`, a PATH of
`/usr/bin:/bin:/usr/sbin:/sbin`, and cwd `/`. So the job puts three
folders first on PATH, where `session`, `message`, `atom` and `tmux` are
installed: `~/.local/bin`, `/opt/homebrew/bin` and `/usr/local/bin`.
Then it runs `session maintainer start`.

A host with no mail post-new runner never runs the job. The link is
harmless there.

[operator]: operator-privileged-seats.md
[settings]: settings.md
[park-close]: session-park.md#the-park_close-key
