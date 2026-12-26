"""Pricing each response at its own model's rates."""

from __future__ import annotations

from sessiontools import card as cardmod

from test_card import prompt, reply, valid, write

OPUS, FABLE = "claude-opus-4-7", "claude-fable-5"
U1 = dict(inp=1000, w=400, w1=100, rd=5000, out=300)
U2 = dict(inp=700, w=200, w1=50, rd=3000, out=900)


def usage(**kw):
    r = reply(0, "x", **kw)["message"]["usage"]
    return r


def two(tmp_path):
    return cardmod.card(write(tmp_path, [prompt(1), reply(2, "a", OPUS, **U1),
                                         reply(3, "b", FABLE, **U2)]))


def test_parts_priced_apart_add_up_to_total(tmp_path):
    doc = valid(two(tmp_path))
    a = cardmod._usd(usage(**U1), cardmod.price_row(OPUS))
    b = cardmod._usd(usage(**U2), cardmod.price_row(FABLE))
    want = {k: round(a[k] + b[k], 4) for k in a}
    u = doc["price_usd_est"]
    assert {k: u[k] for k in want} == want
    assert u["total"] == round(sum(want.values()), 4)
    # priced all at the last model's rates would differ
    last = cardmod.price_row(FABLE)
    flat = sum(cardmod._usd(usage(**x), last)["output"] for x in (U1, U2))
    assert u["output"] != round(flat, 4)


def test_by_model_holds_each_models_total(tmp_path):
    doc = two(tmp_path)
    bm = doc["price_usd_est"]["by_model"]
    for m, kw in ((OPUS, U1), (FABLE, U2)):
        assert bm[m] == round(sum(cardmod._usd(usage(**kw), cardmod.price_row(m)).values()), 4)
    assert bm[OPUS] != bm[FABLE]
    pb = doc["price_basis"]
    assert set(pb["by_model"]) == {OPUS, FABLE}
    assert pb["by_model"][OPUS] == dict(zip(
        ("input", "cache_write_5m", "cache_write_1h", "cache_read", "output"),
        cardmod.PRICE["opus"]))
    assert pb["input"] == cardmod.PRICE["fable"][0]     # flat fields: last model


def test_one_model_has_no_by_model_and_todays_total(tmp_path):
    doc = valid(cardmod.card(write(tmp_path, [prompt(1), reply(2, "a", OPUS, **U1),
                                              reply(3, "b", OPUS, **U2)])))
    assert "by_model" not in doc["price_usd_est"]
    assert "by_model" not in doc["price_basis"]
    p = cardmod.PRICE["opus"]
    t = doc["tokens"]
    want = (t["input"] * p[0] + t["cache_write_5m"] * p[1] + t["cache_write_1h"] * p[2]
            + t["cache_read"] * p[3] + t["output"] * p[4]) / 1e6
    assert doc["price_usd_est"]["total"] == round(want, 4)


def test_synthetic_line_is_skipped(tmp_path):
    sonnet = "claude-sonnet-4-6"
    doc = valid(cardmod.card(write(tmp_path, [
        prompt(1), reply(2, "a", sonnet, **U1),
        reply(3, "b", cardmod.SYNTHETIC, inp=0, w=0, w1=0, rd=0, out=0)])))
    assert "by_model" not in doc["price_usd_est"]
    assert "by_model" not in doc["price_basis"]
    assert doc["model"] == sonnet
    assert doc["price_basis"]["input"] == cardmod.PRICE["sonnet"][0]


def test_flat_basis_is_the_dearest_models_row(tmp_path):
    doc = valid(cardmod.card(write(tmp_path, [
        prompt(1), reply(2, "a", FABLE, **U2), reply(3, "b", "claude-haiku-4-5", **U1)])))
    assert doc["model"] == "claude-haiku-4-5"
    pb = doc["price_basis"]
    f = cardmod.PRICE["fable"]
    assert (pb["input"], pb["cache_write_5m"], pb["cache_write_1h"],
            pb["cache_read"], pb["output"]) == f
