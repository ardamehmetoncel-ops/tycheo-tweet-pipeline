"""Shared test fixtures."""
from __future__ import annotations

import pytest

from src.ingestion.polymarket import Market


def _make_market(id="1", question="Q", prices=(0.5, 0.5), outcomes=("Yes", "No"),
                 volume_24h=0.0, movement=None, token="tok"):
    m = Market(
        id=str(id), question=question, slug="s", condition_id="c",
        outcomes=list(outcomes), prices=list(prices), clob_token_ids=[token],
        volume_24h=volume_24h, liquidity=0.0, last_trade_price=prices[0],
        end_date=None, enable_order_book=True,
    )
    if movement is not None:
        m.movement = movement
    return m


@pytest.fixture
def market():
    """Factory: market(id=.., prices=.., volume_24h=.., movement=.., token=..)."""
    return _make_market
