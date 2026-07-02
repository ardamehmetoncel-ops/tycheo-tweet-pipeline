"""Module 6 — local web UI (Flask).

Persona cards showing this run's candidates: read, copy, post manually elsewhere.
Each card has an editable @handle that persists to config/handles.yaml.
No auto-posting, no scheduling, no X write integration.

Run:  python -m src.web.app   ->  http://127.0.0.1:5050
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re

from flask import Flask, abort, jsonify, render_template, request

from src import cache
from src.config import load_config, save_persona_handle, CACHE_DIR
from src.generate import run_batch

app = Flask(__name__)
_LAST_BATCH = CACHE_DIR / "last_batch.json"
_BATCHES_DIR = CACHE_DIR / "batches"
_TIER_ORDER = {"serious": 0, "middle": 1, "degen": 2}


def _tier(persona: dict) -> str:
    for t in ("serious", "middle", "degen"):
        if t in persona.get("tags", []):
            return t
    return "middle"


def _personas_view(cfg: dict) -> list[dict]:
    view = []
    for p in cfg["personas"]:
        view.append({
            "id": p["id"], "name": p["name"], "handle": p.get("handle", ""),
            "tags": p.get("tags", []), "tier": _tier(p),
            "reactive": bool(p.get("sentiment_reactive")),
            "voice_only": bool(p.get("ignore_markets")),
        })
    view.sort(key=lambda p: (_TIER_ORDER.get(p["tier"], 1), p["name"]))
    return view


def _load_last() -> dict:
    if _LAST_BATCH.exists():
        try:
            return json.loads(_LAST_BATCH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    return {}


@app.route("/")
def index():
    cfg = load_config()
    last = _load_last()
    n_default = min(4, max(1, cfg["settings"].get("llm", {}).get("candidates_per_run", 3)))
    return render_template("index.html",
                           personas=_personas_view(cfg),
                           batch=last.get("batch", {}),
                           ran_at=last.get("ran_at"),
                           provider=cfg["settings"].get("llm", {}).get("provider"),
                           n_default=n_default)


# Batch files are named by run_batch's timestamp format: YYYY-MM-DD_HH-MM-SS.json
_BATCH_NAME = re.compile(r"\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}")


@app.route("/history")
def history():
    runs = []
    if _BATCHES_DIR.exists():
        for f in sorted(_BATCHES_DIR.glob("*.json"), reverse=True):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            batch = data.get("batch", {})
            runs.append({
                "name": f.stem,
                "ran_at": data.get("ran_at", f.stem),
                "personas": sum(1 for posts in batch.values() if posts),
                "drafts": sum(len(posts) for posts in batch.values()),
            })
    return render_template("history.html", runs=runs)


@app.route("/history/<name>")
def history_batch(name: str):
    if not _BATCH_NAME.fullmatch(name):
        abort(404)
    path = _BATCHES_DIR / f"{name}.json"
    if not path.exists():
        abort(404)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        abort(404)
    batch = data.get("batch", {})

    cfg = load_config()
    known = {p["id"]: p for p in _personas_view(cfg)}
    cards = []
    for pid, posts in batch.items():
        if not posts:
            continue
        p = known.get(pid)
        cards.append({
            "name": p["name"] if p else pid,
            "handle": p["handle"] if p else "",
            "tier": p["tier"] if p else "middle",
            "voice_only": p["voice_only"] if p else False,
            "posts": posts,
        })
    cards.sort(key=lambda c: (_TIER_ORDER.get(c["tier"], 1), c["name"]))
    return render_template("batch.html",
                           name=name,
                           ran_at=data.get("ran_at", name),
                           cards=cards)


@app.route("/run", methods=["POST"])
def run():
    data = request.get_json(force=True) or {}
    counts = {k: max(0, min(4, int(v))) for k, v in data.get("counts", {}).items()}
    cfg = load_config()
    prev_batch = _load_last().get("batch", {})
    try:
        batch = run_batch(cfg, persona_counts=counts if counts else None)
    except Exception as e:
        return jsonify({"error": f"{type(e).__name__}: {e}"}), 500
    # Keep previous drafts for any persona not actively generated this run:
    # skipped (n=0) personas, and — on a single-persona regen — every other persona.
    if counts:
        merged = dict(prev_batch)
        for pid, n in counts.items():
            if n > 0:
                merged[pid] = batch.get(pid, [])
        batch = merged
    ran_at = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    payload = {"ran_at": ran_at, "batch": batch}
    cache.save(_LAST_BATCH, payload)
    _BATCHES_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = dt.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    cache.save(_BATCHES_DIR / f"{timestamp}.json", payload)
    return jsonify({"ran_at": ran_at, "batch": batch})


@app.route("/handle", methods=["POST"])
def handle():
    data = request.get_json(force=True)
    pid = data.get("persona_id")
    value = (data.get("handle") or "").strip().lstrip("@").strip()
    if not pid:
        return jsonify({"error": "missing persona_id"}), 400
    save_persona_handle(pid, value)
    return jsonify({"ok": True, "handle": value})


if __name__ == "__main__":
    # Debugger off by default (it exposes an RCE console); opt in with FLASK_DEBUG=1.
    app.run(host="127.0.0.1", port=5050, debug=os.getenv("FLASK_DEBUG") == "1")
