"""add_movement CLOB cache: reuse within TTL, always fetch when disabled."""
from src.ingestion import polymarket as pm


def _counting_wm(counter):
    def wm(token_id, *, interval="1d", fidelity=60):
        counter["n"] += 1
        return {"available": True, "interval": interval, "change": 0.05}
    return wm


def test_cache_reused_within_ttl(tmp_path, monkeypatch, market):
    monkeypatch.setattr(pm, "_MOVEMENT_CACHE", tmp_path / "mv.json")
    counter = {"n": 0}
    monkeypatch.setattr(pm, "window_movement", _counting_wm(counter))

    pm.add_movement([market(id=i, token=f"t{i}") for i in range(3)],
                    cache_ttl_seconds=3600, pause=0)
    assert counter["n"] == 3

    pm.add_movement([market(id=i, token=f"t{i}") for i in range(3)],
                    cache_ttl_seconds=3600, pause=0)
    assert counter["n"] == 3  # same tokens within TTL -> no new CLOB calls


def test_cache_disabled_always_fetches(tmp_path, monkeypatch, market):
    monkeypatch.setattr(pm, "_MOVEMENT_CACHE", tmp_path / "mv.json")
    counter = {"n": 0}
    monkeypatch.setattr(pm, "window_movement", _counting_wm(counter))

    pm.add_movement([market(token="t")], cache_ttl_seconds=0, pause=0)
    pm.add_movement([market(token="t")], cache_ttl_seconds=0, pause=0)
    assert counter["n"] == 2
