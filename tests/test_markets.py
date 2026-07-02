"""markets_for_persona: window de-duplication and per-persona selection rules."""
from src.generate import markets_for_persona


def test_wraparound_never_duplicates(market):
    # Regression: small pools once produced the same market twice in one window.
    for pool_size in range(1, 8):
        markets = [market(id=i, movement={"available": True, "change": (i + 1) * 0.01})
                   for i in range(pool_size)]
        for offset in range(12):
            sel = markets_for_persona({"id": "tick_by_tick"}, markets, offset=offset)
            ids = [m.id for m in sel]
            assert len(ids) == len(set(ids)), (pool_size, offset, ids)
            assert len(sel) == min(5, pool_size)


def test_size_is_hitting_takes_top_volume(market):
    markets = [market(id=i, volume_24h=v) for i, v in enumerate([10, 500, 300, 50, 900, 5])]
    vols = [m.volume_24h for m in markets_for_persona({"id": "size_is_hitting"}, markets)]
    assert vols == sorted(vols, reverse=True)


def test_goblin_takes_low_volume(market):
    markets = [market(id=i, volume_24h=v) for i, v in enumerate([10, 500, 300, 50, 900, 5])]
    vols = [m.volume_24h for m in markets_for_persona({"id": "market_goblin"}, markets)]
    assert vols == sorted(vols)


def test_edge_printr_drops_zero_markets(market):
    markets = [market(id=0, prices=[0.005, 0.995]),  # resolved -> dropped
               market(id=1, prices=[0.4, 0.6], movement={"available": True, "change": 0.1})]
    ids = [m.id for m in markets_for_persona({"id": "edge_printr"}, markets)]
    assert ids == ["1"]


def test_fade_needs_a_chalk(market):
    markets = [market(id=0, prices=[0.5, 0.5]),   # no chalk
               market(id=1, prices=[0.8, 0.2])]   # chalk >= 0.65
    sel = markets_for_persona({"id": "fade_the_chalk"}, markets)
    assert all(max(m.prices) >= 0.65 for m in sel)


def test_still_has_value_lowest_prob_no_zeros(market):
    markets = [market(id=0, prices=[0.005, 0.995]),  # zero -> dropped
               market(id=1, prices=[0.02, 0.98]),
               market(id=2, prices=[0.30, 0.70])]
    ids = [m.id for m in markets_for_persona({"id": "still_has_value"}, markets)]
    assert "0" not in ids and ids[0] == "1"  # lowest min-price first, no zero market
