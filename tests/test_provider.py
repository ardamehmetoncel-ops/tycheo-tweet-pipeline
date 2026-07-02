"""LLM provider helpers: tolerant JSON parsing, output cleaning, fallback path."""
from src.llm.provider import parse_json_object, _clean, generate


def test_parse_json_plain():
    assert parse_json_object('{"posts": ["a"]}') == {"posts": ["a"]}


def test_parse_json_code_fence():
    assert parse_json_object('```json\n{"posts": ["a", "b"]}\n```') == {"posts": ["a", "b"]}


def test_parse_json_embedded_in_prose():
    assert parse_json_object('sure! {"posts": ["a"]} done') == {"posts": ["a"]}


def test_clean_strips_surrounding_quotes():
    assert _clean('"hello world"') == "hello world"


def test_clean_strips_preamble_line():
    assert _clean("Here is a tweet:\nThe actual tweet") == "The actual tweet"


def test_generate_fallback_targets_distinct_markets_and_bumps_temp():
    calls = []

    class Fake:
        def complete(self, system, user, *, max_tokens=1024, temperature=0.7):
            calls.append((user, temperature))
            return "not json"  # forces the JSON attempt to fail -> fallback path

    user = 'DATA\n  [1] "A"\n  [2] "B"\n\nWrite 2 candidate tweets in your voice.'
    generate(Fake(), "sys", user, 2, temperature=0.5)

    fallback = calls[1:]  # calls[0] is the JSON attempt
    assert len(fallback) == 2
    assert "Use market [1]" in fallback[0][0]
    assert "Use market [2]" in fallback[1][0]
    assert abs(fallback[0][1] - 0.50) < 1e-9
    assert abs(fallback[1][1] - 0.58) < 1e-9  # 0.50 + 0.08
