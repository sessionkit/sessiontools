# session

`session` is one command for the live coding-agent sessions on this
machine: it lists them, reads one seat's properties and how full its
context window is, launches a new one, and runs the per-host parts around
them (the busy sound, the status line, the pane signal, the account
switch, closing idle seats and saying a seat has settled).

- `session` alone, or `session --help`, lists the verbs.
- `session <verb> --help` has each verb's flags.
- sessiontools ships it; see [whose command this is][owner].

## The verbs

- `list`: the live sessions and their tmux panes
- `get`: one property of a live seat
- `context`: how full a seat's context window is, and what filled it
- `ledger`: every file a session read and every command it ran, with the
  tokens each put in the window
- `card`: one session's hard numbers as `session-card/1` JSON
- `commands`: the Bash commands a seat's sessions ran, cut down to the
  programs
- `start`: launch a session from an agent file; see [session start][start]
- `identity`: who a launched session is, as at launch; see
  [the identity block][identity]
- `agent`: the default seat's name, for scripts
- `settings`: a session's settings, each key with the file that set it
- `account`: which Claude account this Mac is on, and the switch; see
  [switching accounts][account]
- `sound`: the busy sound's signals, and the resident sound engine; see
  [the busy sound][busy] and [the sound engine][engine]
- `operator`: who seats ask and who is privileged, one line of JSON; see
  [operator and privileged seats][operator]
- `maintainer`: sessionkit's side of a store's maintainer seat: the verbs
  atom's hook files run (`changed STORE on|off` sets the seat up or takes
  it down), the install that links them and the agent file, and `wake`,
  the agent file's generator; see
  [the maintainer seat's hooks][maintainer]
- `statusline`: Claude Code's status line, from one source in
  sessiontools; see [the status line][status-line]
- `pane-state`: each seat's BUSY / FREE / UNKNOWN on its tmux pane; see
  [the pane signal][pane-state]
- `default-model`: pin the default every NEW claude starts on, opt-in by
  the `model.default` setting; unset, it does nothing; see
  [the default model][default-model]
- `reap`: every seat idle past a limit, CLOSE or KEEP and why; see
  [closing idle seats][reap]
- `park`: say this seat has settled, or read that back; see
  [saying a seat has settled][park]
- `respawn`: restart a seat in its own pane with the `session start` line
  it was launched with; a plan unless `--go`, which acts on your own pane
  only; see [restarting a seat][respawn]
- `path`: where tools keeps each leaf of its state, for scripts and
  peers; see [where tools keeps its state][state-paths]
- `completion`: a completion script for bash or zsh; see
  [shell completion][completion]
- `web`: the kit's web front door, its login for now (PROPOSED: the
  kit-web-shell spike)

## Each verb's form and one example

- `session list [--json] [--no-context] [--pane NAME] [--fresh]
  [--no-recap] [--past SEAT]`: the live sessions, one row each. `--past
  SEAT` lists instead every session recorded as SEAT on this host, oldest
  first: id, start, last write, turns.

  ```sh
  session list --no-context
  ```

- `session get [PROP [SEAT]] [--json]`: one property of a live seat;
  bare `session get` lists the properties.

  ```sh
  session get model
  ```

- `session context [SEAT] [--peak] [--max N]
  [--parts|--startup|--boot|--hooks] [--tools] [--json]`: the tokens in
  the window now; `--parts`, `--startup`, `--boot` and `--hooks` say what
  filled it, and `--tools` splits `--parts` by tool.

  ```sh
  session context --parts --tools
  ```

- `session ledger [SEAT] [--summary|--short|--long|--json] [--width N]`:
  `--summary` is the default; `--short` is one line per item, largest
  first.

  ```sh
  session ledger --short
  ```

- `session card [SEAT] [--since ISO] [--until ISO]`: one session's
  tokens, turns, times and context as JSON; every figure is exact except
  the price estimate. `--since` and `--until` are UTC, as the transcript
  writes them. Exit 1: no transcript, or no responses in the window.

  ```sh
  session card c3a7
  ```

- `session commands [TARGET] [--count|--raw|--json] [--since WHEN]
  [--until WHEN] [--grep RE] [--width N]`: TARGET is a seat (every
  session recorded as it) or a session id; the default view is one line
  per Bash call, its programs without their `VAR=value` settings.
  `--count` is how often each program ran; `--raw` is each command as it
  was written; `--json` is one record per program run. `--since` and
  `--until` take a WHEN (`7d`, `48h`, a date). `--grep RE` keeps the calls
  with a program that matches. `--width N` cuts the default line (110;
  `0` is whole).

  ```sh
  session commands doctor --since 7d --count
  ```

- `session start [AGENT] ...`: launch a session from an agent file. With
  no agent named, it takes [the default seat][seat] when no live session
  holds it, and starts plain when one does; `session start -` is always
  plain. `--list-agents` prints the
  agent names it can resolve, one per line. The default seat's built-in
  agent, named for the vendor, is always among them: its line reads
  `claude<TAB>built in` unless a file of that name in the agents folder
  shadows it.

  ```sh
  session start --list-agents
  ```

- `session identity [SID]`: the identity block `session start` wrote
  for SID (default `$CLAUDE_SESSION_ID`), byte for byte. Exit 3, with
  one line on stderr, when the session has none; any other non-zero
  exit is a fault.

  ```sh
  session identity
  ```

- `session agent default`: prints the default seat's name, the vendor's
  own word (`claude` today), and a newline, and nothing else: nothing on
  stderr, exit 0. It reads no host state, so it is safe in a shell
  substitution, for a tool that cannot import sessiontools.

  ```sh
  session agent default
  ```

- `session settings [SID] [TOOL] [--agent NAME] [--seat NAME] [--json]`:
  this session's settings by default.

  ```sh
  session settings --json
  ```

- `session account list | status | use NAME | new NAME | add NAME |
  remove NAME`: `use` moves every seat with no env token, and writes only
  with `--witness WHO` and `--yes`; `new` signs in through
  `claude setup-token` and saves the token to passage, never showing it.

  ```sh
  session account status
  ```

- `session sound landed|given --session SID`: the signals the pager sends
  for the busy sound. `session sound engine build|on|off|status` builds
  and switches the resident sound engine's launchd agent.

  ```sh
  session sound engine status
  ```

- `session operator`: prints `{"operator", "mailbox", "privileged"}`.

  ```sh
  session operator
  ```

- `session maintainer privileged|changed STORE on|off|seat-status
  STORE|install [--dry-run]|wake`: `privileged`, `changed` and
  `seat-status` are what atom's hook files run; `changed STORE on|off`
  sets a store's maintainer seat up or takes it down; `install` links
  those files into atom's hooks folder, and the maintainer's agent folder
  where `session start` finds it; `wake`, the agent file's generator,
  hands the seat's times to `atom store maintainer wake` and runs it.

  ```sh
  session maintainer install --dry-run
  ```

- `session statusline install|check|sample`: `check` reads only, and says
  what the kit layer holds and what overrides it.

  ```sh
  session statusline check
  ```

- `session pane-state show [--json]`: each seat's signal, read once,
  nothing written. `session pane-state watch [--interval S] [--once]
  [--dry-run] [--stats]` is the publisher, one per host, writing
  `@session_state` on each pane. `session pane-state agent on|off|status`
  is the launchd agent that runs the publisher; `on` is the deploy.

  ```sh
  session pane-state show
  ```

- `session default-model [show [--json] | list [--json] | enforce
  [--dry-run] | watch [--interval S] | unit launchd|systemd]`: `show` (the
  default) reads only, and says whether `enforce` would change
  settings.json's `"model"`. `list` names the models a pin may use; Fable
  is listed and never pinned. `watch` enforces in the foreground on every
  change; `unit` prints a launchd agent or systemd units that do it, and
  installs nothing ([the default model][default-model]).

  ```sh
  session default-model show
  ```

- `session reap [--idle DURATION] [--json] [--yes] [SHORT ...]`: the
  default limit is 1h. A dry run unless `--yes`; CLOSE only when the
  seat's task is done.
- `session reap --class idle [--yes] [--nudge] [--now SHORT]`: role seats
  only, those whose own settings carry `idle.close_min`, judged by their
  park and their idle time ([closing a role seat][reap-idle]).

  ```sh
  session reap --idle 2h
  ```

- `session park [--letter REF] [--no-promises | --promise TEXT ...
  [--handed-on REF] | --handed-on REF] [--keep-until T --why R] [--json]`:
  runs five checks, writes `park.json` and prints what they found; run it
  as a call of its own. `session park --check [SEAT] [--json]` reads it
  back for this seat or any live seat and writes nothing.

  ```sh
  session park --check
  ```

- `session respawn [SID] [--go]`: with no SID, the seat in this tmux
  pane; a SID is a session id or a prefix of at least 8 characters, never
  a name. It prints the plan and touches nothing unless `--go`, which acts
  on the pane you run it in and no other (a SID naming another seat's pane
  is refused). Only a seat started with `session start` has a line to
  replay; anything else is refused. It replays the recorded
  `launch_command`, never `pane_start_command`, and logs to `respawn.log`
  before the kill. A model that has drifted is shown, not refused.

  ```sh
  session respawn
  ```

- `session path [LEAF [NAME]] [--json] [--config]`: one absolute path,
  the folder tools uses for LEAF on this host (`state`, `sessions`,
  `seats`, `agent`, `backups`, `sound` or `log`); NAME joins a session id
  under `sessions`, a seat under `seats`, or an agent under `agent` (its
  home). `--json` gives every leaf's `path` and `source`; with `agent
  NAME`, the agent contract. `agent --config` prints the agents folder the
  launcher looks in (on a fresh host, the agent leaf's `config/`, before
  it exists), and `agent NAME --config` NAME's folder, or nothing for a
  flat agent ([an agent's home and folder][agent-paths]). It reads only,
  and makes nothing.

  ```sh
  session path sessions --json
  ```

- `session path migrate [--dry-run] [--json]`: moves the `state` and
  `sound` folders to `~/.sessionkit/tools/state/`, once, and leaves a link
  at each old path. It refuses, exit 3 with nothing moved, on a set
  variable, a name in both folders, a cross-device move, a relative link
  that would point elsewhere, or a loaded tools agent. A real run on a
  host needs that host's go ([moving tools' state][state-migrate]).

  ```sh
  session path migrate --dry-run
  ```

- `session completion bash|zsh`: the script on stdout, built from these
  verbs' own parsers. In `~/.zshrc`, after compinit:

  ```sh
  eval "$(session completion zsh)"
  ```

- `session web pair | logout [ID ... | --all] | rescan | serve [--host H]
  [--port N] [--name NAME]...`: PROPOSED, a spike. `serve` runs the front
  door (the login, the menu, [Settings][web-settings] read-only, and the
  rooms) on `127.0.0.1:8750` by default; it refuses `0.0.0.0`, `::` and
  host names as `--host` before any socket opens. A host name goes in
  `--name` (repeat it, or list more in `SESSION_WEB_NAMES`, comma- or
  space-separated): the front door is ALSO reached by that name, over
  https through a TLS proxy that forwards to
  `http://127.0.0.1:8750`. A name binds nothing. A request by a name must
  carry an `https` Origin and gets a `Secure` cookie; a request to the
  address stays plain http, so one front door answers the Mac's own
  browser and a phone at once. `localhost` and addresses are refused as
  names. `passkeys` lists the [passkeys][web-passkeys] kept for the front
  door, and `passkeys --remove ID` removes one.
  `pair` prints a one-time code for its `/login` (10 minutes, once, burned
  by 5 wrong tries); `logout` ends sessions by id or `--all`, and bare
  lists them and ends none; `rescan` finds the rooms again
  (`sessionkit.web` entry points, then each catalog room's command on
  `PATH`) and records them. Only hashes are kept, in
  `~/.sessionkit/tools/web/`. Each room listens on a unix socket in
  `~/.sessionkit/tools/web/run/` (0700; the socket 0600), or in
  `$SESSION_WEB_RUN_DIR` when it is set. A unix socket path holds at most
  103 bytes on macOS (107 on Linux): when a long `HOME` puts a room's
  socket past that, `serve` refuses in one line and exits 2, before any
  socket opens; set `SESSION_WEB_RUN_DIR` to a shorter directory of
  yours:

  ```sh
  session web serve
  ```

- `session web declare [--dry-run]`: writes the front door's service file,
  `~/.sessionkit/tools/services/web.json`, so `sessionkit service list`
  shows it. It installs nothing and starts nothing: it only declares
  ([the service file][web-declare]).

  ```sh
  session web declare
  ```

## Gone on purpose

- `session send`: disabled 2030-12-08 (it typed into an agent's pane by
  accident). It exits 2 and says to mail the agent instead
  (`message send`). The code stays in `send.py`, unwired.
- `session mail ...`: retired. It exits 2 and names where each verb
  went (`memory`, `message`, `pager`).

## Whose command this is

Since 2030-06-09 sessiontools owns `session`: it took the command over
when the session repo was retired. The verbs are ported onto the
library, not copied, and `tests/test_cli.py` pins it.

## The default seat

A bare `session start` takes this host's default seat: the one session
named for the vendor, `claude` today. That session hears Delta messages
and calls through box `claude`. Only one live session on a host holds
it.

- **Free:** the start takes it and says so on stderr:

  ```text
  session start: this session is claude, the default seat on this host (box claude)
  ```

- **Held:** a second bare start runs plain, as a bare start always did,
  and prints one line naming the holder. It will not hear Delta; the
  holder does.
- **Cannot hear:** the start runs plain and its one line says why. A
  bare start never takes the seat when it could not hear:
  - box `claude` is missing, and the line names the repair;
  - the box or the holder could not be checked.
- The repair for a missing box:

  ```sh
  message setup --box claude
  ```

- **The escape hatch:** `session start -` is always plain. It checks
  nothing, claims nothing and prints no line. Resuming a session that was
  born as the seat through `-` prints one line: it resumes plain and does
  not hear Delta.
- **Which session holds it:** `session list` prints `claude` in the
  SEAT column of the holder's row, beside the name Claude Code gave the
  session. A row that holds no seat prints `-`. See
  [`session list`](#session-list).
- **The seat's name** is the vendor's own word. Scripts and tools that
  cannot import sessiontools read it here:

  ```sh
  session agent default
  ```

- **Only the holder hears.** Claude Code names a session's agent in
  `CLAUDE_CODE_AGENT`, and sessionmail delivers box `claude` to every
  live session whose agent is `claude`. `session start` unsets that
  variable for every launch, and keeps it out of a tmux server it
  creates; a launch that names an agent gets it back from `--agent`. So
  a plain session started from the seat's own shell or tmux does not
  hear the seat's mail.
- **A tmux server born inside the seat before this fix** still holds
  `CLAUDE_CODE_AGENT=claude` in its global environment and hands it to
  every pane it makes. A `session start` in such a pane drops it, but a
  raw `claude` typed there still inherits it and hears box `claude`.
  Fixing it is an operator step on a live server, and an upgrade does
  not do it. Check the server, then either restart it or remove the
  variable:

  ```sh
  tmux show-environment -g CLAUDE_CODE_AGENT
  tmux set-environment -g -u CLAUDE_CODE_AGENT
  ```

- **If a `claude`-type subagent misbehaves** inside a default-seat
  session, start the session plain with `session start -`. What such a
  subagent receives in a seat session is not measured yet.

### Naming it: `session start claude`

A launch that names the seat word goes through the same check, fresh or
with `--resume ID` or `--continue`:

- **Free:** it takes the seat. It does so even when the box is missing
  or the host is not macOS, and then its line says it holds the seat but
  cannot hear yet, and why. So no second holder appears once the box
  exists.
- **Held:** it is refused, exit 3, naming the holder, even when the box
  is missing. This holds for a holder still starting up and for a start
  typed in the holder's own pane.
  - `--allow-second-holder` starts beside the holder, says so, and takes
    nothing.
  - A spawner that names the session with claude's `-n` starts plain
    with the held line, instead of the refusal.
- **Holder not checkable:** it launches as named, takes nothing, and says
  it may be a second holder.
- To take back a session born as the seat while the seat is free:

  ```sh
  session start claude --resume SESSION_ID
  ```

### Shadowing the built-in

The package ships the seat's agent file: one `description:` line and no
body, so the session is plain Claude Code under the seat's name. A file
of that name in your agents folder (`claude.md` or `claude/claude.md`)
shadows it. The smallest one:

```markdown
---
description: My default seat.
---
```

- **Its body** is appended to Claude Code's own system prompt, never
  put in place of it, and never on the command line.
- **`description:`** is accepted and not carried: the seat always shows
  the shipped description, which steers the model away from a `claude`
  subagent.
- **`name:`**, when present, must be `claude`.
- **`settings:`** applies, as for any agent. It is where the seat's model
  goes:

  ```yaml
  settings:
    claude-code:
      model: sonnet
  ```

- **`start:`, `environment:` and `claude:`** apply as for any agent.
  `start: keyed: true` makes the seat keyed.
- **Any other key** (`model:`, `tools:`, `skills:`, `voice:` and the
  like) is refused, naming it.
- **Claude Code's own `~/.claude/agents/claude.md` does not shadow the
  seat.** Only the sessions agents folder does.

More: the claim, every line word for word, tmux and the dry run are in
[starting a session][seat-launcher].

## `session list`

- The live sessions and their tmux panes, with the JSON keys and table
  columns its callers were written against, CONTEXT included
  (`sessiontools.window`).
- A SEAT column after NAME and a `seat` key: the seat the session holds,
  else `-` and null. That is `claude` for the
  [default seat](#the-default-seat), or an agent's own name (such as
  `scout`) for the session whose hand launch took that agent's claim at
  [the front door][front-door]. A seat a spawner started with `-n` takes
  no claim, so it shows `-`.
  NAME stays the session's own name (Claude Code derives one, such as
  `work-9d`), and `session send`, `get`, `reap` and `park` still match on
  it. `agent` is the agent type, the same for the holder and for any other
  `claude` session; only SEAT says which one holds the seat. The seat is
  read from the holder's claim each time the list prints, so the
  [list cache][cache] never serves a stale one.

  ```text
  SHORT      NAME                         SEAT       STATUS   STATE  ...
  c240ec8c   work-9d                      claude     busy     busy   ...
  5d1e0b77   work-3f                      -          busy     busy   ...
  7a1d3e90   scout-2b                     scout      idle     idle   ...
  ```

- A STATE column and a `state` key: `busy`, `idle with children` or
  `idle`. STATUS and `status` keep the harness's own word.
- `--no-context` skips CONTEXT (a transcript read per seat): `-` cells,
  null keys.
- The same transcript read gives two JSON keys, the cache clock, and no
  table column:
  - `last_request_at`: the `timestamp` of the seat's LAST usage row with a
    real model id, as ISO-8601 UTC ending `Z`, such as
    `2030-06-09T02:45:11.553Z`. A `<synthetic>` row is Claude Code's own
    message, not an API request, so it never moves this clock (it would
    make the cache look younger than it is).
  - `cache_age_s`: the whole seconds from `last_request_at` to now,
    never negative.

  Both are null with `--no-context`, or when the last real-model usage row
  has no readable timestamp (or there is none). `cache_age_s` is measured
  when the list prints, so a row served from [the list cache][cache] never
  carries a stale age.
- **Keep a margin.** That timestamp is the response's END, but the prompt
  cache's TTL runs from the REQUEST, so the cache is older than
  `cache_age_s` says. The prompt cache measured on ms2 is 1 h. This is
  the clock the cache keeps; `idle_s` (the sidecar's) is not. Both keys
  are readings only: nothing in sessiontools acts on them (not `reap`),
  and [pane-state][pane-state]'s BUSY says nothing about cache warmth.
- `--pane NAME` prints the pane id of the session matching NAME, or
  exits 1 when none does.
- `--fresh` computes now instead of reading the shared snapshot.
- `--no-recap` is accepted. The /recap sub-line is not ported yet, and
  its key is null.
- It computes once for every caller: see [the list cache][cache].

## `session get`

- Bare `session get` lists the properties: `id`, `short`, `pid`,
  `name`, `agent`, `cwd`, `status`, `state`, `idle`, `version`, `pane`,
  `model`, `launch_command`, `launch_dir`, `last_request_at` and
  `cache_age_s`.
- `last_request_at` and `cache_age_s` read the transcript, only when asked
  for, like `model`: the [cache clock](#session-list), with the same
  margin. No real-model usage row with a readable timestamp is exit 2.
- `model` reads the transcript (the last real model id). `launch_command`
  and `launch_dir` read the seat's launch record
  (`<session dir>/launch/command`): the `session start` line as it was
  ENTERED, and the directory it was entered from. `cwd` stays where the
  agent is now. A seat launched before they were recorded, or with no
  `launch/` dir, has no value: exit 2, and it never falls back to the
  evaluated `start:` or `vendor:` line. A RESUMED seat reports its
  ORIGINAL `launch_command`, or none; the resume line is never recorded,
  so respawning one starts a fresh seat of the same agent. The rest come
  from the live listing, read fresh each call, never from the cache.
- No SEAT means this session, from the environment.
- Exit 0 found; 1 unknown PROP; 2 no such seat, or no value for PROP.

## `session context`

- The tokens in the window now, of the model's window. `--peak` gives
  the session's high-water mark instead.
- `--max N` asserts the window size. `$CONTEXT_MAX` still tightens a
  known window.
- An unknown or exceeded window prints `?`, and the JSON carries `max`,
  `pct` and `free` as null.
- A transcript with no usage rows is exit 1.
- SEAT is a live seat's id prefix, then the `session get` name rule,
  then any session id prefix among the transcripts. With no SEAT and no
  session in the environment, it reads the newest transcript of the
  current directory's project.
- The views say what filled the window. Each reads the transcript a
  second time; the one-line default never does. At most one per run:
  - `--parts`: by category. AT BOOT (the first call's window, exact),
    then SINCE BOOT (every call's growth, exact), split into own output
    (exact), tool results, hook context and the rest (fitted per
    session), and Unattributed, what the fit misses. `--tools` adds
    Tool results by tool, with the 5 largest results.
  - `--startup`: only the boot, before the first reply.
  - `--boot`: the boot plus the reads up to SETTLED: for an agent, the
    last call before its first act on work; for a human session, the
    last call before the first typed input. It prints which signal
    fired.
  - `--hooks`: hook context by hook command, in chars, with how much
    of it repeats.
- Every figure names its unit (`tok`, `chars`). `~` marks a fitted
  figure; `?` is unknown, never a guess.
- `--json` with a view prints that view as one JSON document, each row
  with `exact` and `fitted`; `--parts --json` carries `band` (`ok`,
  `near`, `over`, or null with no settle threshold: no layer sets
  `settle.soft.at`).
- The bare `--json` carries `band` too, without the `--parts` fold.
- `--peak` belongs to the one-liner and `--max` to the one-liner and
  `--parts`; with another view either is refused (exit 2).

## `session settings`

- The settings of session SID (default: this session), merged down the
  cascade (template, host, agent, seat, session), each key with the
  file that set it.
- TOOL picks one tool (`mail`, `session`, `ears`, `mouth`, `sounds`,
  `claude-code`, `view`, `phone`); with none, every tool found.
- `--agent NAME` and `--seat NAME` read another layer than the
  session's own record.
- A tool whose files have not moved to the new paths reads "not moved".

## `session web`: the Settings page

- `/settings/` behind the login is READ-ONLY. It answers GET and HEAD,
  and anything else gets 405; nothing on the page writes a file.
- To change a setting, edit its file by hand. The page names the file
  that set each value.
- **Which tools:** every tool `session settings` knows, then every other
  tool with an installed schema, by name.
  - "Installed" means a `<tool>.schema.json` or `.<tool>.schema.json` in
    any package's folder, `~/.sessionkit/<package>/settings/`.
  - Under such a tool's heading, a line says it is not one sessiontools
    reads, and names its folder. Its values are read from that folder
    only.
- **Which layers:** each tool's template and host layers (`<tool>.json`,
  then `<tool>.d/*.json`). The page has no session, so no agent, seat or
  session layer is shown; `session settings` shows those.
- **A tool with a schema is laid out by it:**
  - each key's title and hint, with its path;
  - a switch reads On or Off, and a choice reads its option's title
    when the option has one;
  - an object is a group with its own heading;
  - a key that is not set reads "unset", and shows the schema's default
    when the schema has one.
- **Beside every value:** the file that set it, and "locked by" the file
  whose `_locked` covers it.
- A set key the schema does not name is listed under "Other keys".
- **A tool with no schema** is a plain table of its keys. A schema that
  cannot be read falls back to that table, with a line saying why. A tool
  whose own files cannot be read gets that line alone.
- **"Not shown"** lists what the page found and left out:
  - one name with a schema in two folders;
  - a known tool's schema in a folder its own lookup never reads;
  - a second schema name for one tool;
  - a folder that cannot be listed.
- To open it, start the front door. It prints its address:

  ```sh
  session web serve
  ```

- In a second terminal, print a one-time pairing code:

  ```sh
  session web pair
  ```

- Open the address, log in with the code, then choose Settings.
- More on how settings stack: [docs/settings.md][settings].

## `session web`: a passkey on the front door

PROPOSED. A phone that reaches the front door by its name can sign in
with a passkey (Touch ID, Face ID or a PIN) instead of a new pairing code
each time. Every room behind the door gets the same login.

- **What it needs:** the `passkey` extra (`uv tool install
  'sessiontools[passkey]'`; the kit has it already) and a `--name` the
  door is reached by over https, such as its host name behind
  a TLS proxy. WebAuthn refuses an IP address, so the door at
  `127.0.0.1` has no passkey: there it is the pairing code, as before.
- **Adding one:** log in by the name with a pairing code. For the next 10
  minutes the menu offers "Add a passkey for this device". The pairing
  code is the only way to add a passkey: a session a passkey opened, or
  one older than 10 minutes, cannot add one. The key must be P-256 or RSA
  of at least 2048 bits, which is what phones and Macs make.
- **Signing in:** the login page shows "Sign in with a passkey" beside the
  code form once the name has a passkey. It opens the same 30-day session
  a code does.
- **Lost a phone:** `session web passkeys` lists them, each with an id, its
  label, the name it is for, and when it was added and last used;
  `session web passkeys --remove ID` removes one. Removing a passkey ends
  no session: `session web logout` does. A new pairing code always works.
- **Where they are kept:** `~/.sessionkit/tools/web/passkeys.json` (0600):
  each passkey's public key, never a secret.

## `session web declare`: the front door's service file

PROPOSED. `sessionkit service list` finds each tools service by its file
in `~/.sessionkit/tools/services/`. The front door has no launchd job, so
nothing would write its file; `declare` does.

- **What it writes:** `~/.sessionkit/tools/services/web.json`, and nothing
  else. It never creates or touches `~/.sessionkit/tools/web/`.

  ```sh
  session web declare
  ```

- **What the file says:** `run: ["session", "web", "serve"]` (a program you
  run in the foreground, so no `label`), `enabled: false` always, `install:
  "session web declare"`, the port `serve` listens on (8750) and its bind
  address (`127.0.0.1`). There is no `uninstall`: there is nothing to
  remove.
- **Why `install` is not `serve`:** the kit's `install` runs the owner's
  command. `serve` would start the front door in the foreground and block,
  and the kit never starts a `run` service. `declare` returns at once, and
  running it is all that installing a `run` service means.
- **Run it again** and it writes the same bytes. A hand-edited file is
  replaced whole.
- **To see the file first,** without writing anything:

  ```sh
  session web declare --dry-run
  ```

- **If the write fails,** it prints this line and exits 1:

  ```text
  service could not write PATH: REASON; the previous file is unchanged
  ```

- **To run the front door,** `serve` (above). `declare` starts nothing.

[owner]: #whose-command-this-is
[web-declare]: #session-web-declare-the-front-doors-service-file
[settings]: settings.md
[web-settings]: #session-web-the-settings-page
[web-passkeys]: #session-web-a-passkey-on-the-front-door
[start]: session-start-launcher.md
[identity]: identity-block.md
[account]: account.md
[busy]: busy-sound-hook.md
[engine]: sound-engine-agent.md
[operator]: operator-privileged-seats.md
[maintainer]: session-maintainer.md
[status-line]: status-line-script.md
[pane-state]: pane-state-signal.md
[default-model]: default-model.md
[cache]: list-snapshot-cache.md
[park]: session-park.md
[reap]: session-reap.md
[reap-idle]: session-reap-idle.md
[respawn]: session-respawn.md
[completion]: shell-completion.md
[state-paths]: tools-state-paths.md
[state-migrate]: tools-state-migrate.md
[agent-paths]: tools-state-paths.md#an-agents-home-and-folder-session-path-agent
[seat]: #the-default-seat
[seat-launcher]: session-start-launcher.md#the-default-seat-one-per-host
[front-door]: session-start-launcher.md#the-front-door-one-holder
