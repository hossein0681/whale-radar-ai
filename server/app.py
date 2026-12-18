import os, sqlite3, threading, time
from datetime import datetime, timezone
import requests
from flask import Flask, jsonify, request

app = Flask(__name__)
DB = os.environ.get('DATABASE_PATH', 'radar.db')
INITIAL_BALANCE = float(os.environ.get('DEMO_INITIAL_BALANCE', '10000'))
COINGECKO_BASE = 'https://api.coingecko.com/api/v3'
COINGECKO_API_KEY = os.environ.get('COINGECKO_API_KEY', '').strip()
DEFAULT_BUY_FEE = float(os.environ.get('BUY_FEE_RATE', '0.001'))
DEFAULT_SELL_FEE = float(os.environ.get('SELL_FEE_RATE', '0.001'))
HTTP = requests.Session()
COINS = {}
COIN_ROWS, COIN_ROWS_AT = [], 0
COIN_LIST_LOCK = threading.Lock()


def now(): return datetime.now(timezone.utc).isoformat()
def db():
    c = sqlite3.connect(DB, timeout=30)
    c.row_factory = sqlite3.Row
    return c

def init():
    with db() as c:
        c.execute('''CREATE TABLE IF NOT EXISTS wallets(user_id TEXT PRIMARY KEY,balance REAL NOT NULL,initial_balance REAL NOT NULL)''')
        c.execute('''CREATE TABLE IF NOT EXISTS positions(id INTEGER PRIMARY KEY AUTOINCREMENT,user_id TEXT,symbol TEXT,qty REAL,entry REAL,status TEXT,created TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS trades(id INTEGER PRIMARY KEY AUTOINCREMENT,user_id TEXT,symbol TEXT,side TEXT,qty REAL,price REAL,fee REAL,pnl REAL,created TEXT)''')

def wallet(user_id):
    with db() as c:
        c.execute('INSERT OR IGNORE INTO wallets VALUES(?,?,?)', (user_id, INITIAL_BALANCE, INITIAL_BALANCE))
        r = c.execute('SELECT * FROM wallets WHERE user_id=?', (user_id,)).fetchone()
        return dict(r)

def cg_get(path, params=None):
    if not COINGECKO_API_KEY: raise RuntimeError('COINGECKO_API_KEY is not set on the server')
    r = HTTP.get(COINGECKO_BASE + path, params=params or {}, headers={'accept':'application/json','x-cg-demo-api-key':COINGECKO_API_KEY}, timeout=20)
    if r.status_code == 429: raise RuntimeError('CoinGecko rate limit reached; try again shortly')
    r.raise_for_status(); return r.json()

def refresh_coin_list(force=False):
    global COIN_ROWS, COIN_ROWS_AT, COINS
    with COIN_LIST_LOCK:
        if COIN_ROWS and not force and time.time()-COIN_ROWS_AT < 600: return COIN_ROWS
        rows = cg_get('/coins/markets', {'vs_currency':'usd','order':'market_cap_desc','per_page':250,'page':1,'sparkline':'false','price_change_percentage':'24h'})
        good = [x for x in rows if float(x.get('market_cap') or 0)>=20_000_000 and float(x.get('total_volume') or 0)>=500_000 and x.get('id') and x.get('symbol')][:200]
        COIN_ROWS = [{'id':x['id'],'symbol':str(x['symbol']).upper(),'name':x.get('name') or str(x['symbol']).upper(),'image':x.get('image') or '', 'price':x.get('current_price'),'change_24h':x.get('price_change_percentage_24h'),'market_cap':x.get('market_cap'),'volume_24h':x.get('total_volume'),'market_cap_rank':x.get('market_cap_rank')} for x in good]
        COINS = {r['symbol']+'USDT':r['id'] for r in COIN_ROWS}
        COIN_ROWS_AT = time.time(); return COIN_ROWS

def coin_id(symbol):
    if not COINS: refresh_coin_list()
    if symbol not in COINS: raise ValueError('Unsupported or unlisted symbol')
    return COINS[symbol]

def ticker_price(symbol):
    cid=coin_id(symbol); d=cg_get('/simple/price',{'ids':cid,'vs_currencies':'usd'}); p=d.get(cid,{}).get('usd')
    if p is None: raise ValueError('Price not found')
    return float(p)

def klines(symbol, limit=100):
    cid=coin_id(symbol); d=cg_get(f'/coins/{cid}/market_chart',{'vs_currency':'usd','days':'1'})
    vals=[float(p[1]) for p in d.get('prices',[]) if len(p)>=2]
    sampled=vals[::3]
    if vals and (not sampled or sampled[-1]!=vals[-1]): sampled.append(vals[-1])
    return sampled[-limit:]

def ema_series(values, period):
    if not values: return []
    a=2/(period+1); out=[float(values[0])]
    for v in values[1:]: out.append(a*float(v)+(1-a)*out[-1])
    return out

def analyze(symbol):
    closes=klines(symbol)
    if len(closes)<30: raise ValueError(f'Not enough price samples ({len(closes)})')
    e20s=ema_series(closes,20); e50s=ema_series(closes,50)
    changes=[b-a for a,b in zip(closes[-15:-1],closes[-14:])]
    gains=[max(v,0) for v in changes]; losses=[max(-v,0) for v in changes]
    ag=sum(gains)/max(1,len(gains)); al=sum(losses)/max(1,len(losses))
    rsi=100 if al==0 and ag else 50 if al==0 else 100-(100/(1+ag/al))
    macd=ema_series(closes[-35:],12)[-1]-ema_series(closes[-35:],26)[-1]
    price=closes[-1]; e20=e20s[-1]; e50=e50s[-1]
    score=50
    if price>e20>e50: score+=20
    elif price<e20<e50: score-=20
    if rsi<35: score+=15
    elif rsi>70: score-=15
    score += 10 if macd>0 else -10
    score=max(0,min(100,score)); signal='BUY' if score>=70 else 'SELL' if score<=30 else 'WAIT'
    reasons={'BUY':'乇賵賳丿 賵 卮丕禺氐鈥屬囏� 卮乇丕蹖胤 賳爻亘鬲丕賸 賲爻丕毓丿 禺乇蹖丿 乇丕 賳卮丕賳 賲蹖鈥屫囐嗀�.','SELL':'囟毓賮 乇賵賳丿 蹖丕 卮丕禺氐鈥屬囏� 丿蹖丿賴 賲蹖鈥屫促堌� 乇蹖爻讴 禺乇賵噩 乇丕 亘乇乇爻蹖 讴賳蹖丿.','WAIT':'卮丕禺氐鈥屬囏� 爻蹖诏賳丕賱 賴賲鈥屫囏� 賵 讴丕賮蹖 賳丿丕乇賳丿貨 亘賴鬲乇 丕爻鬲 氐亘乇 讴賳蹖丿.'}
    return {'symbol':symbol,'price':price,'rsi':round(rsi,2),'ema20':round(e20,8),'ema50':round(e50,8),'macd':round(macd,8),'score':score,'signal':signal,'signal_fa':{'BUY':'賮乇氐鬲 禺乇蹖丿','SELL':'賮乇賵卮 / 禺乇賵噩','WAIT':'賲賳鬲馗乇 亘賲丕賳'}[signal],'reason':reasons[signal],'data_source':'CoinGecko','timeframe':'賳賲賵賳賴鈥屬囏й� 賯蹖賲鬲 蹖讴鈥屫辟堌操囏� 賳賴 讴賳丿賱 OHLC','prices':closes,'ema20_series':e20s,'ema50_series':e50s}

def fee_rate(data, key, default):
    try: v=float(data.get(key,default))
    except (TypeError,ValueError): v=default
    if not 0 <= v <= 0.05: raise ValueError('Fee rate must be between 0 and 5 percent')
    return v

@app.get('/health')
def health(): return jsonify({'ok':True,'service':'WHALE RADAR AI PRO','version':'3.0','market_data':'CoinGecko','api_key_configured':bool(COINGECKO_API_KEY)})

@app.get('/api/coins')
def coins_endpoint():
    try:
        rows=refresh_coin_list(); return jsonify({'coins':rows,'count':len(rows),'source':'CoinGecko','updated_at':now()})
    except Exception as e: return jsonify({'coins':[],'count':0,'error':str(e)[:160]}),503

@app.get('/api/analysis/<symbol>')
def single_analysis(symbol):
    symbol=str(symbol).upper()
    try:
        refresh_coin_list(); result=analyze(symbol)
        row=next((x for x in COIN_ROWS if x['symbol']+'USDT'==symbol),None)
        if row: result.update(name=row['name'],image=row['image'])
        return jsonify(result)
    except Exception as e: return jsonify({'error':str(e)[:160],'symbol':symbol}),503

@app.get('/api/analysis')
def analysis():
    results=[]; errors=[]
    try: refresh_coin_list()
    except Exception as e: return jsonify({'signals':[],'errors':[{'error':str(e)[:160]}],'timestamp':now(),'source':'CoinGecko'}),503
    for symbol in ['BTCUSDT','ETHUSDT','SOLUSDT','BNBUSDT','XRPUSDT','DOGEUSDT','ADAUSDT','LINKUSDT']:
        try: results.append({k:v for k,v in analyze(symbol).items() if k not in ('prices','ema20_series','ema50_series')})
        except Exception as e: errors.append({'symbol':symbol,'error':str(e)[:160]})
    return jsonify({'signals':results,'errors':errors,'timestamp':now(),'source':'CoinGecko'})

@app.get('/api/wallet/<user_id>')
def get_wallet(user_id):
    w=wallet(user_id)
    with db() as c: positions=[dict(x) for x in c.execute("SELECT * FROM positions WHERE user_id=? AND status='OPEN' ORDER BY id DESC",(user_id,)).fetchall()]
    enriched=[]
    for p in positions:
        try:
            price=ticker_price(p['symbol']); gross=p['qty']*price
            p.update(current_price=price,market_value=gross,unrealized_pnl=gross-p['qty']*p['entry'])
        except Exception: p.update(current_price=None,market_value=None,unrealized_pnl=None)
        enriched.append(p)
    return jsonify({**w,'open_positions':enriched,'buy_fee_rate':DEFAULT_BUY_FEE,'sell_fee_rate':DEFAULT_SELL_FEE})

@app.get('/api/wallet/demo')
def demo_wallet(): return get_wallet('demo')

@app.post('/api/paper/buy')
def paper_buy():
    d=request.get_json(silent=True) or {}; user=str(d.get('user_id','demo')); symbol=str(d.get('symbol','')).upper()
    try: amount=float(d.get('quote_amount',0)); fr=fee_rate(d,'fee_rate',DEFAULT_BUY_FEE)
    except (TypeError,ValueError) as e: return jsonify({'error':str(e) or 'invalid amount'}),400
    if not 0 < amount <= 100000: return jsonify({'error':'invalid order amount'}),400
    try: refresh_coin_list(); coin_id(symbol); price=ticker_price(symbol)
    except Exception as e: return jsonify({'error':'coin or market price unavailable','details':str(e)[:150]}),503
    fee=amount*fr; qty=amount/price
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute('INSERT OR IGNORE INTO wallets VALUES(?,?,?)',(user,INITIAL_BALANCE,INITIAL_BALANCE))
        cur=c.execute('UPDATE wallets SET balance=balance-? WHERE user_id=? AND balance>=?',(amount+fee,user,amount+fee))
        if cur.rowcount != 1: return jsonify({'error':'insufficient virtual balance'}),400
        cur=c.execute('INSERT INTO positions(user_id,symbol,qty,entry,status,created) VALUES(?,?,?,?,?,?)',(user,symbol,qty,price,'OPEN',now()))
        pid=cur.lastrowid
        c.execute('INSERT INTO trades(user_id,symbol,side,qty,price,fee,pnl,created) VALUES(?,?,?,?,?,?,?,?)',(user,symbol,'BUY',qty,price,fee,0,now()))
        balance=c.execute('SELECT balance FROM wallets WHERE user_id=?',(user,)).fetchone()['balance']
    return jsonify({'ok':True,'position_id':pid,'symbol':symbol,'quantity':qty,'entry':price,'fee':fee,'fee_rate':fr,'spent':amount+fee,'balance':balance,'price_currency':'USD'})

@app.post('/api/paper/sell')
def paper_sell():
    d=request.get_json(silent=True) or {}; user=str(d.get('user_id','demo'))
    try: pid=int(d.get('position_id',0)); fr=fee_rate(d,'fee_rate',DEFAULT_SELL_FEE)
    except (TypeError,ValueError) as e: return jsonify({'error':str(e) or 'invalid position'}),400
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        pos=c.execute("SELECT * FROM positions WHERE id=? AND user_id=? AND status='OPEN'",(pid,user)).fetchone()
        if not pos: return jsonify({'error':'position not found or already sold'}),404
        try: price=ticker_price(pos['symbol'])
        except Exception as e: return jsonify({'error':'market price unavailable','details':str(e)[:150]}),503
        qty=float(pos['qty']); gross=qty*price; fee=gross*fr; pnl=gross-fee-qty*float(pos['entry'])
        c.execute('UPDATE wallets SET balance=balance+? WHERE user_id=?',(gross-fee,user))
        c.execute("UPDATE positions SET status='CLOSED' WHERE id=? AND status='OPEN'",(pid,))
        c.execute('INSERT INTO trades(user_id,symbol,side,qty,price,fee,pnl,created) VALUES(?,?,?,?,?,?,?,?)',(user,pos['symbol'],'SELL',qty,price,fee,pnl,now()))
        balance=c.execute('SELECT balance FROM wallets WHERE user_id=?',(user,)).fetchone()['balance']
    return jsonify({'ok':True,'position_id':pid,'symbol':pos['symbol'],'sell_price':price,'gross':gross,'pnl':pnl,'fee':fee,'fee_rate':fr,'net_received':gross-fee,'balance':balance,'price_currency':'USD'})

@app.get('/api/trades/<user_id>')
def trade_history(user_id):
    with db() as c: rows=c.execute('SELECT * FROM trades WHERE user_id=? ORDER BY id DESC LIMIT 100',(user_id,)).fetchall()
    return jsonify({'trades':[dict(x) for x in rows]})

init()
if __name__=='__main__': app.run(host='0.0.0.0',port=int(os.environ.get('PORT','8000')))
