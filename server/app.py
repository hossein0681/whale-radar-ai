
import os
import sqlite3
from datetime import datetime, timezone

import requests
from flask import Flask, jsonify, request

app = Flask(__name__)

DB = os.environ.get("DATABASE_PATH", "radar.db")
INITIAL_BALANCE = float(os.environ.get("DEMO_INITIAL_BALANCE", "10000"))
BINANCE_BASE = os.environ.get(
    "BINANCE_BASE", "https://api.binance.com"
)
FEE_RATE = 0.001


def now():
    return datetime.now(timezone.utc).isoformat()


def db():
    c = sqlite3.connect(DB, timeout=20)
    c.row_factory = sqlite3.Row
    return c


def init():
    with db() as c:
        c.execute("""
        CREATE TABLE IF NOT EXISTS wallets(
            user_id TEXT PRIMARY KEY,
            balance REAL NOT NULL,
            initial_balance REAL NOT NULL
        )
        """)
        c.execute("""
        CREATE TABLE IF NOT EXISTS positions(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT,
            symbol TEXT,
            qty REAL,
            entry REAL,
            status TEXT,
            created TEXT
        )
        """)
        c.execute("""
        CREATE TABLE IF NOT EXISTS trades(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT,
            symbol TEXT,
            side TEXT,
            qty REAL,
            price REAL,
            fee REAL,
            pnl REAL,
            created TEXT
        )
        """)


def wallet(user_id):
    with db() as c:
        row = c.execute(
            "SELECT * FROM wallets WHERE user_id=?",
            (user_id,)
        ).fetchone()

        if row:
            return dict(row)

        c.execute(
            "INSERT INTO wallets VALUES(?,?,?)",
            (user_id, INITIAL_BALANCE, INITIAL_BALANCE)
        )

        return {
            "user_id": user_id,
            "balance": INITIAL_BALANCE,
            "initial_balance": INITIAL_BALANCE
        }


def ticker_price(symbol):
    r = requests.get(
        BINANCE_BASE + "/api/v3/ticker/price",
        params={"symbol": symbol},
        timeout=15
    )
    r.raise_for_status()
    return float(r.json()["price"])


def klines(symbol, limit=100):
    r = requests.get(
        BINANCE_BASE + "/api/v3/klines",
        params={
            "symbol": symbol,
            "interval": "15m",
            "limit": limit
        },
        timeout=15
    )
    r.raise_for_status()
    return r.json()


def ema(values, period):
    alpha = 2 / (period + 1)
    result = values[0]

    for value in values[1:]:
        result = alpha * value + (1 - alpha) * result

    return result


def analyze(symbol):
    rows = klines(symbol)

    closes = [float(x[4]) for x in rows]

    if len(closes) < 60:
        raise ValueError("Not enough market data")

    gains = []
    losses = []

    for a, b in zip(closes[-15:-1], closes[-14:]):
        change = b - a
        gains.append(max(change, 0))
        losses.append(max(-change, 0))

    avg_gain = sum(gains) / 14
    avg_loss = sum(losses) / 14

    if avg_loss == 0:
        rsi = 100 if avg_gain else 50
    else:
        rsi = 100 - (100 / (1 + avg_gain / avg_loss))

    e20 = ema(closes[-40:], 20)
    e50 = ema(closes[-60:], 50)

    macd = (
        ema(closes[-35:], 12)
        - ema(closes[-35:], 26)
    )

    price = closes[-1]

    score = 50

    if price > e20 > e50:
        score += 20
    elif price < e20 < e50:
        score -= 20

    if rsi < 35:
        score += 15
    elif rsi > 70:
        score -= 15

    if macd > 0:
        score += 10
    else:
        score -= 10

    score = max(0, min(100, score))

    signal = (
        "BUY" if score >= 70
        else "SELL" if score <= 30
        else "WAIT"
    )

    translations = {
        "BUY": "بررسی خرید",
        "SELL": "بررسی فروش/خروج",
        "WAIT": "فعلاً عدم ورود"
    }

    return {
        "symbol": symbol,
        "price": price,
        "rsi": round(rsi, 2),
        "ema20": round(e20, 8),
        "ema50": round(e50, 8),
        "macd": round(macd, 8),
        "score": score,
        "signal": signal,
        "signal_fa": translations[signal],
        "reason": "تحلیل بر اساس روند، RSI و MACD"
    }


@app.get("/health")
def health():
    return jsonify({
        "ok": True,
        "service": "WHALE RADAR AI PRO",
        "version": "2.1"
    })


@app.get("/api/analysis")
def analysis():
    symbols = [
        "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT",
        "XRPUSDT", "DOGEUSDT", "ADAUSDT", "LINKUSDT"
    ]

    results = []
    errors = []

    for symbol in symbols:
        try:
            results.append(analyze(symbol))
        except Exception as e:
            errors.append({
                "symbol": symbol,
                "error": str(e)[:160]
            })

    return jsonify({
        "signals": results,
        "errors": errors,
        "timestamp": now()
    })


@app.get("/api/wallet/<user_id>")
def get_wallet(user_id):
    w = wallet(user_id)

    with db() as c:
        positions = c.execute(
            "SELECT * FROM positions WHERE user_id=? AND status='OPEN'",
            (user_id,)
        ).fetchall()

    return jsonify({
        **w,
        "open_positions": [dict(x) for x in positions]
    })


@app.get("/api/wallet/demo")
def demo_wallet():
    return get_wallet("demo")


@app.post("/api/paper/buy")
def paper_buy():
    data = request.get_json(silent=True) or {}

    user_id = str(data.get("user_id", "demo"))
    symbol = str(data.get("symbol", "")).upper()

    try:
        amount = float(data.get("quote_amount", 0))
    except (TypeError, ValueError):
        return jsonify({"error": "invalid amount"}), 400

    if (
        not symbol.endswith("USDT")
        or len(symbol) > 20
        or amount <= 0
        or amount > 100000
    ):
        return jsonify({"error": "invalid order"}), 400

    try:
        price = ticker_price(symbol)
    except Exception as e:
        return jsonify({"error": "market price unavailable"}), 503

    fee = amount * FEE_RATE
    w = wallet(user_id)

    if amount + fee > w["balance"]:
        return jsonify({
            "error": "insufficient virtual balance"
        }), 400

    qty = amount / price

    with db() as c:
        c.execute(
            "UPDATE wallets SET balance=balance-? WHERE user_id=?",
            (amount + fee, user_id)
        )

        c.execute("""
        INSERT INTO positions(
            user_id,symbol,qty,entry,status,created
        ) VALUES(?,?,?,?,?,?)
        """, (
            user_id, symbol, qty, price, "OPEN", now()
        ))

        c.execute("""
        INSERT INTO trades(
            user_id,symbol,side,qty,price,fee,pnl,created
        ) VALUES(?,?,?,?,?,?,?,?)
        """, (
            user_id, symbol, "BUY", qty,
            price, fee, 0, now()
        ))

    return jsonify({
        "ok": True,
        "symbol": symbol,
        "quantity": qty,
        "entry": price,
        "fee": fee
    })


@app.post("/api/paper/sell")
def paper_sell():
    data = request.get_json(silent=True) or {}

    user_id = str(data.get("user_id", "demo"))

    try:
        position_id = int(data.get("position_id", 0))
    except (TypeError, ValueError):
        return jsonify({"error": "invalid position"}), 400

    with db() as c:
        position = c.execute("""
        SELECT * FROM positions
        WHERE id=? AND user_id=? AND status='OPEN'
        """, (position_id, user_id)).fetchone()

        if not position:
            return jsonify({"error": "position not found"}), 404

        try:
            price = ticker_price(position["symbol"])
        except Exception:
            return jsonify({
                "error": "market price unavailable"
            }), 503

        qty = position["qty"]
        entry = position["entry"]
        gross = qty * price
        fee = gross * FEE_RATE
        pnl = gross - fee - qty * entry

        c.execute(
            "UPDATE wallets SET balance=balance+? WHERE user_id=?",
            (gross - fee, user_id)
        )

        c.execute("""
        UPDATE positions SET status='CLOSED'
        WHERE id=?
        """, (position_id,))

        c.execute("""
        INSERT INTO trades(
            user_id,symbol,side,qty,price,fee,pnl,created
        ) VALUES(?,?,?,?,?,?,?,?)
        """, (
            user_id, position["symbol"], "SELL",
            qty, price, fee, pnl, now()
        ))

    return jsonify({
        "ok": True,
        "position_id": position_id,
        "sell_price": price,
        "pnl": pnl,
        "fee": fee
    })


@app.get("/api/trades/<user_id>")
def trade_history(user_id):
    with db() as c:
        rows = c.execute("""
        SELECT * FROM trades
        WHERE user_id=?
        ORDER BY id DESC LIMIT 100
        """, (user_id,)).fetchall()

    return jsonify({
        "trades": [dict(x) for x in rows]
    })


# Initialize database on application startup,
# including Gunicorn deployment.
init()


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "8000"))
    )
