"""One Claude Code session's hard numbers as a `session-card/1` document.

Every number is exact, read from the transcript's own lines and usage
blocks, except the fields under `price_usd_est`: tokens times `PRICE`.
The schema is `session-card.schema.json`, beside this file. Stdlib only.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

CARD = "session-card/1"

#: Per million tokens: input, 5m cache write, 1h cache write, cache read,
#: output.
PRICE = {"opus": (4, 5, 8, 0.20, 20), "sonnet": (2, 2.5, 4, 0.10, 10),
         "fable": (8, 10, 16, 0.20, 40), "haiku": (0.10, 0.125, 0.20, 0.01, 0.50)}

#: The model name Claude Code gives a response it wrote itself, not the API.
SYNTHETIC = "<synthetic>"

#: A tool result that holds one of these (any case) was a refusal.
FENCE = ("Operation not permitted", "Permission to use", "permission denied")


class CardError(Exception):
    """The card cannot be made; the message is the reason."""


def price_row(model: str) -> tuple[float, float, float, float, float]:
    """The first PRICE key found in MODEL, else opus's row."""
    return PRICE[next((k for k in PRICE if k in model), "opus")]


def _usd(u: dict, p: tuple) -> dict[str, float]:
    """One usage block U priced at row P, unrounded."""
    w = u.get("cache_creation_input_tokens", 0)
    w1 = (u.get("cache_creation") or {}).get("ephemeral_1h_input_tokens", 0)
    return {"input": u.get("input_tokens", 0) * p[0] / 1e6,
            "cache_write": ((w - w1) * p[1] + w1 * p[2]) / 1e6,
            "cache_read": u.get("cache_read_input_tokens", 0) * p[3] / 1e6,
            "output": u.get("output_tokens", 0) * p[4] / 1e6}


def _when(s: str) -> datetime:
    return datetime.fromisoformat(s)


def _stamp(s: str) -> datetime | None:
    """S parsed by `_when`, no tzinfo taken as UTC; None if it does not parse."""
    try:
        t = _when(s)
    except (ValueError, TypeError, AttributeError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def card(path: Path, since: str = "", until: str = "", home: str | None = None) -> dict:
    """The card of the transcript at PATH, over lines stamped from SINCE to
    UNTIL (ISO UTC as the transcript writes it; empty is open)."""
    lo = hi = None
    if since and (lo := _stamp(since)) is None:
        raise CardError(f"--since {since!r} is not an ISO time")
    if until and (hi := _stamp(until)) is None:
        raise CardError(f"--until {until!r} is not an ISO time")
    pending = None
    idle = 0.0
    seen: set = set()
    models: dict[str, int] = {}
    ctx: list[int] = []
    tok = {"input": 0, "cache_write_5m": 0, "cache_write_1h": 0, "cache_read": 0, "output": 0}
    turns = {"prompts": 0, "responses": 0, "tool_calls": 0, "tool_errors": 0, "refusals": 0}
    first_line = first_prompt = last = None
    model = ""
    run = {"input": 0.0, "cache_write": 0.0, "cache_read": 0.0, "output": 0.0}
    per: dict[str, float] = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            ts = d.get("timestamp", "")
            if not ts:
                continue
            if lo or hi:
                t = _stamp(ts) if isinstance(ts, str) else None
                if t is None or (lo and t < lo) or (hi and t > hi):
                    continue
            first_line = first_line or ts
            m = d.get("message") or {}
            c = m.get("content")
            if d.get("type") == "user" and not d.get("isMeta"):
                if isinstance(c, list) and any(x.get("type") == "tool_result" for x in c):
                    pending = None
                elif isinstance(c, str) or (isinstance(c, list)
                                            and any(x.get("type") == "text" for x in c)):
                    if pending is not None and (t := _stamp(ts)) is not None:
                        idle += max(0.0, (t - pending).total_seconds())
                    pending = None
                if isinstance(c, str) or (isinstance(c, list)
                                          and any(x.get("type") == "text" for x in c)):
                    turns["prompts"] += 1
                    first_prompt = first_prompt or ts
                for x in c if isinstance(c, list) else []:
                    if x.get("type") != "tool_result":
                        continue
                    body = json.dumps(x.get("content"))
                    turns["tool_errors"] += bool(x.get("is_error"))
                    turns["refusals"] += any(s.lower() in body.lower() for s in FENCE)
            u = m.get("usage")
            if d.get("type") != "assistant" or not u:
                continue
            if isinstance(c, list):
                turns["tool_calls"] += sum(1 for x in c if x.get("type") == "tool_use")
            if m.get("model") != SYNTHETIC:
                pending = _stamp(ts)
            if m.get("id") in seen:     # one response, written once per content block
                continue
            if m.get("model") == SYNTHETIC:
                continue
            seen.add(m.get("id"))
            model = m.get("model", model)
            models[model] = models.get(model, 0) + 1
            last = ts
            r = _usd(u, price_row(model))
            for k in run:
                run[k] += r[k]
            per[model] = per.get(model, 0.0) + sum(r.values())
            w = u.get("cache_creation_input_tokens", 0)
            w1 = (u.get("cache_creation") or {}).get("ephemeral_1h_input_tokens", 0)
            tok["input"] += u.get("input_tokens", 0)
            tok["cache_write_1h"] += w1
            tok["cache_write_5m"] += w - w1
            tok["cache_read"] += u.get("cache_read_input_tokens", 0)
            tok["output"] += u.get("output_tokens", 0)
            ctx.append(u.get("input_tokens", 0) + w + u.get("cache_read_input_tokens", 0))
    if not ctx:
        raise CardError("no responses in that window")
    turns["responses"] = len(seen)
    tok["processed"] = (tok["input"] + tok["cache_write_5m"] + tok["cache_write_1h"]
                        + tok["cache_read"])
    p = price_row(max(per, key=per.get))
    basis = {"per": 1000000, "input": p[0], "cache_write_5m": p[1], "cache_write_1h": p[2],
             "cache_read": p[3], "output": p[4], "source": "pip-report-card-list-prices"}
    usd = {k: round(v, 4) for k, v in run.items()}
    usd["total"] = round(sum(usd.values()), 4)
    if len(models) > 1:
        usd["by_model"] = {m: round(v, 4) for m, v in per.items()}
        basis["by_model"] = {m: dict(zip(("input", "cache_write_5m", "cache_write_1h",
                                          "cache_read", "output"), price_row(m)))
                             for m in models}
    home = str(Path.home()) if home is None else home
    out: dict = {"card": CARD, "session": Path(path).stem,
                 "transcript": str(path).replace(home, "~", 1) if home else str(path),
                 "model": model}
    if len(models) > 1:
        out["models"] = models
    if since or until:
        out["window"] = {k: v for k, v in (("since", since), ("until", until)) if v}
    out["time"] = {"first_line": first_line, "last_response": last,
                   "work_seconds": round((_when(last) - _when(first_prompt or first_line))
                                         .total_seconds()),
                   "wall_seconds": round((_when(last) - _when(first_line)).total_seconds()),
                   "idle_seconds": round(idle)}
    if first_prompt:
        out["time"]["first_prompt"] = first_prompt
    out.update(turns=turns, tokens=tok, context={"start": ctx[0], "end": ctx[-1], "peak": max(ctx)},
               price_usd_est=usd, price_basis=basis)
    return out
