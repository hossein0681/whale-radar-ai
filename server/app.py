import os, sqlite3, time, math
from datetime import datetime, timezone
from flask import Flask, jsonify, request
import requests

app=Flask(__name__)
DB=os.environ.get("DATABASE_PATH","radar.db")
INITIAL_BALANCE=float(os.environ.get("DEMO_INITIAL_BALANCE","10000"))
BINANCE_BASE=os.environ.get("BINANCE_BASE","https://api.binance.com")

def db():
    c=sqlite3.connect(DB); c.row_factory=sqlite3.Row; return c

def init():
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS wallets(
          user_id TEXT PRIMARY KEY, balance REAL NOT NULL, initial_balance REAL NOT NULL)""")
        c.execute("""CREATE TABLE IF NOT EXISTS positions(
          id INTEGER PRIMARY KEY AUTOINCREMENT,user_id TEXT,symbol TEXT,qty REAL,entry REAL,
          status TEXT,created TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS trades(
          id INTEGER PRIMARY KEY AUTOINCREMENT,user_id TEXT,symbol TEXT,side TEXT,qty REAL,
          price REAL,fee REAL,pnl REAL,created TEXT)""")

def wallet(user_id):
    with db() as c:
        row=c.execute("SELECT * FROM wallets WHERE user_id=?",(user_id,)).fetchone()
        if row:return dict(row)
        c.execute("INSERT INTO wallets VALUES(?,?,?)",(user_id,INITIAL_BALANCE,INITIAL_BALANCE))
        return {"user_id":user_id,"balance":INITIAL_BALANCE,"initial_balance":INITIAL_BALANCE}

def klines(symbol,limit=100):
    r=requests.get(BINANCE_BASE+"/api/v3/klines",params={"symbol":symbol,"interval":"15m","limit":limit},timeout=12)
    r.raise_for_status()
    return r.json()

def ema(values,period):
    alpha=2/(period+1); out=values[0]
    for v in values[1:]:out=alpha*v+(1-alpha)*out
    return out

def analyze(symbol):
    rows=klines(symbol)
    closes=[float(x[4]) for x in rows]
    gains=[]; losses=[]
    for a,b in zip(closes[-15:-1],closes[-14:]):
        d=b-a; gains.append(max(d,0)); losses.append(max(-d,0))
    avg_gain=sum(gains)/14; avg_loss=sum(losses)/14
    rsi=100 if avg_loss==0 else 100-(100/(1+avg_gain/avg_loss))
    e20=ema(closes[-40:],20); e50=ema(closes[-60:],50)
    macd=ema(closes[-35:],12)-ema(closes[-35:],26)
    price=closes[-1]
    score=50
    if price>e20>e50:score+=20
    elif price<e20<e50:score-=20
    if rsi<35:score+=15
    elif rsi>70:score-=15
    if macd>0:score+=10
    else:score-=10
    score=max(0,min(100,score))
    signal="BUY" if score>=70 else "SELL" if score<=30 else "WAIT"
    fa={"BUY":"بررسی خرید","SELL":"بررسی فروش/خروج","WAIT":"فعلاً عدم ورود"}[signal]
    reason=f"روند {'صعودی' if price>e20 else 'نزولی/ضعیف'}؛ RSI و MACD در امتیاز لحاظ شده‌اند."
    return {"symbol":symbol,"price":price,"rsi":rsi,"ema20":e20,"macd":macd,
            "score":score,"signal":signal,"signal_fa":fa,"reason":reason}

@app.get("/health")
def health():return jsonify({"ok":True,"service":"WHALE RADAR AI PRO"})

@app.get("/api/analysis")
def analysis():
    symbols=["BTCUSDT","ETHUSDT","SOLUSDT","BNBUSDT","XRPUSDT","DOGEUSDT","ADAUSDT","LINKUSDT"]
    results=[]; errors=[]
    for s in symbols:
        try:results.append(analyze(s))
        except Exception as e:errors.append({"symbol":s,"error":str(e)[:160]})
    return jsonify({"signals":results,"errors":errors,"timestamp":datetime.now(timezone.utc).isoformat()})

@app.get("/api/wallet/<user_id>")
def get_wallet(user_id):
    w=wallet(user_id)
    with db() as c:
        positions=c.execute("SELECT * FROM positions WHERE user_id=? AND status='OPEN'",(user_id,)).fetchall()
    return jsonify({**w,"equity":w["balance"],"open_positions":[dict(x) for x in positions]})

@app.get("/api/wallet/demo")
def demo_wallet():return get_wallet("demo")

@app.post("/api/paper/buy")
def paper_buy():
    data=request.get_json(force=True)
    user_id=str(data.get("user_id","demo")); symbol=str(data.get("symbol","")).upper()
    amount=float(data.get("quote_amount",0))
    if not symbol.endswith("USDT") or amount<=0 or amount>100000:return jsonify({"error":"invalid order"}),400
    price_data=requests.get(BINANCE_BASE+"/api/v3/ticker/price",params={"symbol":symbol},timeout=12)
    price_data.raise_for_status(); price=float(price_data.json()["price"])
    fee=amount*0.001
    w=wallet(user_id)
    if amount+fee>w["balance"]:return jsonify({"error":"insufficient virtual balance"}),400
    qty=amount/price
    with db() as c:
        c.execute("UPDATE wallets SET balance=balance-? WHERE user_id=?",(amount+fee,user_id))
        c.execute("INSERT INTO positions(user_id,symbol,qty,entry,status,created) VALUES(?,?,?,?,?,?)",
                  (user_id,symbol,qty,price,"OPEN",datetime.now(timezone.utc).isoformat()))
        c.execute("INSERT INTO trades(user_id,symbol,side,qty,price,fee,pnl,created) VALUES(?,?,?,?,?,?,?,?)",
                  (user_id,symbol,"BUY",qty,price,fee,0,datetime.now(timezone.utc).isoformat()))
    return jsonify({"ok":True,"symbol":symbol,"quantity":qty,"entry":price,"fee":fee})

init()

if __name__=="__main__":
    app.run(host="0.0.0.0",port=int(os.environ.get("PORT","8000")))
