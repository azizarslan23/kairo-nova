"""Risk-managed Paper Trading (virtual balance simulation) & stock signal analyzer for J.A.R.V.I.S.

IMPORTANT: This module intentionally operates ONLY in paper-trading (simulation) mode.
It never executes real-money brokerage orders.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

import httpx

from config import Settings
from core.memory import MemoryStore
from tools.registry import ToolRegistry

logger = logging.getLogger(__name__)


async def fetch_stock_quote(symbol: str) -> dict[str, Any]:
    """Fetch latest price and short-term historical closes via Yahoo Finance public chart API."""
    ticker = symbol.strip().upper()
    if not ticker:
        return {"ok": False, "error": "Hisse sembolü boş olamaz (ör. AAPL, NVDA, THYAO.IS)."}

    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=True, headers=headers) as client:
        resp = await client.get(url, params={"interval": "1d", "range": "3mo"})
        if resp.status_code != 200:
            return {"ok": False, "error": f"Fiyat verisi alınamadı ({resp.status_code}): {ticker}"}
        payload = resp.json()

    result_list = (payload.get("chart") or {}).get("result") or []
    if not result_list:
        return {"ok": False, "error": f"Sembol bulunamadı: {ticker}"}

    data = result_list[0]
    meta = data.get("meta") or {}
    closes_raw = (((data.get("indicators") or {}).get("quote") or [{}])[0]).get("close") or []
    closes = [float(c) for c in closes_raw if c is not None]

    price = meta.get("regularMarketPrice")
    if price is None and closes:
        price = closes[-1]
    if price is None:
        return {"ok": False, "error": f"Güncel fiyat okunamadı: {ticker}"}

    prev_close = meta.get("chartPreviousClose") or (closes[-2] if len(closes) >= 2 else price)
    change_pct = ((float(price) - float(prev_close)) / float(prev_close) * 100.0) if prev_close else 0.0

    # Simple educational technical indicators (SMA10, SMA30, RSI14)
    sma10 = round(sum(closes[-10:]) / len(closes[-10:]), 4) if len(closes) >= 10 else None
    sma30 = round(sum(closes[-30:]) / len(closes[-30:]), 4) if len(closes) >= 30 else None
    rsi14 = _compute_rsi(closes, 14) if len(closes) >= 15 else None

    signal = "izle"
    if sma10 is not None and sma30 is not None and rsi14 is not None:
        if sma10 > sma30 and rsi14 < 70:
            signal = "pozitif_momentum"
        elif sma10 < sma30 or rsi14 > 75:
            signal = "dikkat_veya_satis_baskisi"

    return {
        "ok": True,
        "symbol": ticker,
        "currency": meta.get("currency", "USD"),
        "price": round(float(price), 4),
        "change_percent": round(change_pct, 2),
        "sma10": sma10,
        "sma30": sma30,
        "rsi14": rsi14,
        "signal": signal,
        "note": "Bu veriler yalnızca simülasyon ve bilgi amaçlıdır; yatırım tavsiyesi değildir.",
    }


def _compute_rsi(closes: list[float], period: int = 14) -> float | None:
    if len(closes) <= period:
        return None
    gains: list[float] = []
    losses: list[float] = []
    for i in range(-period, 0):
        diff = closes[i] - closes[i - 1]
        if diff >= 0:
            gains.append(diff)
            losses.append(0.0)
        else:
            gains.append(0.0)
            losses.append(abs(diff))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 2)


class PaperTradingStore:
    """SQLite-backed virtual portfolio with explicit position-size and stop-loss rules."""

    def __init__(self, memory: MemoryStore, default_balance: float = 10000.0) -> None:
        self.memory = memory
        self.default_balance = float(default_balance)
        self._init_schema()

    def _init_schema(self) -> None:
        with self.memory._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS paper_account (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    cash_balance REAL NOT NULL,
                    initial_balance REAL NOT NULL,
                    currency TEXT NOT NULL DEFAULT 'USD',
                    max_position_pct REAL NOT NULL DEFAULT 25.0,
                    stop_loss_pct REAL NOT NULL DEFAULT 8.0,
                    take_profit_pct REAL NOT NULL DEFAULT 15.0,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS paper_positions (
                    symbol TEXT PRIMARY KEY,
                    quantity REAL NOT NULL,
                    avg_cost REAL NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS paper_trades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL, -- 'BUY' | 'SELL'
                    quantity REAL NOT NULL,
                    price REAL NOT NULL,
                    total_amount REAL NOT NULL,
                    reason TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )
            row = conn.execute("SELECT id FROM paper_account WHERE id = 1").fetchone()
            if not row:
                now = datetime.now().isoformat(timespec="seconds")
                conn.execute(
                    """
                    INSERT INTO paper_account
                        (id, cash_balance, initial_balance, currency, max_position_pct, stop_loss_pct, take_profit_pct, updated_at)
                    VALUES (1, ?, ?, 'USD', 25.0, 8.0, 15.0, ?)
                    """,
                    (self.default_balance, self.default_balance, now),
                )

    def get_account(self) -> dict[str, Any]:
        with self.memory._connect() as conn:
            row = conn.execute("SELECT * FROM paper_account WHERE id = 1").fetchone()
        return dict(row)

    def reset_account(
        self,
        initial_balance: float = 10000.0,
        currency: str = "USD",
        max_position_pct: float = 25.0,
        stop_loss_pct: float = 8.0,
        take_profit_pct: float = 15.0,
    ) -> dict[str, Any]:
        bal = max(100.0, float(initial_balance))
        now = datetime.now().isoformat(timespec="seconds")
        with self.memory._connect() as conn:
            conn.execute("DELETE FROM paper_positions")
            conn.execute("DELETE FROM paper_trades")
            conn.execute(
                """
                UPDATE paper_account
                SET cash_balance = ?, initial_balance = ?, currency = ?,
                    max_position_pct = ?, stop_loss_pct = ?, take_profit_pct = ?, updated_at = ?
                WHERE id = 1
                """,
                (
                    bal,
                    bal,
                    currency.strip().upper() or "USD",
                    max(5.0, min(float(max_position_pct), 100.0)),
                    max(1.0, min(float(stop_loss_pct), 50.0)),
                    max(2.0, min(float(take_profit_pct), 200.0)),
                    now,
                ),
            )
        return self.get_account()

    def list_positions(self) -> list[dict[str, Any]]:
        with self.memory._connect() as conn:
            rows = conn.execute("SELECT * FROM paper_positions ORDER BY symbol ASC").fetchall()
        return [dict(r) for r in rows]

    def list_trades(self, limit: int = 20) -> list[dict[str, Any]]:
        with self.memory._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM paper_trades ORDER BY id DESC LIMIT ?",
                (max(1, min(limit, 100)),),
            ).fetchall()
        return [dict(r) for r in rows]

    def buy(self, symbol: str, quantity: float, price: float, reason: str = "") -> dict[str, Any]:
        ticker = symbol.strip().upper()
        qty = float(quantity)
        px = float(price)
        if qty <= 0 or px <= 0:
            return {"ok": False, "error": "Adet ve fiyat sıfırdan büyük olmalıdır."}

        total = round(qty * px, 4)
        acct = self.get_account()
        if total > float(acct["cash_balance"]):
            return {
                "ok": False,
                "error": f"Yetersiz sanal bakiye! Gerekli: {total:.2f}, Mevcut nakit: {acct['cash_balance']:.2f} {acct['currency']}",
            }

        # Enforce max single-position risk limit
        positions = self.list_positions()
        existing_val = sum(float(p["quantity"]) * float(p["avg_cost"]) for p in positions)
        total_equity = float(acct["cash_balance"]) + existing_val
        cur_pos = next((p for p in positions if p["symbol"] == ticker), None)
        new_pos_val = total + (float(cur_pos["quantity"]) * float(cur_pos["avg_cost"]) if cur_pos else 0.0)
        max_allowed = total_equity * (float(acct["max_position_pct"]) / 100.0)
        if new_pos_val > max_allowed + 0.01:
            return {
                "ok": False,
                "error": (
                    f"Risk kuralı engelledi: Tek hisse limiti %{acct['max_position_pct']:.0f} "
                    f"({max_allowed:.2f} {acct['currency']}). Bu alımla {new_pos_val:.2f} olur."
                ),
            }

        now = datetime.now().isoformat(timespec="seconds")
        with self.memory._connect() as conn:
            new_cash = round(float(acct["cash_balance"]) - total, 4)
            conn.execute("UPDATE paper_account SET cash_balance = ?, updated_at = ? WHERE id = 1", (new_cash, now))
            if cur_pos:
                old_qty = float(cur_pos["quantity"])
                old_cost = float(cur_pos["avg_cost"])
                new_qty = old_qty + qty
                new_avg = ((old_qty * old_cost) + total) / new_qty
                conn.execute(
                    "UPDATE paper_positions SET quantity = ?, avg_cost = ?, updated_at = ? WHERE symbol = ?",
                    (new_qty, round(new_avg, 4), now, ticker),
                )
            else:
                conn.execute(
                    "INSERT INTO paper_positions (symbol, quantity, avg_cost, updated_at) VALUES (?, ?, ?, ?)",
                    (ticker, qty, round(px, 4), now),
                )
            conn.execute(
                "INSERT INTO paper_trades (symbol, side, quantity, price, total_amount, reason, created_at) VALUES (?, 'BUY', ?, ?, ?, ?, ?)",
                (ticker, qty, round(px, 4), total, reason.strip(), now),
            )

        return {
            "ok": True,
            "mode": "paper_simulation",
            "side": "BUY",
            "symbol": ticker,
            "quantity": qty,
            "price": round(px, 4),
            "total": total,
            "cash_balance": new_cash,
            "currency": acct["currency"],
        }

    def sell(self, symbol: str, quantity: float, price: float, reason: str = "") -> dict[str, Any]:
        ticker = symbol.strip().upper()
        qty = float(quantity)
        px = float(price)
        if qty <= 0 or px <= 0:
            return {"ok": False, "error": "Adet ve fiyat sıfırdan büyük olmalıdır."}

        positions = self.list_positions()
        cur_pos = next((p for p in positions if p["symbol"] == ticker), None)
        if not cur_pos or float(cur_pos["quantity"]) < qty:
            held = float(cur_pos["quantity"]) if cur_pos else 0.0
            return {"ok": False, "error": f"Yetersiz pozisyon ({ticker}): elde {held} adet var."}

        acct = self.get_account()
        total = round(qty * px, 4)
        realized_pnl = round((px - float(cur_pos["avg_cost"])) * qty, 4)
        now = datetime.now().isoformat(timespec="seconds")

        with self.memory._connect() as conn:
            new_cash = round(float(acct["cash_balance"]) + total, 4)
            conn.execute("UPDATE paper_account SET cash_balance = ?, updated_at = ? WHERE id = 1", (new_cash, now))
            rem_qty = round(float(cur_pos["quantity"]) - qty, 6)
            if rem_qty <= 0:
                conn.execute("DELETE FROM paper_positions WHERE symbol = ?", (ticker,))
            else:
                conn.execute(
                    "UPDATE paper_positions SET quantity = ?, updated_at = ? WHERE symbol = ?",
                    (rem_qty, now, ticker),
                )
            conn.execute(
                "INSERT INTO paper_trades (symbol, side, quantity, price, total_amount, reason, created_at) VALUES (?, 'SELL', ?, ?, ?, ?, ?)",
                (ticker, qty, round(px, 4), total, reason.strip(), now),
            )

        return {
            "ok": True,
            "mode": "paper_simulation",
            "side": "SELL",
            "symbol": ticker,
            "quantity": qty,
            "price": round(px, 4),
            "total": total,
            "realized_pnl": realized_pnl,
            "cash_balance": new_cash,
            "currency": acct["currency"],
        }


def register_trading_tools(registry: ToolRegistry, settings: Settings, memory: MemoryStore) -> PaperTradingStore:
    """Register strictly simulation-only (paper trading) stock tools with risk limits."""
    store = PaperTradingStore(memory=memory)

    async def get_stock_quote(symbol: str) -> dict[str, Any]:
        return await fetch_stock_quote(symbol)

    def reset_paper_portfolio(
        initial_balance: float = 10000.0,
        currency: str = "USD",
        max_position_pct: float = 25.0,
        stop_loss_pct: float = 8.0,
        take_profit_pct: float = 15.0,
    ) -> dict[str, Any]:
        acct = store.reset_account(initial_balance, currency, max_position_pct, stop_loss_pct, take_profit_pct)
        return {"ok": True, "mode": "paper_simulation", "account": acct}

    def get_paper_portfolio() -> dict[str, Any]:
        acct = store.get_account()
        positions = store.list_positions()
        trades = store.list_trades(limit=10)
        invested_cost = round(sum(float(p["quantity"]) * float(p["avg_cost"]) for p in positions), 2)
        return {
            "ok": True,
            "mode": "paper_simulation",
            "account": acct,
            "invested_cost": invested_cost,
            "estimated_total_at_cost": round(float(acct["cash_balance"]) + invested_cost, 2),
            "positions": positions,
            "recent_trades": trades,
            "disclaimer": "Yalnızca sanal bakiye (paper trading) simülasyonudur; gerçek para kullanılmaz ve yatırım tavsiyesi değildir.",
        }

    async def paper_trade_buy(symbol: str, quantity: float, reason: str = "") -> dict[str, Any]:
        quote = await fetch_stock_quote(symbol)
        if not quote.get("ok"):
            return quote
        return store.buy(symbol=symbol, quantity=quantity, price=quote["price"], reason=reason or quote.get("signal", ""))

    async def paper_trade_sell(symbol: str, quantity: float, reason: str = "") -> dict[str, Any]:
        quote = await fetch_stock_quote(symbol)
        if not quote.get("ok"):
            return quote
        return store.sell(symbol=symbol, quantity=quantity, price=quote["price"], reason=reason or quote.get("signal", ""))

    registry.register(
        name="get_stock_quote",
        description="Canlı hisse fiyatı ve temel teknik göstergeleri (SMA10, SMA30, RSI14) getirir. Örnek: AAPL, NVDA, THYAO.IS.",
        parameters={"type": "object", "properties": {"symbol": {"type": "string"}}, "required": ["symbol"]},
        handler=get_stock_quote,
    )
    registry.register(
        name="reset_paper_portfolio",
        description="Sanal bakiye (paper trading) hesabını ve risk kurallarını başlatır/sıfırlar. Gerçek para kullanılmaz.",
        parameters={
            "type": "object",
            "properties": {
                "initial_balance": {"type": "number", "default": 10000.0},
                "currency": {"type": "string", "default": "USD"},
                "max_position_pct": {"type": "number", "default": 25.0},
                "stop_loss_pct": {"type": "number", "default": 8.0},
                "take_profit_pct": {"type": "number", "default": 15.0},
            },
        },
        handler=reset_paper_portfolio,
    )
    registry.register(
        name="get_paper_portfolio",
        description="Sanal yatırım portföyünü, nakit bakiyeyi, açık pozisyonları ve son işlem geçmişini gösterir.",
        parameters={"type": "object", "properties": {}},
        handler=get_paper_portfolio,
    )
    registry.register(
        name="paper_trade_buy",
        description="Canlı fiyattan SANAL (paper trading) hisse alımı yapar; risk limiti (%25) uygulanır.",
        parameters={
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "quantity": {"type": "number"},
                "reason": {"type": "string", "default": ""},
            },
            "required": ["symbol", "quantity"],
        },
        handler=paper_trade_buy,
    )
    registry.register(
        name="paper_trade_sell",
        description="Canlı fiyattan SANAL (paper trading) hisse satışı yapar ve gerçekleşen kâr/zararı kaydeder.",
        parameters={
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "quantity": {"type": "number"},
                "reason": {"type": "string", "default": ""},
            },
            "required": ["symbol", "quantity"],
        },
        handler=paper_trade_sell,
    )

    return store
