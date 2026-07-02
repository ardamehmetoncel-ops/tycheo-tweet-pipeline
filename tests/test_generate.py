"""Prompt-shaping helpers: reply delimiter restore and market movement rendering."""
from src.generate import _restore_reply_shape, format_market


def test_restore_reply_shape_first_delimiter_only():
    assert _restore_reply_shape(["@a: src || take"], True) == ["@a: src\n---\ntake"]
    assert _restore_reply_shape(["a || b || c"], True) == ["a\n---\nb || c"]
    assert _restore_reply_shape(["a||b"], True) == ["a\n---\nb"]          # spacing-tolerant


def test_restore_reply_shape_gated_on_voice_only():
    assert _restore_reply_shape(["a || b"], False) == ["a || b"]          # untouched


def test_format_market_snapshot_delta_fallback(market):
    m = market(prices=[0.4, 0.6], movement={"available": False})
    out = format_market(m, 0.03)
    assert "since last run" in out and "+3.0pts" in out


def test_format_market_clob_movement_takes_precedence(market):
    m = market(prices=[0.4, 0.6],
               movement={"available": True, "interval": "1d", "change": 0.05})
    out = format_market(m, 0.03)
    assert "over 1d" in out and "since last run" not in out


def test_format_market_no_movement_no_delta(market):
    m = market(prices=[0.4, 0.6], movement={"available": False})
    assert "moved" not in format_market(m, None)
