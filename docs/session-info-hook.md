# The session-info hooks (plugin hooks)

Four SessionStart hooks and one SessionEnd verb, `clear`, share one shim:
`hooks/session-info` (`hooks/hooks.json`, one entry per verb). **The title
and context hooks are off by default; the identity hook is on, and its
switch is the file; the up hook is on, and its switch is a variable
`session start` sets.** Each of these four has its own switch, and the shim
checks it before python starts. [The clear hook](#the-clear-hook) has none.

| variable | what it does |
| --- | --- |
| `SESSIONTOOLS_HOOK_TITLE=on` | the title hook runs (also `1`, `true`, `yes`) |
| `SESSIONTOOLS_HOOK_SESSION_INFO=on` | the context hook runs (also `1`, `true`, `yes`) |
| `SESSIONTOOLS_HOOK_IDENTITY=off` | the identity hook does not run (also `0`, `false`, `no`) |

For title and context, anything else, or unset, leaves the hook off. For
identity, anything else leaves it on. Set them in the session's
environment, or in a settings file's `env` block.

## The title hook

It sets the session title (the name `/rename` sets, shown in the resume
picker) to the local part of the pane's `@address` (what comes before the
`@`), a space, and the first 8 characters of the session id, for example
`pip 0f0e0d0c`.

- **The 8 characters stand alone** when the pane has no `@address`, or
  when its local part is the session id or begins with those 8
  characters (a launch with no claim).
- It reads `@address` from its own pane (`TMUX` and `TMUX_PANE`). The
  tmux read stops at 2 s, and a read that fails counts as no address.

- It runs on `startup`, `resume` and `fork`, and when the payload names
  no source. Claude Code does not apply a hook's title on `clear` or
  `compact`, so the hook says nothing there.
- **It never overwrites a title the session already has.** A name from
  `--name`, `/rename` or another hook arrives in the payload as
  `session_title`, and the hook stays silent. So a session that a
  launcher starts with a name keeps that name.

## The context hook

It adds a short block to the session's context before the first prompt:

```text
# Session Info

- **Session ID**: 0f0e0d0c-0b0a-4908-8706-050403020100
- **Working directory**: /path/to/project
- **Source**: startup
- **Transcript**: /path/to/transcript.jsonl
```

- It runs on every source: `startup`, `resume`, `clear`, `compact` and
  `fork`. After a clear, a resume or a fork the id or the transcript may
  have changed, and after a compact the session may need them restated.
- A line whose value is absent or empty is left out, never printed as
  empty. With no source in the payload, there is no Source line. A
  block left with no line at all is not emitted: the hook prints
  nothing rather than a bare heading.
- **On startup it does not repeat the session id that `session start`
  already injected.** The Session ID line is left out on `startup`, or
  when the payload names no source, if `SESSIONTOOLS_LAUNCH_INFO` equals
  the payload's session id. `session start` exports that variable when
  the launch-info it injected carries the session id, and unsets an
  inherited one otherwise: with no `launch-info` in the agent's context,
  on `--idle`, on a resume, when the id is minted in a tmux pane, and
  when `launch-info` failed. On every other source the line is printed,
  even when the values are equal: after a compact, launch-info may have
  been summarised away while the id stayed the same.
- The values are compared, not the presence of the variable. After
  `/clear` the session has a new id, and a `claude` started from the
  session's shell inherits the variable but has its own id. In both
  cases the values differ and the line is printed.
- launch-info and this block are complementary. launch-info carries the
  launcher's facts (date, machine, agent, voice); this block carries the
  harness's (working directory, source, transcript path), for any
  session, whoever launched it.

## The identity hook

It adds the identity block that `session start` wrote for this session
to the context, with the same bytes `session identity` prints: the
session id, seat, nickname, pane, call holder, seat-mates and key. See
[the identity block][identity].

- **Its switch is the file.** A session that `session start` did not
  launch has no block, and the hook says nothing. It costs such a
  session one python start and one failed open.
- It runs on every source. It reads the block of the payload's session
  id, so after `/clear`, which has a new id and no block, it says
  nothing.
- A block it cannot use (unreadable, not UTF-8, empty, over 16 KiB) is
  silence, never a partial block.

## The up hook

It tells the launcher that placed this pane that the session started.
A `session start --wait` with `--in-tmux` or `--tmux-target` hands the
new pane `SESSIONTOOLS_UP=up-TOKEN`, the launch's own token, and the hook
runs `tmux wait-for -S` on that channel, on the pane's own server.

- **Shell only.** No python starts. With the variable unset, as in any
  session not placed by a `session start --wait`, it exits at once.
- **On startup and resume only** (matcher `startup|resume`). The pane
  keeps the variable, so a `/clear` or a compaction would signal again,
  with nobody waiting, and leave the channel woken on the server.
- **The wait.** The launcher waits on the channel itself
  (`sessiontools.start.upwatch`), 5 s a round, and ends at the first
  thing its caller must know, on one line:
  - the signal: up, exit 0;
  - the trust dialog ("Yes, I trust this folder") or the MCP approval
    ("New MCP server found") on screen: exit 4, the line naming the keys
    that answer it, none of them sent;
  - none of these after 60 s: a slow start, exit 5;
  - the pane closed, or dead (a launch refused in the window): exit 6.
  A program state that says it runs (tmux 3.9: idle, working, done) is a
  start too, for a seat whose plugin has no `up` verb yet.
- **Why:** Claude Code fires no hook before its session starts, so the
  prompts that come first tell nobody. A worker sat 7 minutes on them,
  and a seat 7 hours.
- **Why the caller waits:** a detached watcher cannot mail as the seat
  that started it (sessionmail's inherited-identity guard drops its seat
  words). An agent runs `session start --wait` as a background task, and
  its exit wakes it.
- A signal sent before the launcher waits is kept by tmux, so a fast
  start is never missed.

## The clear hook

At SessionEnd, the verb `clear` unsets the pane's `@address`, `@parent`,
`@ask` and `@ask_title`, so a pane whose session has ended no longer names
it. The two ask keys are set by `hooks/atomnote-worktag`, atomnote's
`worktag` hook; its header says how a host installs it.

- **Shell only.** No python starts. It acts only with `TMUX` and
  `TMUX_PANE` set, and unsets all four options in one tmux call.
- **A `/clear` changes nothing** (reason `clear`): the pane keeps its
  agent.
- **Only its own pane.** It clears only while the pane's process
  (`#{pane_pid}`) is the hook's own ancestor. Claude Code runs SessionEnd
  after `respawn-pane -k` has already given the pane to the heir, and the
  old session's hook must not clear the heir's options.
- **Best effort.** A `kill -9` skips the hook, so a reader that needs the
  truth joins the pane to a live session.

## All four SessionStart hooks

- A subagent's payload (`agent_id`) is silent. A `claude --agent`
  session carries `agent_type` without `agent_id`, and the hooks run
  there.
- **They never break a session.** No python3, python older than 3.11,
  bad JSON on stdin or a crash all end with no output and exit 0.
- **The hooks' python** is the other hooks' (`hooks/pick-python.sh`):
  `$SESSIONTOOLS_PYTHON` when set, else the python in the shebang of
  `command -v session` (a bare path only), else `python3`.

## Known limitations

- **After a bare `/clear`, the title shows the previous title,** with
  the previous short id. A
  hook's title counts as a custom title, and a bare `/clear` starts a new
  session that keeps a custom title. Claude Code does not apply a hook's
  title on `clear`, so the hook cannot correct it there. The context
  block carries the new id. A later resume of that session keeps the old
  title too, because a title is never overwritten.
- **A fork may show its parent's short id.** Whether a fork inherits its
  parent's title is Claude Code's behaviour, and it is not measured here.
  If a fork inherits it, the title hook stays silent, by the same rule,
  and the fork shows its parent's short id, as after a `/clear`. If it
  does not, the fork gets its own short id.
- Claude Code ignores a plugin's title if the plugin finished installing
  after SessionStart ran. The next session gets it.

## Details

- The module is `sessiontools.session_info`, standard library only. Its
  pure functions, `title_output(payload, env)` and
  `context_output(payload, env)`, check the switches again, so they are
  safe to call directly. `identity_output(payload, env)` reads the block
  through `sessiontools.identity_block`, the reader `session identity`
  uses.
- It ships unreleased: see [the plugin][plugin].

[plugin]: claude-code-plugin.md
[identity]: identity-block.md
