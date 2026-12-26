# Closing a role seat: `session reap --class idle`

A role seat, such as a store's maintainer, has no task. It answers asks,
parks and waits. `session reap --class idle` closes it when it is done
waiting, and nudges it once to settle if it never parked. Without
`--class`, `session reap` is the task class, unchanged
([closing idle seats][reap]).

- **Who is in the class:** a seat whose own settings carry
  `idle.close_min`: its agent file, its seat layer or its session layer.
  The host and template layers do not count, so no host default can put
  every seat in it. Every other seat is not listed.
- **A dry run by default.** `--yes` closes the CLOSE rows. `--nudge` sends
  the mails. Without `--nudge` nothing is mailed and nothing is written,
  so `--yes` alone never mails.
- **The close is the task class's:** the same gates at the act (the pane
  signal, the pane's holder, its line, its terminal, not the server's last
  pane), the same `kill-pane` by id, the same verify. Only the task gates
  are swapped for the rule below.
- **Every unknown is KEEP:** settings that cannot be read, a park that
  cannot be read, a check that is not PASS.

The forms:

- `session reap --class idle`: a dry run. Each idle seat in the class,
  CLOSE, NUDGE or KEEP, and why.
- `session reap --class idle --yes --nudge`: the tick. It closes, nudges
  and tells.
- `session reap --class idle --now --yes SHORT`: close that one seat now.

## The settings

All are keys of the `session` tool, with no default; the minutes are
whole minutes:

| key | what it sets |
|---|---|
| `idle.close_min` | minutes before the close; setting it puts the seat in the class |
| `idle.nudge_min` | minutes idle, not parked, before the one nudge; unset: no nudge |
| `idle.unparked` | `close` or `keep`, for a seat that never parked; unset: `keep` |
| `idle.keep_mail_to` | who a KEEP is mailed to; unset: the store's own box |
| `idle.park_close` | `true`: close at a clean park ([below](#closed-at-its-park)) |

`idle.keep_mail_to` is written by whoever turns the seat on, beside
`idle.close_min`. The store's box is the seat name's part before `+`:
`foobar` for `foobar+maintainer`.

## Parked, for this class

A seat is parked when `session park --check`, read from another seat
([saying a seat has settled][park]), exits 0. It is also parked when that
exits 1 and both of these hold:

- `mail` is the only check not at PASS;
- no unread mail in its session box is mail the pager woke it for.

The pager records what it did with each mail in `<session dir>/mail/verdicts`.
Unread mail whose action is `ride` rode in: an ask for another seat, a
finding heard on the project's box. It does not undo a park. Unread mail
with any other action does: `wake`, `start`, or a word this tool does not
know. So does unread mail with no verdict line, and a file with no
Message-ID: nothing says any of them rode.

Why mail alone does not undo a park: a maintainer hears its project's
box, so its own park reads `mail` as UNKNOWN, and mail keeps riding in
after it parks.

## The rule

A seat is judged only when it has a pane of its own and its
[pane signal][pane-state] reads FREE. Then:

- **Parked:** CLOSE when `work_ended_at` is `idle.close_min` old. The time
  counts from the work, not from the park, so parking buys no time. A
  park's `--keep-until` does not hold off this close: a parked seat is
  closed inside its limit, whatever it asked.
- **Not parked, at `idle.nudge_min` idle:** NUDGE, once. It is one mail to
  the seat's session box, "Settle now: write your letter and park". The
  nudge and the idle start it saw are recorded in `<session dir>/idle.json`.
  A seat is never closed before it has been nudged.
- **Not parked, at `idle.close_min` from that idle start:** the nudge's own
  turn does not count. With `idle.unparked: close`, CLOSE when park's
  `tree` and `work` checks both PASS; otherwise KEEP. With `keep`, KEEP.
- **A KEEP of a seat that never parked is mailed once**, with the checks'
  own lines, to `idle.keep_mail_to`, else the store's box. With neither,
  the row is `failed` and the run exits 1: a kept seat is never silent.

A new spell starts fresh: a seat that takes a turn of its own after the
nudge's has its record dropped, and a park drops it too.

## Closed at its park

A seat whose own layers hold `idle.park_close` as the boolean `true`
(settings that cannot be read count as off) is judged by this rule
instead, while its park stands: `session park --check` exits 0 or 1, and
no turn of its own has started since. Clean is `tree` and `work` both
PASS, read by `park.parked_clean`, as the park and the maintainer starter
read it ([the `park_close` key][park-close]).

- **Clean at the park, and now:** CLOSE at once, `parked T; tree and
  work clean; park_close`. `idle.close_min` is not waited for, and
  `claim`, `mail` and `promises` do not hold it.
- **Unclean at the park:** KEEP, whatever it reads now, `parked T
  unclean, its store told; LINE` (or `its store not told`, when the park
  sent no note). The seat still hears, and its next park, clean, is the
  one closed. The tick mails nothing: the park told the store.
- **Clean at the park, unclean since:** KEEP while its hearing sleeps,
  `unclean since, asleep until T`. Then NUDGE, one mail to its session
  box, "Not clean since your park: park again, change nothing", with
  the failing line. The mail asks for a park and for no change to any
  file: that park, unclean, is the one that tells the store, signed by
  the seat. The same line again is KEEP, `nudged HH:MM`; a different
  line nudges again.

A park with a turn since, or one that does not stand, goes by the rule
above.

**After the close of a `STORE+maintainer` seat,** any close of this
class, `--now` too, the tick runs `session maintainer start` once. The
close's row says the starter's last line, `starter ran: LINE`
(`starter ran: nothing started` when it printed none), or `starter
failed (exit N): LINE`, and `reap.log` keeps it with the close. The
starter judges every store in name order, so its last line may be
another store's; each line names its store.

## `--now SHORT`

`session reap --class idle --now --yes SHORT` closes one seat of the class
now, whatever its idle time, when park's `tree` and `work` checks pass.
Otherwise the seat is KEEP, the row names the check's own line, and the
exit is 1. It takes exactly one SHORT. A busy seat is KEEP. A seat outside
the class is not listed, so naming it is a usage error, exit 2.

## The tick

The idle close is meant to run once a minute:

```console
session reap --class idle --yes --nudge
```

`docs/examples/dev.sessionkit.tools.reap-idle.plist` is a launchd job
that does so. Nothing installs or loads it: copy it, put your home in its
three paths, and load it with `launchctl bootstrap`. A close lands up to
60 s after it is due.

Its PATH ends `/usr/sbin:/sbin`. After the close of a maintainer's seat
reap runs the starter, and the starter finds a store that sits in a realm
folder through postfix's `postconf` and `postmap`, which live there.
Without them it skips that store, and what came while its seat slept
waits for the next mail to arrive. reap's line names each skip: `starter
ran: nothing started; foobar: SKIP: atom could not read its asks (...)`.

`message send` takes a mail's sender from the environment, and a launchd
job's names no seat. The tick's mails are then From the session they are
about, by its name (`foobar-a9`, not its seat `foobar+maintainer`), and
are not signed. Run by a seat, the tick sends as that seat.

## Output and exit codes

The table is the task class's, with one more verdict, NUDGE. Every row
here is invented:

```text
SHORT     NAME               IDLE  VERDICT  WHY
8d71f3b6  foobar+maintainer   51m  CLOSE    parked; 2 unread rode in; work ended 01:09, close_min 50 reached
c2e8a540  web+maintainer      41m  NUDGE    not parked (never parked); idle 41 min, nudge_min 40
dry run: 1 would close, 1 to nudge, 0 kept. Nothing was done.
```

Each close, nudge and told KEEP is one line in `reap.log`, its task field
`class:idle`, its outcome `closed`, `nudged`, `told`, `kept` or `failed`.
`--json` prints the task class's keys.

- **0:** a clean read; every close verified and every mail sent.
- **1:** a close was refused at a gate or did not verify, a named seat was
  KEEP, or a mail could not be sent.
- **2:** a usage error: `--nudge` or `--now` without `--class idle`,
  `--idle` with it, `--now` without exactly one SHORT, or a SHORT that
  names no listed seat.

## Limits

- **`tree` reads the seat's cwd.** Unsaved work in a second worktree is
  not seen, and a folder that its repo ignores passes whatever it holds.
- **The nudge wakes the seat.** That is its purpose, and it is why there
  is one.
- **A seat that cannot opt out.** A seat cannot take itself out of the
  class its agent file puts it in.
- **A misspelt key passes the schema.** A seat whose file says
  `idle.close_mins` is not in the class and is never closed.
- **No `--yes` here runs against a real seat in the tests.** They use
  fake seats, as the task class's do.

[reap]: session-reap.md
[park]: session-park.md
[pane-state]: pane-state-signal.md
[park-close]: session-park.md#the-park_close-key
