"""Unit tests for J.A.R.V.I.S. paper-trading simulation module."""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.memory import MemoryStore
from core.safety import assess_tool_risk
from tools.trading_tools import PaperTradingStore, _compute_rsi


def test_paper_trading_buy_sell_and_risk_guardrails(tmp_path: Path) -> None:
    memory = MemoryStore(tmp_path / "trade.db")
    store = PaperTradingStore(memory=memory, default_balance=10000.0)

    # Risk limit: max 25% ($2,500) in a single stock
    blocked = store.buy("AAPL", quantity=20, price=200.0, reason="over_limit")
    assert blocked["ok"] is False
    assert "Risk kuralı" in blocked["error"]

    # Valid buy: $2,000 (20%)
    bought = store.buy("AAPL", quantity=10, price=200.0, reason="momentum")
    assert bought["ok"] is True
    assert bought["cash_balance"] == 8000.0

    # Sell half at $220 -> realized PnL +$100
    sold = store.sell("AAPL", quantity=5, price=220.0, reason="take_partial_profit")
    assert sold["ok"] is True
    assert sold["realized_pnl"] == 100.0
    assert sold["cash_balance"] == 9100.0

    positions = store.list_positions()
    assert len(positions) == 1
    assert positions[0]["quantity"] == 5

    trades = store.list_trades()
    assert len(trades) == 2

    # Safety check
    assert assess_tool_risk("reset_paper_portfolio", {"initial_balance": 5000}).requires_approval is True
    assert assess_tool_risk("get_paper_portfolio", {}).requires_approval is False


def test_rsi_calculation() -> None:
    rising = [100 + i for i in range(20)]
    assert _compute_rsi(rising, 14) == 100.0
    flat = [100.0] * 20
    assert _compute_rsi(flat, 14) == 100.0
