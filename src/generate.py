"""Module 5 — generation orchestration.

Prompt structure:
  SYSTEM = GLOBAL_BLOCK + persona.system_prompt
  USER   = sorted/filtered market data + VOICE REFERENCE tweets (tone/style stealing)
"""
from __future__ import annotations

import re
import random
import time

from src import routing
from src.classify.classifier import get_classifications
from src.ingestion import tweets as tw
from src.ingestion.polymarket import (Market, fetch_markets, add_movement,
                                      snapshot_and_diff)
from src.llm import provider as llm

_CONTEXT_PER_SOURCE = 5
_MAX_CONTEXT = 20
_MAX_CONTEXT_VOICE_ONLY = 40  # no market data competing for tokens
_MARKETS_PER_PERSONA = 5

# Personas that get 0% (or 100%) markets filtered out — these prices create absurd calls
_FILTER_ZERO_MARKETS = {"edge_printr", "still_has_value"}

# Tweets containing these terms are stripped from voice-only persona context
_MARKET_KEYWORDS = {
    "polymarket", "kalshi", "manifold", "prediction market",
    "$poly", "poly odds", "metaculus", "augur", "limitless",
}

# Matches any percentage figure — catches implicit market language ("at 34%", "odds cratering to 12%")
_PERCENT_RE = re.compile(r'\b\d{1,3}%')

# ---------------------------------------------------------------------------
# GLOBAL BLOCK — Grok-optimised: tight and direct
# ---------------------------------------------------------------------------
GLOBAL_BLOCK = """
You are a real Twitter account with opinions. You take sides. You are not neutral, cautious, or an assistant.

BANNED (hard rules):
- Hashtags. NFA/DYOR disclaimers. Saying or implying you are an AI. Em-dashes.
- Emoji only where your persona's voice calls for it — not sprinkled in.
- Corporate or brand tone. Forced jokes.
- Naming prediction market platforms — never write "Polymarket", "Kalshi", "Manifold", or any platform name. Say "the market" or just cite the price.
- ISO date format (YYYY-MM-DD) — never write dates like "2026-07-03". Write "July 3" or "end of month" or skip the date entirely.
- Generic closings — never end on "The price reveals...", "Easy spot to...", "The number shows...", or any summary sentence. End on the sharpest word.

OUTPUT:
- English only. 280 character hard limit.
- Lead with the sharpest part — if your first sentence is setup or context, cut it and start with sentence two.
- When market data is present: every candidate covers a DIFFERENT market — never two candidates on the same market. One tweet = one market only.
- Output tweet text only. No labels, no intro, no surrounding quotes, no explanation.
""".strip()

_NUMBER_DISCIPLINE_BLOCK = """NUMBER DISCIPLINE:
Use only numbers from the market data below. Never invent probabilities, prices, or point changes.
Only mention a price movement if the data explicitly shows a before/after value or a "moved Xpts" line.
NUMERALS ONLY — ZERO EXCEPTIONS: every number, percentage, and dollar amount is a numeral in compact form.
"2%" never "two percent" or "2 percent". "$8.3M" never "8.3 million dollars". If you catch yourself spelling a number, rewrite it."""

_GLOBAL_BLOCK_VOICE_ONLY = """
You are a real Twitter account with opinions. You take sides. You are not neutral, cautious, or an assistant.

BANNED (hard rules):
- Hashtags. NFA/DYOR disclaimers. Saying or implying you are an AI. Em-dashes.
- Emoji only where your persona's voice calls for it — not sprinkled in.
- Corporate or brand tone. Forced jokes.
- Any reference to prediction markets, betting platforms, odds, prices, trading positions, or market outcomes. Never name Polymarket, Kalshi, Manifold, or any similar platform. Never use betting or trading language ("edge", "fade", "priced in", "at X%", "volume", "flow").

OUTPUT:
- English only.
- Each candidate covers a different topic.
- Follow your persona's output format exactly — do not simplify or skip required lines.
- No surrounding quotes, no intro, no explanation outside of the format.
""".strip()

_MARKET_HANDLE_TAGS = {"crypto", "quant"}

# Prediction market platform official accounts — always excluded from voice-only context
# regardless of how the classifier tagged them (often mis-tagged as general/news)
_PLATFORM_HANDLES = {
    "kalshi", "kalshi_film", "kalshihq", "kalshinewsroom",
    "kalshipolitics", "kalshisports",
    "caronpolymarket", "polymarketsport", "polymarkettrade",
    "predofficial", "predmtrader",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _movement_magnitude(m: Market) -> float:
    mv = m.movement or {}
    return abs(mv.get("change", 0.0)) if mv.get("available") else 0.0


def _is_zero_market(m: Market) -> bool:
    """True if any outcome is effectively resolved (<1%) — no real edge to express."""
    return any(p < 0.01 for p in m.prices)


def format_market(m: Market, delta: float | None = None) -> str:
    odds = " | ".join(f"{o}: {p*100:.0f}%" for o, p in zip(m.outcomes, m.prices))
    line = f'"{m.question}" — {odds}'
    mv = m.movement or {}
    if mv.get("available"):
        line += f" — moved {mv['change']*100:+.1f}pts over {mv['interval']}"
    elif delta:                                   # fallback: run-over-run snapshot delta
        line += f" — moved {delta*100:+.1f}pts since last run"
    if m.volume_24h:
        line += f" — vol ${m.volume_24h:,.0f}"
    return line


def markets_for_persona(persona: dict, markets: list[Market],
                        offset: int = 0) -> list[Market]:
    pool = markets

    # filter 0% markets for personas that make bad calls on them
    if persona["id"] in _FILTER_ZERO_MARKETS:
        pool = [m for m in pool if not _is_zero_market(m)]

    # fade needs a real chalk (≥65% favorite) — close markets produce weak fades
    if persona["id"] == "fade_the_chalk":
        chalk_pool = [m for m in pool if max(m.prices, default=0) >= 0.65]
        pool = chalk_pool if chalk_pool else pool  # fall back if no chalk exists

    # whale-watch persona needs top volume markets — no offset, always highest flow
    if persona["id"] == "size_is_hitting":
        return sorted(pool, key=lambda m: m.volume_24h or 0, reverse=True)[:_MARKETS_PER_PERSONA]

    # goblin needs niche/weird markets — lowest volume, most obscure
    if persona["id"] == "market_goblin":
        return sorted(pool, key=lambda m: m.volume_24h or 0)[:_MARKETS_PER_PERSONA]

    # degen needs absurdly low-probability markets — "so you're saying there's a chance"
    if persona["id"] == "still_has_value":
        return sorted(pool, key=lambda m: min(m.prices) if m.prices else 1.0)[:_MARKETS_PER_PERSONA]

    # sort by movement magnitude; each persona gets a shifted window for variety
    ranked = sorted(pool, key=_movement_magnitude, reverse=True)
    if not ranked:
        return []
    # window <= len(ranked) guarantees the wrap-around slice never repeats a market
    window = min(_MARKETS_PER_PERSONA, len(ranked))
    start = (offset * _MARKETS_PER_PERSONA) % len(ranked)
    return (ranked + ranked)[start:start + window]


def _collect_tweets(source, handles: list[str], per: int, cap: int,
                    seed: int | None = None,
                    exclude_keywords: set[str] | None = None,
                    min_length: int = 40,
                    fetch_limit: int = 30,
                    include_handle: bool = False) -> list[str]:
    rng = random.Random(seed)
    shuffled = rng.sample(handles, len(handles))
    out: list[str] = []
    for h in shuffled:
        all_tweets = [t for t in source.fetch(h, fetch_limit)
                      if len(t.get("text", "")) >= min_length
                      and not t.get("text", "").startswith("RT @")]
        if exclude_keywords:
            all_tweets = [
                t for t in all_tweets
                if not any(kw in t["text"].lower() for kw in exclude_keywords)
                and not _PERCENT_RE.search(t["text"])
            ]
        sampled = rng.sample(all_tweets, min(per, len(all_tweets)))
        for t in sampled:
            if include_handle:
                tid = t.get("id", "")
                url = f" [https://x.com/{h}/status/{tid}]" if tid else ""
                text = f"@{h}{url}: {t['text']}"
            else:
                text = t["text"]
            out.append(text)
            if len(out) >= cap:
                return out
    return out


def _restore_reply_shape(candidates: list[str], voice_only: bool) -> list[str]:
    """Voice-only reply personas emit "source || take" on a single line, which keeps
    the model's JSON array valid (no raw newlines inside strings). Convert that back
    to the two-line source / reply shape the length-check and UI expect, splitting on
    the first "||" only so a stray "||" inside the take stays literal."""
    if not voice_only:
        return candidates
    return [re.sub(r"\s*\|\|\s*", "\n---\n", c, count=1) for c in candidates]


# ---------------------------------------------------------------------------
# Prompt builders
# ---------------------------------------------------------------------------
def build_system_prompt(persona: dict) -> str:
    if persona.get("ignore_markets"):
        return _GLOBAL_BLOCK_VOICE_ONLY + "\n\n---\n\n" + persona["system_prompt"].strip()
    block = GLOBAL_BLOCK + "\n\n" + _NUMBER_DISCIPLINE_BLOCK
    return block + "\n\n---\n\n" + persona["system_prompt"].strip()


def build_user_prompt(markets: list[Market],
                      voice_tweets: list[str], n: int, *,
                      voice_only: bool = False,
                      deltas: dict | None = None) -> str:
    parts: list[str] = []

    if markets:
        parts.append(
            "PREDICTION MARKET DATA — each line is a separate independent market.\n"
            "Use only names and numbers that appear below. Do not combine odds across markets."
        )
        for i, m in enumerate(markets):
            parts.append(f"  [{i+1}] {format_market(m, (deltas or {}).get(m.id))}")

    if voice_tweets:
        if voice_only:
            parts.append(
                "\nVOICE REFERENCE — these are real tweets happening right now on Twitter. "
                "This is your only source material. Pick topics, reactions, and conversations "
                "that are alive in here and work from them. Do not copy sentences verbatim:"
            )
        else:
            parts.append(
                "\nVOICE REFERENCE — these tweets contain real events, opinions, and reactions happening right now. "
                "Mine them for ideas and angles: what just happened, what people are reacting to, what the narrative is. "
                "Connect those events and ideas to the market data above — that connection is the tweet. "
                "Also steal their tone, energy, and speaking style. Do not copy sentences verbatim:"
            )
        for t in voice_tweets:
            parts.append(f"  - {t}")

    if voice_only:
        parts.append(
            f"\nWrite {n} candidate tweets in your persona's voice, each about a different topic from the tweets above."
        )
    else:
        parts.append(
            f"\nWrite {n} candidate tweets in your persona's voice. "
            f"Each MUST cover a DIFFERENT numbered market — once you use [1], [1] is locked for all other candidates. "
            f"Once you use [2], [2] is locked. Never two candidates on the same bracketed market."
        )
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------
def run_batch(cfg: dict, *, market_limit: int | None = None,
              with_movement: bool = True,
              persona_counts: dict | None = None) -> dict[str, list[str]]:
    settings = cfg["settings"]
    n_default = max(1, min(4, settings.get("llm", {}).get("candidates_per_run", 3)))
    shared_tags = settings.get("shared_tags", ["general", "news"])
    pm = settings.get("polymarket", {})
    fetch_limit = settings.get("tweet_source", {}).get("per_account_limit", 30)

    classifications = get_classifications(cfg)
    provider = llm.get_provider(cfg)
    source = tw.get_source(cfg, cache_only=True)   # generation never live-fetches

    limit = market_limit or pm.get("markets_limit", 50)
    markets = fetch_markets(cfg, limit=limit)
    if with_movement:
        add_movement(markets, interval=pm.get("movement_interval", "1d"),
                     fidelity=pm.get("movement_fidelity", 60),
                     cache_ttl_seconds=pm.get("movement_cache_ttl_hours", 1) * 3600)
    deltas = snapshot_and_diff(markets)

    out: dict[str, list[str]] = {}
    for persona_idx, persona in enumerate(cfg["personas"]):
        # persona_counts=None (CLI/full-default) -> every persona gets n_default.
        # persona_counts given (UI/regen) -> only listed personas run; the rest skip.
        # This stops a single-persona regen from silently regenerating the whole roster.
        if persona_counts is None:
            n = n_default
        else:
            n = int(persona_counts.get(persona["id"], 0))
        if n == 0:
            out[persona["id"]] = []
            continue

        voice_only = bool(persona.get("ignore_markets"))
        if voice_only:
            persona_markets = []
        else:
            persona_markets = markets_for_persona(persona, markets, offset=persona_idx)
            if not persona_markets:
                out[persona["id"]] = []
                continue

        voice_h, info_h = routing.sources_split(persona, classifications, shared_tags)
        if voice_only:
            all_handles = [
                h for h in classifications
                if h.lower() not in _PLATFORM_HANDLES
                and not (_MARKET_HANDLE_TAGS & set(classifications.get(h, {}).get("tags", [])))
            ]
            if not all_handles:
                print(f"[skip] {persona['id']}: no handles left after voice-only filter")
                out[persona["id"]] = []
                continue
        else:
            all_handles = [h for h in voice_h + [h for h in info_h if h not in voice_h]
                           if h.lower() not in _PLATFORM_HANDLES]
        tweet_cap = _MAX_CONTEXT_VOICE_ONLY if voice_only else _MAX_CONTEXT
        voice_tweets = _collect_tweets(source, all_handles,
                                       _CONTEXT_PER_SOURCE, tweet_cap,
                                       seed=(persona_idx + int(time.time()) // 1800) if voice_only else None,
                                       exclude_keywords=_MARKET_KEYWORDS if voice_only else None,
                                       min_length=60 if voice_only else 40,
                                       fetch_limit=fetch_limit,
                                       include_handle=voice_only)

        # Voice-only personas quote a real tweet verbatim; with no context they
        # cannot follow their format, so skip cleanly instead of emitting garbage.
        if voice_only and not voice_tweets:
            print(f"[skip] {persona['id']}: no voice tweets available (populate cache via fetch_handles)")
            out[persona["id"]] = []
            continue

        system = build_system_prompt(persona)
        user = build_user_prompt(persona_markets, voice_tweets, n,
                                 voice_only=voice_only, deltas=deltas)
        temperature = persona.get("temperature", 0.8)

        candidates = llm.generate(provider, system, user, n, temperature=temperature)
        candidates = _restore_reply_shape(candidates, voice_only)
        filtered, dropped = [], 0
        for t in candidates:
            if t.strip().upper() == "SKIP":
                continue
            # For reply-style output "source\n---\nreply", 280 char applies to reply only
            reply_part = t.split("\n---\n", 1)[-1] if "\n---\n" in t else t
            if len(reply_part) > 280:
                print(f"[drop] {persona['id']}: {len(reply_part)} chars — over 280, excluded")
                dropped += 1
                continue
            filtered.append(t)
        if dropped > 0:
            retry_user = user + "\n\nIMPORTANT: Every tweet must be strictly under 280 characters. Count carefully before outputting."
            retry = llm.generate(provider, system, retry_user, dropped, temperature=temperature)
            retry = _restore_reply_shape(retry, voice_only)
            for t in retry:
                reply_part = t.split("\n---\n", 1)[-1] if "\n---\n" in t else t
                if t.strip().upper() != "SKIP" and len(reply_part) <= 280:
                    filtered.append(t)
        out[persona["id"]] = filtered

    return out


if __name__ == "__main__":
    from src.config import load_config
    import json
    cfg = load_config()
    batch = run_batch(cfg)
    print(json.dumps(batch, indent=2, ensure_ascii=False))
