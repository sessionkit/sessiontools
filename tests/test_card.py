"""`session card` and `sessiontools.card`: one session's numbers as
session-card/1, on synthetic transcripts written to tmp_path."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

from sessiontools import card as cardmod
from sessiontools import cli

SID = "11111111-2222-4333-8444-555555555555"
SCHEMA = json.loads((Path(cardmod.__file__).parent / "session-card.schema.json").read_text())


def stamp(sec: int) -> str:
    return f"2026-12-09T10:00:{sec:02d}.000Z"


def prompt(sec, text="do it", **extra):
    return {"type": "user", "timestamp": stamp(sec), "message": {"role": "user", "content": text},
            **extra}


def reply(sec, mid, model="claude-sonnet-5-5", content=None, inp=1, w=0, w1=0, rd=0, out=1):
    usage = {"input_tokens": inp, "cache_creation_input_tokens": w,
             "cache_creation": {"ephemeral_1h_input_tokens": w1},
             "cache_read_input_tokens": rd, "output_tokens": out}
    return {"type": "assistant", "timestamp": stamp(sec),
            "message": {"id": mid, "model": model, "usage": usage,
                        "content": content or [{"type": "text", "text": "ok"}]}}


def tool_use():
    return {"type": "tool_use", "id": "t", "name": "Bash", "input": {}}


def result(sec, content="fine", is_error=False):
    r = {"type": "tool_result", "tool_use_id": "t", "content": content}
    if is_error:
        r["is_error"] = True
    return {"type": "user", "timestamp": stamp(sec),
            "message": {"role": "user", "content": [r]}}


def write(tmp_path, lines, sid=SID, proj="proj"):
    d = tmp_path / proj
    d.mkdir(exist_ok=True)
    p = d / f"{sid}.jsonl"
    p.write_text("".join(json.dumps(x) + "\n" for x in lines) + "not json\n")
    return p


def valid(doc):
    jsonschema.validate(doc, SCHEMA)
    return doc


def test_a_response_written_once_per_block_counts_once(tmp_path):
    blocks = [reply(2, "m1", content=[tool_use()], inp=10, out=5),
              reply(3, "m1", content=[tool_use()], inp=10, out=5),
              reply(4, "m2", inp=7, out=3)]
    doc = valid(cardmod.card(write(tmp_path, [prompt(1)] + blocks)))
    assert doc["turns"]["responses"] == 2
    assert doc["tokens"]["input"] == 17 and doc["tokens"]["output"] == 8
    assert doc["turns"]["tool_calls"] == 2        # tool calls count per line


def test_cache_writes_split_into_5m_and_1h(tmp_path):
    doc = valid(cardmod.card(write(tmp_path, [prompt(1), reply(2, "m1", inp=2, w=100, w1=30,
                                                               rd=50)])))
    t = doc["tokens"]
    assert (t["cache_write_5m"], t["cache_write_1h"], t["cache_read"]) == (70, 30, 50)
    assert t["processed"] == 2 + 70 + 30 + 50
    assert doc["context"] == {"start": 152, "end": 152, "peak": 152}


def test_an_ismeta_user_line_is_no_prompt(tmp_path):
    lines = [prompt(1, "meta", isMeta=True), prompt(2, "real"), reply(3, "m1")]
    doc = valid(cardmod.card(write(tmp_path, lines)))
    assert doc["turns"]["prompts"] == 1
    assert doc["time"]["first_prompt"] == stamp(2)


def test_a_tool_result_alone_is_no_prompt(tmp_path):
    doc = valid(cardmod.card(write(tmp_path, [result(1), reply(2, "m1")])))
    assert doc["turns"]["prompts"] == 0
    assert "first_prompt" not in doc["time"]


def test_tool_errors_and_refusals_are_counted(tmp_path):
    lines = [prompt(1), reply(2, "m1"),
             result(3, "boom", is_error=True),
             result(4, "bash: Operation not permitted"),
             result(5, "PERMISSION DENIED here"),
             result(6, "all good")]
    turns = valid(cardmod.card(write(tmp_path, lines)))["turns"]
    assert turns["tool_errors"] == 1
    assert turns["refusals"] == 2


def test_the_window_counts_only_lines_inside_it(tmp_path):
    lines = [prompt(1), reply(2, "m1", out=1), reply(10, "m2", out=10), reply(20, "m3", out=100)]
    p = write(tmp_path, lines)
    both = valid(cardmod.card(p, since=stamp(5), until=stamp(15)))
    assert both["tokens"]["output"] == 10
    assert both["window"] == {"since": stamp(5), "until": stamp(15)}
    since = valid(cardmod.card(p, since=stamp(5)))
    assert since["tokens"]["output"] == 110 and since["window"] == {"since": stamp(5)}
    until = valid(cardmod.card(p, until=stamp(15)))
    assert until["tokens"]["output"] == 11 and until["window"] == {"until": stamp(15)}
    assert "window" not in cardmod.card(p)


def test_models_appears_only_when_two_models_answered(tmp_path):
    one = valid(cardmod.card(write(tmp_path, [prompt(1), reply(2, "m1"), reply(3, "m2")])))
    assert "models" not in one
    two = valid(cardmod.card(write(tmp_path, [prompt(1), reply(2, "m1", model="claude-opus-5"),
                                              reply(3, "m2"), reply(4, "m3")], sid="b")))
    assert two["models"] == {"claude-opus-5": 1, "claude-sonnet-5-5": 2}
    assert two["model"] == "claude-sonnet-5-5"


def test_price_rows_sonnet_and_opus_for_unknown():
    assert cardmod.price_row("claude-sonnet-5-5") == cardmod.PRICE["sonnet"]
    assert cardmod.price_row("claude-haiku-4") == cardmod.PRICE["haiku"]
    assert cardmod.price_row("mystery-model") == cardmod.PRICE["opus"]
    assert cardmod.price_row("") == cardmod.PRICE["opus"]


def test_the_price_follows_the_last_model(tmp_path):
    lines = [prompt(1), reply(2, "m1", model="claude-sonnet-5-5", inp=1_000_000, out=0)]
    doc = valid(cardmod.card(write(tmp_path, lines)))
    assert doc["price_basis"]["input"] == 2 and doc["price_usd_est"]["input"] == 2.0
    lines = [prompt(1), reply(2, "m1", model="mystery", inp=1_000_000, out=0)]
    doc = valid(cardmod.card(write(tmp_path, lines, sid="c")))
    assert doc["price_basis"]["input"] == 4 and doc["price_usd_est"]["total"] == 4.0


def test_work_seconds_run_from_the_first_prompt(tmp_path):
    lines = [result(1), prompt(5), reply(20, "m1")]
    t = valid(cardmod.card(write(tmp_path, lines)))["time"]
    assert (t["first_line"], t["work_seconds"], t["wall_seconds"]) == (stamp(1), 15, 19)
    assert t["last_response"] == stamp(20)


def test_work_seconds_fall_back_to_the_first_line_without_a_prompt(tmp_path):
    t = valid(cardmod.card(write(tmp_path, [result(1), reply(9, "m1")])))["time"]
    assert t["work_seconds"] == t["wall_seconds"] == 8


def test_session_and_transcript_home_shown_as_tilde(tmp_path):
    p = write(tmp_path, [prompt(1), reply(2, "m1")])
    doc = valid(cardmod.card(p, home=str(tmp_path)))
    assert doc["session"] == SID
    assert doc["transcript"] == f"~/proj/{SID}.jsonl"
    elsewhere = cardmod.card(p, home="/nowhere")
    assert elsewhere["transcript"] == str(p)


def test_no_responses_raises_card_error(tmp_path):
    with pytest.raises(cardmod.CardError, match="no responses in that window"):
        cardmod.card(write(tmp_path, [prompt(1)]))
    with pytest.raises(cardmod.CardError, match="no responses in that window"):
        cardmod.card(write(tmp_path, [prompt(1), reply(2, "m1")], sid="w"), since=stamp(30))


# --- the verb -----------------------------------------------------------------------

@pytest.fixture
def projects(tmp_path, monkeypatch):
    root = tmp_path / "projects"
    root.mkdir()
    monkeypatch.setenv("CLAUDE_PROJECTS_DIR", str(root))
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    monkeypatch.delenv("CLAUDE_SESSION_ID", raising=False)
    return root


def run(argv, capsys):
    rc = cli.main(argv)
    out, err = capsys.readouterr()
    return rc, out, err


def test_card_is_a_verb_with_a_handler_and_a_parser(capsys):
    assert "card" in dict(cli.VERBS)
    assert cli.HANDLERS["card"] is cli._card
    assert cli.PARSERS["card"] == "sessiontools.cli:_card_parser"
    assert "\n  card " in run([], capsys)[1]


def test_the_verb_prints_a_card_for_a_session_id(projects, capsys):
    write(projects, [prompt(1), reply(2, "m1", out=9)], proj="p1")
    rc, out, err = run(["card", SID[:8]], capsys)
    assert rc == 0 and err == ""
    doc = valid(json.loads(out))
    assert doc["session"] == SID and doc["tokens"]["output"] == 9
    assert out == json.dumps(doc, indent=1) + "\n"


def test_the_verb_takes_since_and_until(projects, capsys):
    write(projects, [prompt(1), reply(2, "m1", out=1), reply(10, "m2", out=10)], proj="p1")
    rc, out, _ = run(["card", SID, "--since", stamp(5), "--until", stamp(15)], capsys)
    doc = valid(json.loads(out))
    assert rc == 0 and doc["tokens"]["output"] == 10
    assert doc["window"] == {"since": stamp(5), "until": stamp(15)}


def test_an_unknown_session_exits_1_and_says_so(projects, capsys):
    rc, out, err = run(["card", "ffffffff"], capsys)
    assert rc == 1 and out == ""
    assert err == f"session card: no transcript for 'ffffffff' (under {projects})\n"


def test_an_empty_window_exits_1_with_the_reason(projects, capsys):
    write(projects, [prompt(1), reply(2, "m1")], proj="p1")
    rc, out, err = run(["card", SID, "--since", stamp(40)], capsys)
    assert rc == 1 and out == ""
    assert err == "session card: no responses in that window\n"


def _idle(tmp_path, lines):
    return valid(cardmod.card(write(tmp_path, lines)))["time"]["idle_seconds"]


def test_idle_counts_a_gap_from_response_to_prompt(tmp_path):
    assert _idle(tmp_path, [prompt(1), reply(2, "m1"), prompt(10), reply(11, "m2")]) == 8


def test_idle_skips_a_gap_with_a_tool_result_between(tmp_path):
    lines = [prompt(1), reply(2, "m1", content=[tool_use()]), result(5), reply(6, "m2"),
             prompt(9)]
    assert _idle(tmp_path, lines) == 3


def test_idle_is_zero_with_one_prompt(tmp_path):
    lines = [prompt(1), reply(2, "m1", content=[tool_use()]), result(3), reply(4, "m2")]
    assert _idle(tmp_path, lines) == 0


def test_idle_counts_from_a_response_s_last_block(tmp_path):
    assert _idle(tmp_path, [prompt(1), reply(2, "m1"), reply(4, "m1"), prompt(7)]) == 3


def test_idle_is_reset_by_a_tool_result(tmp_path):
    # A prompt typed after a tool result, before any response: no wait.
    lines = [prompt(1), reply(2, "m1", content=[tool_use()]), result(5), prompt(9),
             reply(10, "m2")]
    assert _idle(tmp_path, lines) == 0


def test_idle_skips_a_synthetic_reply(tmp_path):
    # A synthetic reply is no response: the wait runs from the real one.
    lines = [prompt(1), reply(2, "m1"), reply(6, "m2", model=cardmod.SYNTHETIC), prompt(9)]
    assert _idle(tmp_path, lines) == 7


def test_idle_never_counts_a_gap_backwards(tmp_path):
    # Stamps out of order: a gap below zero counts as zero.
    assert _idle(tmp_path, [prompt(1), reply(9, "m1"), prompt(5), reply(10, "m2")]) == 0


def test_a_second_only_since_keeps_its_own_second(tmp_path):
    line = reply(5, "m1")
    line["timestamp"] = "2026-12-09T10:00:05.500Z"
    p = write(tmp_path, [line])
    doc = valid(cardmod.card(p, since="2026-12-09T10:00:05Z"))
    assert doc["turns"]["responses"] == 1
    with pytest.raises(cardmod.CardError):
        cardmod.card(p, until="2026-12-09T10:00:05Z")


def test_a_bad_since_raises_card_error(tmp_path):
    with pytest.raises(cardmod.CardError, match="--since"):
        cardmod.card(write(tmp_path, [prompt(1), reply(2, "m1")]), since="noon")
