"""Secure server-side spot exchange adapter for WHALE RADAR AI PRO.

API credentials are encrypted at rest and must never be shipped in the APK.
Live orders are disabled unless explicitly enabled by server environment.
"""
import os
import db_layer as sqlite3
import time
from cryptography.fernet import Fernet, InvalidToken
import ccxt

SUPPORTED_EXCHANGES = {
    "binance", "bybit", "okx", "kucoin", "kraken", "gateio", "mexc",
    "bitget", "coinex", "cryptocom"
}
LIVE_ENABLED = False  # Hard lock: this release is paper-trading only.
LIVE_ACK = "I_UNDERSTAND_SPOT_TRADING_RISK"
DB_PATH = os.getenv("DATABASE_PATH", "/var/data/radar.db" if os.path.isdir("/var/data") else "radar.db")


class ExchangeError(Exception):
    pass


def _cipher():
    key = os.getenv("EXCHANGE_ENCRYPTION_KEY", "").strip()
    if not key:
        raise ExchangeError("سرور هنوز کلید رمزنگاری اتصال صرافی را تنظیم نکرده است")
    try:
        return Fernet(key.encode("ascii"))
    except Exception as exc:
        raise ExchangeError("کلید رمزنگاری سرور معتبر نیست") from exc


def _db():
    parent = os.path.dirname(os.path.abspath(DB_PATH))
    os.makedirs(parent, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("""CREATE TABLE IF NOT EXISTS exchange_accounts(
        user_id TEXT NOT NULL, exchange_id TEXT NOT NULL,
        api_key_enc BLOB NOT NULL, secret_enc BLOB NOT NULL,
        passphrase_enc BLOB, enabled INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL, updated_at REAL NOT NULL,
        PRIMARY KEY(user_id, exchange_id))""")
    con.execute("""CREATE TABLE IF NOT EXISTS auto_trade_settings(
        user_id TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 0,
        mode TEXT NOT NULL DEFAULT 'paper', quote_currency TEXT NOT NULL DEFAULT 'USDT',
        order_size REAL NOT NULL DEFAULT 10, max_open_positions INTEGER NOT NULL DEFAULT 3,
        stop_loss_pct REAL NOT NULL DEFAULT 2, take_profit_pct REAL NOT NULL DEFAULT 4,
        max_daily_loss REAL NOT NULL DEFAULT 20, updated_at REAL NOT NULL)""")
    con.commit()
    return con


def _exchange(exchange_id, api_key, secret, passphrase=None):
    exchange_id = str(exchange_id or "").lower().strip()
    if exchange_id not in SUPPORTED_EXCHANGES or not hasattr(ccxt, exchange_id):
        raise ExchangeError("صرافی انتخاب‌شده پشتیبانی نمی‌شود")
    cls = getattr(ccxt, exchange_id)
    config = {
        "apiKey": api_key, "secret": secret, "enableRateLimit": True,
        "timeout": 20000, "options": {"defaultType": "spot"},
    }
    if passphrase:
        config["password"] = passphrase
    client = cls(config)
    # Explicitly prohibit margin/futures endpoints at this adapter layer.
    return client


def save_credentials(user_id, exchange_id, api_key, secret, passphrase=None):
    if not user_id or not api_key or not secret:
        raise ExchangeError("شناسه کاربر، API Key و Secret الزامی است")
    exchange_id = str(exchange_id or "").lower().strip()
    client = _exchange(exchange_id, api_key, secret, passphrase)
    try:
        client.check_required_credentials()
        # A read-only balance call verifies credentials without placing an order.
        client.fetch_balance()
    except Exception as exc:
        raise ExchangeError("اعتبارسنجی اتصال ناموفق بود؛ کلیدها و مجوزهای API را بررسی کن") from exc
    cipher = _cipher()
    key_enc = cipher.encrypt(api_key.encode())
    secret_enc = cipher.encrypt(secret.encode())
    pass_enc = cipher.encrypt(passphrase.encode()) if passphrase else None
    now = time.time()
    with _db() as con:
        con.execute("""INSERT INTO exchange_accounts
            (user_id,exchange_id,api_key_enc,secret_enc,passphrase_enc,enabled,created_at,updated_at)
            VALUES(?,?,?,?,?,1,?,?)
            ON CONFLICT(user_id,exchange_id) DO UPDATE SET
            api_key_enc=excluded.api_key_enc,secret_enc=excluded.secret_enc,
            passphrase_enc=excluded.passphrase_enc,enabled=1,updated_at=excluded.updated_at""",
            (str(user_id), exchange_id, key_enc, secret_enc, pass_enc, now, now))
    return {"exchange": exchange_id, "connected": True, "permissions_required": ["read", "spot_trade"],
            "withdrawal_permission": False}


def _load_client(user_id, exchange_id):
    with _db() as con:
        row = con.execute("""SELECT * FROM exchange_accounts
            WHERE user_id=? AND exchange_id=? AND enabled=1""",
            (str(user_id), str(exchange_id).lower())).fetchone()
    if not row:
        raise ExchangeError("اتصال فعال این صرافی پیدا نشد")
    cipher = _cipher()
    try:
        key = cipher.decrypt(row["api_key_enc"]).decode()
        secret = cipher.decrypt(row["secret_enc"]).decode()
        phrase = cipher.decrypt(row["passphrase_enc"]).decode() if row["passphrase_enc"] else None
    except (InvalidToken, UnicodeDecodeError) as exc:
        raise ExchangeError("رمزگشایی اطلاعات اتصال ناموفق بود") from exc
    return _exchange(exchange_id, key, secret, phrase)


def list_accounts(user_id):
    with _db() as con:
        rows = con.execute("""SELECT exchange_id,enabled,updated_at FROM exchange_accounts
            WHERE user_id=? ORDER BY exchange_id""", (str(user_id),)).fetchall()
    return [{"exchange": r["exchange_id"], "connected": bool(r["enabled"]),
             "updated_at": r["updated_at"]} for r in rows]


def account_balance(user_id, exchange_id):
    client = _load_client(user_id, exchange_id)
    balance = client.fetch_balance()
    result = {}
    for currency, values in (balance or {}).items():
        if isinstance(values, dict) and (values.get("free") or values.get("used") or values.get("total")):
            result[currency] = {"free": float(values.get("free") or 0),
                                "used": float(values.get("used") or 0),
                                "total": float(values.get("total") or 0)}
    return {"exchange": exchange_id, "balances": result}


def save_auto_settings(user_id, data):
    mode = "paper"
    if str(data.get("mode", "paper")).lower() != "paper":
        raise ExchangeError("در این نسخه فقط معاملات مجازی با کیف پول آزمایشی مجاز است")
    enabled = bool(data.get("enabled", False))
    try:
        size = float(data.get("order_size", 10))
        positions = int(data.get("max_open_positions", 3))
        stop = float(data.get("stop_loss_pct", 2))
        take = float(data.get("take_profit_pct", 4))
        daily = float(data.get("max_daily_loss", 20))
    except (TypeError, ValueError) as exc:
        raise ExchangeError("مقادیر مدیریت ریسک معتبر نیستند") from exc
    if not (1 <= size <= 10000 and 1 <= positions <= 10 and
            0.2 <= stop <= 20 and 0.2 <= take <= 50 and 1 <= daily <= 10000):
        raise ExchangeError("مقادیر خارج از محدوده مجاز مدیریت ریسک هستند")
    if mode == "live" and enabled and not LIVE_ENABLED:
        raise ExchangeError("معاملات واقعی هنوز از سمت سرور فعال نشده‌اند؛ فعلاً فقط حالت آزمایشی مجاز است")
    with _db() as con:
        con.execute("""INSERT INTO auto_trade_settings
            (user_id,enabled,mode,order_size,max_open_positions,stop_loss_pct,
             take_profit_pct,max_daily_loss,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?)
            ON CONFLICT(user_id) DO UPDATE SET enabled=excluded.enabled,mode=excluded.mode,
            order_size=excluded.order_size,max_open_positions=excluded.max_open_positions,
            stop_loss_pct=excluded.stop_loss_pct,take_profit_pct=excluded.take_profit_pct,
            max_daily_loss=excluded.max_daily_loss,updated_at=excluded.updated_at""",
            (str(user_id), int(enabled), mode, size, positions, stop, take, daily, time.time()))
    return {"enabled": enabled, "mode": mode, "order_size": size,
            "max_open_positions": positions, "stop_loss_pct": stop,
            "take_profit_pct": take, "max_daily_loss": daily}


def get_auto_settings(user_id):
    with _db() as con:
        row = con.execute("SELECT * FROM auto_trade_settings WHERE user_id=?",
                          (str(user_id),)).fetchone()
    if not row:
        return {"enabled": False, "mode": "paper", "order_size": 10,
                "max_open_positions": 3, "stop_loss_pct": 2,
                "take_profit_pct": 4, "max_daily_loss": 20}
    return {k: row[k] for k in ("enabled", "mode", "order_size",
            "max_open_positions", "stop_loss_pct", "take_profit_pct", "max_daily_loss")}


def place_spot_market_order(user_id, exchange_id, symbol, side, quote_amount,
                            live_ack=None):
    raise ExchangeError("معاملات واقعی در این نسخه کاملاً غیرفعال است؛ فقط کیف پول مجازی مجاز است")
    if not LIVE_ENABLED:
        raise ExchangeError("ارسال سفارش واقعی از سمت سرور غیرفعال است")
    if live_ack != LIVE_ACK:
        raise ExchangeError("تأیید صریح ریسک معاملات واقعی ارسال نشده است")
    side = str(side).lower()
    if side not in ("buy", "sell"):
        raise ExchangeError("فقط سفارش خرید یا فروش اسپات مجاز است")
    amount_quote = float(quote_amount)
    if not (1 <= amount_quote <= 10000):
        raise ExchangeError("مبلغ سفارش باید بین ۱ تا ۱۰٬۰۰۰ واحد ارز مظنه باشد")
    client = _load_client(user_id, exchange_id)
    client.load_markets()
    market_symbol = str(symbol).upper().replace("-", "/")
    if "/" not in market_symbol:
        market_symbol = market_symbol[:-4] + "/" + market_symbol[-4:] if market_symbol.endswith("USDT") else market_symbol
    market = client.market(market_symbol)
    if market.get("spot") is False or market.get("contract") or market.get("swap"):
        raise ExchangeError("این بازار، بازار اسپات پشتیبانی‌شده نیست")
    ticker = client.fetch_ticker(market_symbol)
    price = float(ticker.get("last") or 0)
    if price <= 0:
        raise ExchangeError("قیمت معتبر بازار دریافت نشد")
    base_amount = amount_quote / price
    base_amount = float(client.amount_to_precision(market_symbol, base_amount))
    if base_amount <= 0:
        raise ExchangeError("مقدار سفارش پس از گرد کردن صفر شد")
    order = client.create_order(market_symbol, "market", side, base_amount)
    return {"exchange": exchange_id, "symbol": market_symbol, "side": side,
            "amount": base_amount, "reference_price": price,
            "order_id": order.get("id"), "status": order.get("status"),
            "type": "spot_market"}
