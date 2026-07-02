"""Routing: shared-pool vs voice split, and the serious-persona tier guard."""
from src.routing import sources_split

_SHARED = ["general", "news"]


def test_shared_source_is_info_not_voice():
    # A news-wire source must feed as info even if it also matches a persona tag,
    # so its tone can't leak into the persona voice.
    classifications = {"wire": {"tier": "middle", "tags": ["news"]}}
    persona = {"id": "p", "tags": ["news", "serious"]}
    voice, info = sources_split(persona, classifications, _SHARED)
    assert info == ["wire"] and voice == []


def test_voice_match_non_shared():
    classifications = {"quanty": {"tier": "serious", "tags": ["quant"]}}
    persona = {"id": "p", "tags": ["quant", "serious"]}
    voice, info = sources_split(persona, classifications, _SHARED)
    assert voice == ["quanty"] and info == []


def test_serious_persona_rejects_degen_voice():
    classifications = {"memer": {"tier": "degen", "tags": ["quant"]}}
    persona = {"id": "p", "tags": ["quant", "serious"]}
    voice, info = sources_split(persona, classifications, _SHARED)
    assert voice == []  # degen tone blocked for a serious persona


def test_middle_persona_accepts_degen_voice():
    classifications = {"memer": {"tier": "degen", "tags": ["macro"]}}
    persona = {"id": "p", "tags": ["macro", "middle"]}
    voice, info = sources_split(persona, classifications, _SHARED)
    assert voice == ["memer"]
