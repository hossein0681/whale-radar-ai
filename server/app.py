import os
import sqlite3
from datetime import datetime, timezone

import requests
from flask import Flask, jsonify, request

app = Flask(__name__)

DB = os.environ.get("DATABASE_PATH", "radar.db")
INITIAL_BALANCE = float(os.environ.get("DEMO_INITIAL_BALANCE", "10000"))
COINGECKO_BASE = "https://api.coingecko.com/api/v3"
COINGECKO_API_KEY = os.environ.get("COINGECKO_API_KEY", "").strip()
FEE_RATE = 0.001
HTTP = requests.Session()

# Dynamic top-market list. Only coins with meaningful market cap and volume are shown.
COINS = {
    "BTCUSDT": "bitcoin", "ETHUSDT": "ethereum", "SOLUSDT": "solana",
    "BNBUSDT": "binancecoin", "XRPUSDT": "ripple", "DOGEUSDT": "dogecoin",
    "ADAUSDT": "cardano", "LINKUSDT": "chainlink"
}
COIN_ROWS = []
COIN_ROWS_AT = 0
COIN_LIST_LOCK = __import__("threading").Lock()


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
            "SELECT * FROM wallets WHERE user_id=?", (user_id,)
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


def cg_get(path, params=None):
    """Call the CoinGecko Demo API using a server-side environment key."""
    if not COINGECKO_API_KEY:
        raise RuntimeError("COINGECKO_API_KEY is not set on the server")

    headers = {
        "accept": "application/json",
        "x-cg-demo-api-key": COINGECKO_API_KEY,
    }
    response = HTTP.get(
        COINGECKO_BASE + path,
        params=params or {},
        headers=headers,
        timeout=20
    )

    if response.status_code == 429:
        raise RuntimeError("CoinGecko rate limit reached; try again shortly")
    response.raise_for_status()
    return response.json()


def refresh_coin_list(force=False):
    """Fetch one ranked market list; cache it to keep requests fast and light."""
    global COIN_ROWS, COIN_ROWS_AT, COINS
    import time
    with COIN_LIST_LOCK:
        if COIN_ROWS and not force and time.time() - COIN_ROWS_AT < 600:
            return COIN_ROWS
        rows = cg_get("/coins/markets", {
            "vs_currency": "usd", "order": "market_cap_desc",
            "per_page": 250, "page": 1, "sparkline": "false",
            "price_change_percentage": "24h"
        })
        # Exclude tiny/illiquid projects. Return up to 200 leading qualified assets.
        qualified = [x for x in rows if
            float(x.get("market_cap") or 0) >= 20_000_000 and
            float(x.get("total_volume") or 0) >= 500_000 and
            x.get("id") and x.get("symbol")]
        qualified = qualified[:200]
        COIN_ROWS = [{
            "id": x["id"], "symbol": str(x["symbol"]).upper(),
            "name": x.get("name") or str(x["symbol"]).upper(),
            "image": x.get("image") or "",
            "price": x.get("current_price"),
            "change_24h": x.get("price_change_percentage_24h"),
            "market_cap": x.get("market_cap"),
            "volume_24h": x.get("total_volume"),
            "market_cap_rank": x.get("market_cap_rank")
        } for x in qualified]
        COINS = {r["symbol"] + "USDT": r["id"] for r in COIN_ROWS}
        COIN_ROWS_AT = time.time()
        return COIN_ROWS


def coin_id(symbol):
    symbol = str(symbol).upper()
    if not COINS:
        refresh_coin_list()
    if symbol not in COINS:
        raise ValueError("Unsupported or unlisted symbol")
    return COINS[symbol]


def ticker_price(symbol):
    """Latest USD price; USD is used as a practical USDT price proxy."""
    cid = coin_id(symbol)
    data = cg_get(
        "/simple/price",
        {"ids": cid, "vs_currencies": "usd"}
    )
    price = data.get(cid, {}).get("usd")
    if price is None:
        raise ValueError("Price not found for " + symbol)
    return float(price)


def klines(symbol, limit=100):
    """
    CoinGecko Demo historical prices.
    One-day range provides fine-grained points; take every third point
    to approximate a 15-minute series. These are price samples, not OHLC candles.
    """
    cid = coin_id(symbol)
    data = cg_get(
        f"/coins/{cid}/market_chart",
        {"vs_currency": "usd", "days": "1"}
    )
    points = data.get("prices", [])
    values = [float(item[1]) for item in points if len(item) >= 2]

    # Sample approximately every 15 minutes from ~5-minute data.
    sampled = values[::3]
    if values and (not sampled or sampled[-1] != values[-1]):
        sampled.append(values[-1])

    if len(sampled) > limit:
        sampled = sampled[-limit:]
    return sampled


def ema(values, period):
    if not values:
        raise ValueError("No price data")
    alpha = 2 / (period + 1)
    result = values[0]
    for value in values[1:]:
        result = alpha * value + (1 - alpha) * result
    return result


def analyze(symbol):
    closes = klines(symbol)

    if len(closes) < 60:
        raise ValueError(
            f"Not enough CoinGecko price samples ({len(closes)}); need at least 60"
        )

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

    macd = ema(closes[-35:], 12) - ema(closes[-35:], 26)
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
    signal = "BUY" if score >= 70 else "SELL" if score <= 30 else "WAIT"

    translations = {
        "BUY": "亘乇乇爻蹖 禺乇蹖丿",
        "SELL": "亘乇乇爻蹖 賮乇賵卮/禺乇賵噩",
        "WAIT": "賮毓賱丕賸 毓丿賲 賵乇賵丿"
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
        "reason": "鬲丨賱蹖賱 鬲賯乇蹖亘蹖 亘乇 丕爻丕爻 賳賲賵賳賴鈥屬囏й� 賯蹖賲鬲貙 乇賵賳丿貙 RSI 賵 MACD",
        "data_source": "CoinGecko",
        "timeframe": "approximately_15m"
    }


@app.get("/health")
def health():
    return jsonify({
        "ok": True,
        "service": "WHALE RADAR AI PRO",
        "version": "2.2",
        "market_data": "CoinGecko",
        "api_key_configured": bool(COINGECKO_API_KEY)
    })


@app.get("/api/coins")
def coins_endpoint():
    try:
        rows = refresh_coin_list()
        return jsonify({"coins": rows, "count": len(rows), "source": "CoinGecko", "updated_at": now()})
    except Exception as e:
        return jsonify({"coins": [], "count": 0, "error": str(e)[:160]}), 503


@app.get("/api/analysis/<symbol>")
def single_analysis(symbol):
    symbol = str(symbol).upper()
    try:
        # Validate against the same trusted, liquid coin list.
        refresh_coin_list()
        result = analyze(symbol)
        row = next((x for x in COIN_ROWS if x["symbol"] + "USDT" == symbol), None)
        if row:
            result["name"] = row["name"]
            result["image"] = row["image"]
        return jsonify(result)
    except Exception as e:
        return jsonify({"error": str(e)[:160], "symbol": symbol}), 503


@app.get("/api/analysis")
def analysis():
    # Backward-compatible lightweight endpoint: only analyze the original eight.
    results, errors = [], []
    for symbol in ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT", "LINKUSDT"]:
        try:
            results.append(analyze(symbol))
        except Exception as e:
            errors.append({"symbol": symbol, "error": str(e)[:160]})
    return jsonify({"signals": results, "errors": errors, "timestamp": now(), "source": "CoinGecko"})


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

    if amount <= 0 or amount > 100000:
        return jsonify({"error": "invalid order"}), 400
    try:
        refresh_coin_list()
        coin_id(symbol)
    except Exception:
        return jsonify({"error": "coin is not in the approved market list"}), 400

    try:
        price = ticker_price(symbol)
    except Exception as e:
        return jsonify({
            "error": "market price unavailable",
            "details": str(e)[:160]
        }), 503

    fee = amount * FEE_RATE
    w = wallet(user_id)
    if amount + fee > w["balance"]:
        return jsonify({"error": "insufficient virtual balance"}), 400

    qty = amount / price

    with db() as c:
        c.execute(
            "UPDATE wallets SET balance=balance-? WHERE user_id=?",
            (amount + fee, user_id)
        )
        c.execute("""
        INSERT INTO positions(user_id,symbol,qty,entry,status,created)
        VALUES(?,?,?,?,?,?)
        """, (user_id, symbol, qty, price, "OPEN", now()))
        c.execute("""
        INSERT INTO trades(user_id,symbol,side,qty,price,fee,pnl,created)
        VALUES(?,?,?,?,?,?,?,?)
        """, (user_id, symbol, "BUY", qty, price, fee, 0, now()))

    return jsonify({
        "ok": True,
        "symbol": symbol,
        "quantity": qty,
        "entry": price,
        "fee": fee,
        "price_currency": "USD"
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
        except Exception as e:
            return jsonify({
                "error": "market price unavailable",
                "details": str(e)[:160]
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
        c.execute(
            "UPDATE positions SET status='CLOSED' WHERE id=?",
            (position_id,)
        )
        c.execute("""
        INSERT INTO trades(user_id,symbol,side,qty,price,fee,pnl,created)
        VALUES(?,?,?,?,?,?,?,?)
        """, (
            user_id, position["symbol"], "SELL",
            qty, price, fee, pnl, now()
        ))

    return jsonify({
        "ok": True,
        "position_id": position_id,
        "sell_price": price,
        "pnl": pnl,
        "fee": fee,
        "price_currency": "USD"
    })


@app.get("/api/trades/<user_id>")
def trade_history(user_id):
    with db() as c:
        rows = c.execute("""
        SELECT * FROM trades
        WHERE user_id=?
        ORDER BY id DESC LIMIT 100
        """, (user_id,)).fetchall()

    return jsonify({"trades": [dict(x) for x in rows]})


# Initialize database on application startup, including Gunicorn.
init()


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "8000"))
    )
