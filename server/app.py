import os, threading, time, uuid
import db_layer as sqlite3
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import requests
from flask import Flask, jsonify, request

app = Flask(__name__)
DB = os.environ.get('DATABASE_PATH', '/var/data/radar.db' if os.path.isdir('/var/data') else 'radar.db')
INITIAL_BALANCE = float(os.environ.get('DEMO_INITIAL_BALANCE', '10000'))
COINGECKO_BASE = 'https://api.coingecko.com/api/v3'
COINGECKO_API_KEY = os.environ.get('COINGECKO_API_KEY', '').strip()
DEFAULT_BUY_FEE = float(os.environ.get('BUY_FEE_RATE', '0.001'))
DEFAULT_SELL_FEE = float(os.environ.get('SELL_FEE_RATE', '0.001'))
HTTP = requests.Session()
COINS = {}
COIN_ROWS, COIN_ROWS_AT = [], 0
COIN_LIST_LOCK = threading.Lock()
FX_CACHE = {'rate': 0.0, 'at': 0.0, 'updated_at': None}
FX_LOCK = threading.Lock()


def now(): return datetime.now(timezone.utc).isoformat()
def db():
    parent = os.path.dirname(os.path.abspath(DB))
    os.makedirs(parent, exist_ok=True)
    c = sqlite3.connect(DB, timeout=30)
    c.row_factory = sqlite3.Row
    return c

def init():
    with db() as c:
        c.execute('''CREATE TABLE IF NOT EXISTS wallets(user_id TEXT PRIMARY KEY,balance REAL NOT NULL,initial_balance REAL NOT NULL)''')
        c.execute('''CREATE TABLE IF NOT EXISTS positions(id INTEGER PRIMARY KEY AUTOINCREMENT,user_id TEXT,symbol TEXT,qty REAL,entry REAL,status TEXT,created TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS trades(id INTEGER PRIMARY KEY AUTOINCREMENT,user_id TEXT,symbol TEXT,side TEXT,qty REAL,price REAL,fee REAL,pnl REAL,created TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS fee_settings(user_id TEXT PRIMARY KEY,buy_fee REAL NOT NULL,sell_fee REAL NOT NULL,updated TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS fx_settings(user_id TEXT PRIMARY KEY,usd_toman REAL NOT NULL,updated TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS app_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)''')
        c.execute('''CREATE TABLE IF NOT EXISTS auto_worker_lock(id INTEGER PRIMARY KEY CHECK(id=1),owner TEXT NOT NULL,lease_until REAL NOT NULL)''')
        columns=[r['name'] for r in c.execute("PRAGMA table_info(positions)").fetchall()]
        if 'remaining_qty' not in columns:
            c.execute("ALTER TABLE positions ADD COLUMN remaining_qty REAL")
            c.execute("UPDATE positions SET remaining_qty=qty WHERE remaining_qty IS NULL")

def wallet(user_id):
    fx = get_fx(user_id)
    rate = float(fx.get('usd_toman_rate') or 0)
    # The demo wallet starts at exactly 100 million toman, stored internally in USD.
    start_balance = 100_000_000.0 / rate if user_id == 'demo' and rate > 0 else INITIAL_BALANCE
    with db() as c:
        c.execute('INSERT OR IGNORE INTO wallets VALUES(?,?,?)', (user_id, start_balance, start_balance))
        if user_id == 'demo' and rate > 0:
            done = c.execute("SELECT value FROM app_meta WHERE key='demo_wallet_toman_seeded'").fetchone()
            if not done:
                c.execute('UPDATE wallets SET balance=?,initial_balance=? WHERE user_id=?', (start_balance, start_balance, user_id))
                c.execute("INSERT INTO app_meta(key,value) VALUES('demo_wallet_toman_seeded',?)", (now(),))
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
        if COIN_ROWS and not force and time.time()-COIN_ROWS_AT < 15: return COIN_ROWS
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

def ohlc_candles(symbol, days=1, limit=100):
    cid=coin_id(symbol)
    days=int(days)
    if days not in (1,7,14,30,90,180,365): days=1
    rows=cg_get(f'/coins/{cid}/ohlc',{'vs_currency':'usd','days':str(days)})
    return [[float(v) for v in row[:5]] for row in rows if isinstance(row,list) and len(row)>=5][-limit:]

def klines(symbol, limit=100, days=1):
    return [c[4] for c in ohlc_candles(symbol,days,limit)]

def ema_series(values, period):
    if not values: return []
    a=2/(period+1); out=[float(values[0])]
    for v in values[1:]: out.append(a*float(v)+(1-a)*out[-1])
    return out

def analyze(symbol, days=1):
    candles=ohlc_candles(symbol,days)
    closes=[c[4] for c in candles]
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
    factors=[]
    factors.append((('قیمت بالاتر از EMA20 است' if price>e20 else 'قیمت پایین‌تر از EMA20 است'), price>e20))
    factors.append((('EMA20 بالاتر از EMA50 است' if e20>e50 else 'EMA20 پایین‌تر از EMA50 است'), e20>e50))
    if rsi < 35: factors.append((f'شاخص RSI برابر {rsi:.1f} است و به محدوده اشباع فروش رسیده', True))
    elif rsi > 70: factors.append((f'شاخص RSI برابر {rsi:.1f} است و به محدوده اشباع خرید رسیده', False))
    else: factors.append((f'شاخص RSI برابر {rsi:.1f} است و در محدوده میانی قرار دارد', 45 <= rsi <= 65))
    factors.append((('MACD مثبت است و مومنتوم صعودی را نشان می‌دهد' if macd>0 else 'MACD منفی است و مومنتوم نزولی را نشان می‌دهد'), macd>0))
    positives=[t for t,ok in factors if ok]; negatives=[t for t,ok in factors if not ok]
    if signal=='BUY':
        reason='دلایل فرصت خرید: '+'؛ '.join(positives)+'.'
    elif signal=='SELL':
        reason='دلایل فشار فروش: '+'؛ '.join(negatives)+'.'
    else:
        reason='هنوز تأیید کافی وجود ندارد. نشانه‌های مثبت: '+'؛ '.join(positives[:2])+' | نشانه‌های منفی: '+'؛ '.join(negatives[:2])+'.'
    return {'symbol':symbol,'price':price,'rsi':round(rsi,2),'ema20':round(e20,8),'ema50':round(e50,8),'macd':round(macd,8),'score':score,'signal':signal,'signal_fa':{'BUY':'賮乇氐鬲 禺乇蹖丿','SELL':'賮乇氐鬲 賮乇賵卮','WAIT':'賲賳鬲馗乇 亘賲丕賳'}[signal],'reason':reason,'factors':[{'text':t,'positive':ok} for t,ok in factors],'data_source':'CoinGecko','timeframe':'賳賲賵賳賴鈥屬囏й� 賯蹖賲鬲 蹖讴鈥屫辟堌操囏� 賳賴 讴賳丿賱 OHLC','prices':closes,'ema20_series':e20s,'ema50_series':e50s,'candles':candles,'timeframe_days':days}

def fee_rate(data, key, default):
    try: v=float(data.get(key,default))
    except (TypeError,ValueError): v=default
    if not 0 <= v <= 0.05: raise ValueError('Fee rate must be between 0 and 5 percent')
    return v

def get_fees(user):
    with db() as c:
        r=c.execute('SELECT buy_fee,sell_fee FROM fee_settings WHERE user_id=?',(user,)).fetchone()
    return {'buy_fee_rate':float(r['buy_fee']) if r else DEFAULT_BUY_FEE,'sell_fee_rate':float(r['sell_fee']) if r else DEFAULT_SELL_FEE}

def get_fx(user):
    # NerkhAra publishes Tehran free-market USD prices in toman (IRT), without an API key.
    # Refresh the quote at most once per minute and retain the last good value on outages.
    with FX_LOCK:
        if not FX_CACHE['rate'] or time.time() - FX_CACHE['at'] >= 60:
            try:
                response = HTTP.get('https://nerkhara.com/api/v1/latest/usd.json', timeout=10)
                response.raise_for_status()
                item = response.json().get('item') or {}
                rate = float(item.get('price') or 0)
                if rate > 1000 and str(item.get('unit','')).upper() == 'IRT' and not item.get('stale', False):
                    FX_CACHE.update(rate=rate, at=time.time(), updated_at=item.get('updated_utc'))
            except Exception:
                pass
        rate = float(FX_CACHE['rate'] or 0)
        updated = FX_CACHE.get('updated_at')
    return {'usd_toman_rate': rate, 'fx_source': 'NerkhAra / Tehran free market', 'fx_updated_at': updated}

@app.get('/api/settings/fx/<user_id>')
def read_fx_settings(user_id):
    return jsonify(get_fx(user_id))

@app.post('/api/settings/fx/<user_id>')
def write_fx_settings(user_id):
    d=request.get_json(silent=True) or {}
    try: rate=float(d.get('usd_toman_rate',0))
    except (TypeError,ValueError): return jsonify({'error':'نرخ دلار معتبر نیست'}),400
    if not 1000 <= rate <= 10000000: return jsonify({'error':'نرخ باید بین ۱٬۰۰۰ تا ۱۰٬۰۰۰٬۰۰۰ تومان باشد'}),400
    with db() as c:
        c.execute('INSERT INTO fx_settings(user_id,usd_toman,updated) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET usd_toman=excluded.usd_toman,updated=excluded.updated',(user_id,rate,now()))
    return jsonify({'ok':True,'usd_toman_rate':rate})

@app.get('/api/settings/fees/<user_id>')
def read_fee_settings(user_id):
    return jsonify({**get_fees(user_id),**get_fx(user_id)})

@app.post('/api/settings/fees/<user_id>')
def write_fee_settings(user_id):
    d=request.get_json(silent=True) or {}
    try: bf=fee_rate(d,'buy_fee_rate',DEFAULT_BUY_FEE); sf=fee_rate(d,'sell_fee_rate',DEFAULT_SELL_FEE)
    except ValueError as e: return jsonify({'error':str(e)}),400
    with db() as c:
        c.execute('INSERT INTO fee_settings(user_id,buy_fee,sell_fee,updated) VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET buy_fee=excluded.buy_fee,sell_fee=excluded.sell_fee,updated=excluded.updated',(user_id,bf,sf,now()))
    return jsonify({'ok':True,'buy_fee_rate':bf,'sell_fee_rate':sf})

@app.get('/')
def home():
    # Lightweight service landing page; API endpoints remain unchanged.
    return """<!doctype html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>WHALE RADAR AI PRO</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#0b1220;color:#eef2ff;font-family:Tahoma,Arial,sans-serif;display:grid;place-items:center;min-height:100vh;padding:24px}
main{width:min(560px,100%);background:#121d31;border:1px solid #263754;border-radius:20px;padding:28px;box-shadow:0 18px 60px #0006}
h1{font-size:25px;margin:0 0 8px;color:#f8c84a}p{color:#bdc9dc;line-height:1.9}
.status{display:inline-block;padding:7px 12px;border-radius:20px;background:#123d32;color:#65e6b2;font-size:13px}
a{display:block;margin-top:12px;padding:13px 16px;border-radius:12px;background:#1b2b45;color:#eaf1ff;text-decoration:none}
a:hover{background:#263b5d}.note{font-size:12px;color:#91a1b9;margin-top:20px}
</style></head>
<body><main>
<h1>WHALE RADAR AI PRO</h1>
<span class="status">● سرویس وب فعال است</span>
<p>صفحه اصلی سرور با موفقیت بارگذاری شد. برای بررسی وضعیت سرویس و داده‌های بازار از مسیرهای زیر استفاده کنید.</p>
<a href="/health">وضعیت سلامت سرور</a>
<a href="/api/auto/status">وضعیت موتور معاملات آزمایشی</a>
<a href="/api/wallet/demo">کیف پول مجازی</a>
<a href="/api/scan">اسکن بازار</a>
<div class="note">معاملات این نسخه آزمایشی هستند؛ اتصال و سفارش واقعی صرافی قفل است.</div>
</main></body></html>"""

@app.get('/health')
def health():
    try:
        with db() as c: c.execute('SELECT 1').fetchone()
        return jsonify({'ok':True,'database':'connected','database_backend':'postgresql' if os.getenv('DATABASE_URL') else 'sqlite','service':'WHALE RADAR AI PRO','version':'3.1','market_data':'CoinGecko','api_key_configured':bool(COINGECKO_API_KEY)})
    except Exception as exc:
        app.logger.exception('database health check failed')
        return jsonify({'ok':False,'database':'disconnected','error':str(exc)[:160]}),503

@app.get('/api/coins')
def coins_endpoint():
    try:
        rows=refresh_coin_list(); return jsonify({'coins':rows,'count':len(rows),'source':'CoinGecko','updated_at':now()})
    except Exception as e: return jsonify({'coins':[],'count':0,'error':str(e)[:160]}),503

@app.get('/api/analysis/<symbol>')
def single_analysis(symbol):
    symbol=str(symbol).upper()
    try:
        refresh_coin_list(); days=int(request.args.get('days','1')); days=days if days in (1,7,14,30,90,180,365) else 1
        result=analyze(symbol,days)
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
    return jsonify({**w,'open_positions':enriched,**get_fees(user_id),**get_fx(user_id)})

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
    stored=get_fees(user); fr=fee_rate(d,'fee_rate',stored['buy_fee_rate']); fee=amount*fr; qty=amount/price
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute('INSERT OR IGNORE INTO wallets VALUES(?,?,?)',(user,INITIAL_BALANCE,INITIAL_BALANCE))
        cur=c.execute('UPDATE wallets SET balance=balance-? WHERE user_id=? AND balance>=?',(amount+fee,user,amount+fee))
        if cur.rowcount != 1: return jsonify({'error':'insufficient virtual balance'}),400
        cur=c.execute('INSERT INTO positions(user_id,symbol,qty,entry,status,created,remaining_qty) VALUES(?,?,?,?,?,?,?)',(user,symbol,qty,price,'OPEN',now(),qty))
        pid=cur.lastrowid
        c.execute('INSERT INTO trades(user_id,symbol,side,qty,price,fee,pnl,created) VALUES(?,?,?,?,?,?,?,?)',(user,symbol,'BUY',qty,price,fee,0,now()))
        balance=c.execute('SELECT balance FROM wallets WHERE user_id=?',(user,)).fetchone()['balance']
    return jsonify({'ok':True,'position_id':pid,'symbol':symbol,'quantity':qty,'entry':price,'fee':fee,'fee_rate':fr,'spent':amount+fee,'balance':balance,'price_currency':'USD'})

@app.post('/api/paper/sell')
def paper_sell():
    d=request.get_json(silent=True) or {}; user=str(d.get('user_id','demo'))
    try:
        pid=int(d.get('position_id',0)); stored=get_fees(user)
        fr=fee_rate(d,'fee_rate',stored['sell_fee_rate'])
        requested=float(d.get('quantity',0) or 0)
    except (TypeError,ValueError) as e:
        return jsonify({'error':str(e) or '賲賯丿丕乇 賮乇賵卮 賳丕賲毓鬲亘乇 丕爻鬲'}),400
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        pos=c.execute("SELECT * FROM positions WHERE id=? AND user_id=? AND status='OPEN'",(pid,user)).fetchone()
        if not pos: return jsonify({'error':'賲賵賯毓蹖鬲 亘丕夭 倬蹖丿丕 賳卮丿 蹖丕 賯亘賱丕賸 亘爻鬲賴 卮丿賴 丕爻鬲'}),404
        available=float(pos['remaining_qty'] if pos['remaining_qty'] is not None else pos['qty'])
        qty=available if requested<=0 else requested
        if qty<=0 or qty>available+max(1e-12,available*1e-9):
            return jsonify({'error':f'賲賯丿丕乇 賮乇賵卮 亘蹖卮鬲乇 丕夭 賲賵噩賵丿蹖 賳蹖爻鬲貨 賲賵噩賵丿蹖: {available:.10g}'}),400
        try: price=ticker_price(pos['symbol'])
        except Exception as e: return jsonify({'error':'賯蹖賲鬲 亘丕夭丕乇 丿乇 丿爻鬲乇爻 賳蹖爻鬲','details':str(e)[:150]}),503
        gross=qty*price; fee=gross*fr; pnl=gross-fee-qty*float(pos['entry'])
        remaining=max(0.0,available-qty)
        c.execute('UPDATE wallets SET balance=balance+? WHERE user_id=?',(gross-fee,user))
        c.execute("UPDATE positions SET remaining_qty=?,qty=?,status=? WHERE id=? AND status='OPEN'",(remaining,remaining,'CLOSED' if remaining<=max(1e-12,available*1e-10) else 'OPEN',pid))
        c.execute('INSERT INTO trades(user_id,symbol,side,qty,price,fee,pnl,created) VALUES(?,?,?,?,?,?,?,?)',(user,pos['symbol'],'SELL',qty,price,fee,pnl,now()))
        balance=c.execute('SELECT balance FROM wallets WHERE user_id=?',(user,)).fetchone()['balance']
    return jsonify({'ok':True,'position_id':pid,'symbol':pos['symbol'],'quantity_sold':qty,'remaining_quantity':remaining,'sell_price':price,'gross':gross,'pnl':pnl,'fee':fee,'fee_rate':fr,'net_received':gross-fee,'balance':balance,'price_currency':'USD'})


SCAN_CACHE={'at':0,'signals':[]}
SCAN_LOCK=threading.Lock()
NEWS_CACHE={'at':0,'items':[]}
NEWS_LOCK=threading.Lock()
BINANCE_DATA_BASE='https://data-api.binance.vision/api/v3'
CG_SCAN_CACHE={}
CG_SCAN_CACHE_LOCK=threading.Lock()


def _scan_ema(values, period):
    if not values: return []
    alpha=2.0/(period+1.0); out=[float(values[0])]
    for value in values[1:]: out.append(alpha*float(value)+(1-alpha)*out[-1])
    return out


def _scan_rsi(values, period=14):
    if len(values)<=period: return 50.0
    changes=[float(b)-float(a) for a,b in zip(values[-period-1:-1],values[-period:])]
    gains=[max(x,0.0) for x in changes]; losses=[max(-x,0.0) for x in changes]
    avg_gain=sum(gains)/period; avg_loss=sum(losses)/period
    if avg_loss==0: return 100.0 if avg_gain else 50.0
    return 100.0-(100.0/(1.0+avg_gain/avg_loss))


def _get_scan_news():
    with NEWS_LOCK:
        if NEWS_CACHE['items'] and time.time()-NEWS_CACHE['at']<600:
            return NEWS_CACHE['items']
        try:
            response=requests.get('https://min-api.cryptocompare.com/data/v2/news/',params={'lang':'EN'},timeout=12,
                                  headers={'User-Agent':'WHALE-RADAR-AI/3.1'})
            response.raise_for_status()
            payload=response.json()
            items=payload.get('Data') or []
            clean=[]
            for item in items[:100]:
                clean.append({'title':str(item.get('title') or ''),'body':str(item.get('body') or '')[:900],
                              'categories':str(item.get('categories') or ''),'published_on':int(item.get('published_on') or 0),
                              'source':str((item.get('source_info') or {}).get('name') or item.get('source') or '')})
            NEWS_CACHE.update(at=time.time(),items=clean)
        except Exception:
            # Keep the last successful news snapshot if the provider is temporarily unavailable.
            pass
        return NEWS_CACHE['items']


def _scan_news_sentiment(row, news_items):
    symbol=str(row.get('symbol') or '').upper()
    name=str(row.get('name') or '').lower()
    positive=('surge','rally','adoption','approved','approval','partnership','launch','integration','inflow','bullish','breakout','upgrade','record high','etf','محبوب')
    negative=('hack','exploit','lawsuit','ban','investigation','outflow','bearish','crash','delist','liquidation','sec sues','breach','fraud','downgrade')
    matched=[]
    pos=neg=0.0
    now_ts=time.time()
    for item in news_items:
        title=item.get('title',''); body=item.get('body',''); cats=item.get('categories','')
        hay=(title+' '+body+' '+cats).lower()
        symbol_match=bool(symbol and ((' '+symbol.lower()+' ') in (' '+hay+' ')))
        name_match=bool(name and len(name)>3 and name in hay)
        if not (symbol_match or name_match): continue
        age=max(0,now_ts-float(item.get('published_on') or now_ts))
        freshness=1.0 if age<86400 else 0.65 if age<3*86400 else 0.35
        p=sum(1 for word in positive if word in hay)
        n=sum(1 for word in negative if word in hay)
        pos+=p*freshness; neg+=n*freshness
        if len(matched)<3: matched.append(title[:150])
    total=pos+neg
    score=50.0 if total==0 else max(0.0,min(100.0,50.0+50.0*(pos-neg)/(total+1.0)))
    return round(score,1),matched


def _scan_coin_market_series(row):
    """Use CoinGecko market history as the canonical source for scan candles."""
    cid=str(row.get('id') or '')
    if not cid:
        raise ValueError('CoinGecko coin id is missing')
    now_ts=time.time()
    with CG_SCAN_CACHE_LOCK:
        cached=CG_SCAN_CACHE.get(cid)
        if cached and now_ts-cached[0]<600:
            return cached[1],cached[2],'CoinGecko'
    payload=cg_get(f'/coins/{cid}/market_chart', {'vs_currency':'usd','days':'7'})
    prices=payload.get('prices') or []
    volumes=payload.get('total_volumes') or []
    closes=[float(item[1]) for item in prices if isinstance(item,list) and len(item)>1]
    volume_values=[float(item[1]) for item in volumes if isinstance(item,list) and len(item)>1]
    if len(closes)<55 or len(volume_values)<2:
        raise ValueError('CoinGecko history insufficient')
    if len(volume_values)<len(closes):
        volume_values=([volume_values[0]]*(len(closes)-len(volume_values)))+volume_values
    elif len(volume_values)>len(closes):
        volume_values=volume_values[-len(closes):]
    closes=closes[-100:]
    volume_values=volume_values[-100:]
    with CG_SCAN_CACHE_LOCK:
        CG_SCAN_CACHE[cid]=(now_ts,closes,volume_values)
    return closes,volume_values,'CoinGecko'


import os, threading, time, uuid
import db_layer as sqlite3
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import requests
from flask import Flask, jsonify, request

app = Flask(__name__)
DB = os.environ.get('DATABASE_PATH', '/var/data/radar.db' if os.path.isdir('/var/data') else 'radar.db')
INITIAL_BALANCE = float(os.environ.get('DEMO_INITIAL_BALANCE', '10000'))
COINGECKO_BASE = 'https://api.coingecko.com/api/v3'
COINGECKO_API_KEY = os.environ.get('COINGECKO_API_KEY', '').strip()
DEFAULT_BUY_FEE = float(os.environ.get('BUY_FEE_RATE', '0.001'))
DEFAULT_SELL_FEE = float(os.environ.get('SELL_FEE_RATE', '0.001'))
HTTP = requests.Session()
COINS = {}
COIN_ROWS, COIN_ROWS_AT = [], 0
COIN_LIST_LOCK = threading.Lock()
FX_CACHE = {'rate': 0.0, 'at': 0.0, 'updated_at': None}
FX_LOCK = threading.Lock()


def now(): return datetime.now(timezone.utc).isoformat()
def db():
    parent = os.path.dirname(os.path.abspath(DB))
    os.makedirs(parent, exist_ok=True)
    c = sqlite3.connect(DB, timeout=30)
    c.row_factory = sqlite3.Row
    return c

def init():
    with db() as c:
        c.execute('''CREATE TABLE IF NOT EXISTS wallets(user_id TEXT PRIMARY KEY,balance REAL NOT NULL,initial_balance REAL NOT NULL)''')
        c.execute('''CREATE TABLE IF NOT EXISTS positions(id INTEGER PRIMARY KEY AUTOINCREMENT,user_id TEXT,symbol TEXT,qty REAL,entry REAL,status TEXT,created TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS trades(id INTEGER PRIMARY KEY AUTOINCREMENT,user_id TEXT,symbol TEXT,side TEXT,qty REAL,price REAL,fee REAL,pnl REAL,created TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS fee_settings(user_id TEXT PRIMARY KEY,buy_fee REAL NOT NULL,sell_fee REAL NOT NULL,updated TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS fx_settings(user_id TEXT PRIMARY KEY,usd_toman REAL NOT NULL,updated TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS app_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)''')
        c.execute('''CREATE TABLE IF NOT EXISTS auto_worker_lock(id INTEGER PRIMARY KEY CHECK(id=1),owner TEXT NOT NULL,lease_until REAL NOT NULL)''')
        columns=[r['name'] for r in c.execute("PRAGMA table_info(positions)").fetchall()]
        if 'remaining_qty' not in columns:
            c.execute("ALTER TABLE positions ADD COLUMN remaining_qty REAL")
            c.execute("UPDATE positions SET remaining_qty=qty WHERE remaining_qty IS NULL")

def wallet(user_id):
    fx = get_fx(user_id)
    rate = float(fx.get('usd_toman_rate') or 0)
    # The demo wallet starts at exactly 100 million toman, stored internally in USD.
    start_balance = 100_000_000.0 / rate if user_id == 'demo' and rate > 0 else INITIAL_BALANCE
    with db() as c:
        c.execute('INSERT OR IGNORE INTO wallets VALUES(?,?,?)', (user_id, start_balance, start_balance))
        if user_id == 'demo' and rate > 0:
            done = c.execute("SELECT value FROM app_meta WHERE key='demo_wallet_toman_seeded'").fetchone()
            if not done:
                c.execute('UPDATE wallets SET balance=?,initial_balance=? WHERE user_id=?', (start_balance, start_balance, user_id))
                c.execute("INSERT INTO app_meta(key,value) VALUES('demo_wallet_toman_seeded',?)", (now(),))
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
        if COIN_ROWS and not force and time.time()-COIN_ROWS_AT < 15: return COIN_ROWS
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

def ohlc_candles(symbol, days=1, limit=100):
    cid=coin_id(symbol)
    days=int(days)
    if days not in (1,7,14,30,90,180,365): days=1
    rows=cg_get(f'/coins/{cid}/ohlc',{'vs_currency':'usd','days':str(days)})
    return [[float(v) for v in row[:5]] for row in rows if isinstance(row,list) and len(row)>=5][-limit:]

def klines(symbol, limit=100, days=1):
    return [c[4] for c in ohlc_candles(symbol,days,limit)]

def ema_series(values, period):
    if not values: return []
    a=2/(period+1); out=[float(values[0])]
    for v in values[1:]: out.append(a*float(v)+(1-a)*out[-1])
    return out

def analyze(symbol, days=1):
    candles=ohlc_candles(symbol,days)
    closes=[c[4] for c in candles]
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
    factors=[]
    factors.append((('قیمت بالاتر از EMA20 است' if price>e20 else 'قیمت پایین‌تر از EMA20 است'), price>e20))
    factors.append((('EMA20 بالاتر از EMA50 است' if e20>e50 else 'EMA20 پایین‌تر از EMA50 است'), e20>e50))
    if rsi < 35: factors.append((f'شاخص RSI برابر {rsi:.1f} است و به محدوده اشباع فروش رسیده', True))
    elif rsi > 70: factors.append((f'شاخص RSI برابر {rsi:.1f} است و به محدوده اشباع خرید رسیده', False))
    else: factors.append((f'شاخص RSI برابر {rsi:.1f} است و در محدوده میانی قرار دارد', 45 <= rsi <= 65))
    factors.append((('MACD مثبت است و مومنتوم صعودی را نشان می‌دهد' if macd>0 else 'MACD منفی است و مومنتوم نزولی را نشان می‌دهد'), macd>0))
    positives=[t for t,ok in factors if ok]; negatives=[t for t,ok in factors if not ok]
    if signal=='BUY':
        reason='دلایل فرصت خرید: '+'؛ '.join(positives)+'.'
    elif signal=='SELL':
        reason='دلایل فشار فروش: '+'؛ '.join(negatives)+'.'
    else:
        reason='هنوز تأیید کافی وجود ندارد. نشانه‌های مثبت: '+'؛ '.join(positives[:2])+' | نشانه‌های منفی: '+'؛ '.join(negatives[:2])+'.'
    return {'symbol':symbol,'price':price,'rsi':round(rsi,2),'ema20':round(e20,8),'ema50':round(e50,8),'macd':round(macd,8),'score':score,'signal':signal,'signal_fa':{'BUY':'賮乇氐鬲 禺乇蹖丿','SELL':'賮乇氐鬲 賮乇賵卮','WAIT':'賲賳鬲馗乇 亘賲丕賳'}[signal],'reason':reason,'factors':[{'text':t,'positive':ok} for t,ok in factors],'data_source':'CoinGecko','timeframe':'賳賲賵賳賴鈥屬囏й� 賯蹖賲鬲 蹖讴鈥屫辟堌操囏� 賳賴 讴賳丿賱 OHLC','prices':closes,'ema20_series':e20s,'ema50_series':e50s,'candles':candles,'timeframe_days':days}

def fee_rate(data, key, default):
    try: v=float(data.get(key,default))
    except (TypeError,ValueError): v=default
    if not 0 <= v <= 0.05: raise ValueError('Fee rate must be between 0 and 5 percent')
    return v

def get_fees(user):
    with db() as c:
        r=c.execute('SELECT buy_fee,sell_fee FROM fee_settings WHERE user_id=?',(user,)).fetchone()
    return {'buy_fee_rate':float(r['buy_fee']) if r else DEFAULT_BUY_FEE,'sell_fee_rate':float(r['sell_fee']) if r else DEFAULT_SELL_FEE}

def get_fx(user):
    # NerkhAra publishes Tehran free-market USD prices in toman (IRT), without an API key.
    # Refresh the quote at most once per minute and retain the last good value on outages.
    with FX_LOCK:
        if not FX_CACHE['rate'] or time.time() - FX_CACHE['at'] >= 60:
            try:
                response = HTTP.get('https://nerkhara.com/api/v1/latest/usd.json', timeout=10)
                response.raise_for_status()
                item = response.json().get('item') or {}
                rate = float(item.get('price') or 0)
                if rate > 1000 and str(item.get('unit','')).upper() == 'IRT' and not item.get('stale', False):
                    FX_CACHE.update(rate=rate, at=time.time(), updated_at=item.get('updated_utc'))
            except Exception:
                pass
        rate = float(FX_CACHE['rate'] or 0)
        updated = FX_CACHE.get('updated_at')
    return {'usd_toman_rate': rate, 'fx_source': 'NerkhAra / Tehran free market', 'fx_updated_at': updated}

@app.get('/api/settings/fx/<user_id>')
def read_fx_settings(user_id):
    return jsonify(get_fx(user_id))

@app.post('/api/settings/fx/<user_id>')
def write_fx_settings(user_id):
    d=request.get_json(silent=True) or {}
    try: rate=float(d.get('usd_toman_rate',0))
    except (TypeError,ValueError): return jsonify({'error':'نرخ دلار معتبر نیست'}),400
    if not 1000 <= rate <= 10000000: return jsonify({'error':'نرخ باید بین ۱٬۰۰۰ تا ۱۰٬۰۰۰٬۰۰۰ تومان باشد'}),400
    with db() as c:
        c.execute('INSERT INTO fx_settings(user_id,usd_toman,updated) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET usd_toman=excluded.usd_toman,updated=excluded.updated',(user_id,rate,now()))
    return jsonify({'ok':True,'usd_toman_rate':rate})

@app.get('/api/settings/fees/<user_id>')
def read_fee_settings(user_id):
    return jsonify({**get_fees(user_id),**get_fx(user_id)})

@app.post('/api/settings/fees/<user_id>')
def write_fee_settings(user_id):
    d=request.get_json(silent=True) or {}
    try: bf=fee_rate(d,'buy_fee_rate',DEFAULT_BUY_FEE); sf=fee_rate(d,'sell_fee_rate',DEFAULT_SELL_FEE)
    except ValueError as e: return jsonify({'error':str(e)}),400
    with db() as c:
        c.execute('INSERT INTO fee_settings(user_id,buy_fee,sell_fee,updated) VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET buy_fee=excluded.buy_fee,sell_fee=excluded.sell_fee,updated=excluded.updated',(user_id,bf,sf,now()))
    return jsonify({'ok':True,'buy_fee_rate':bf,'sell_fee_rate':sf})

@app.get('/')
def home():
    # Lightweight service landing page; API endpoints remain unchanged.
    return """<!doctype html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>WHALE RADAR AI PRO</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#0b1220;color:#eef2ff;font-family:Tahoma,Arial,sans-serif;display:grid;place-items:center;min-height:100vh;padding:24px}
main{width:min(560px,100%);background:#121d31;border:1px solid #263754;border-radius:20px;padding:28px;box-shadow:0 18px 60px #0006}
h1{font-size:25px;margin:0 0 8px;color:#f8c84a}p{color:#bdc9dc;line-height:1.9}
.status{display:inline-block;padding:7px 12px;border-radius:20px;background:#123d32;color:#65e6b2;font-size:13px}
a{display:block;margin-top:12px;padding:13px 16px;border-radius:12px;background:#1b2b45;color:#eaf1ff;text-decoration:none}
a:hover{background:#263b5d}.note{font-size:12px;color:#91a1b9;margin-top:20px}
</style></head>
<body><main>
<h1>WHALE RADAR AI PRO</h1>
<span class="status">● سرویس وب فعال است</span>
<p>صفحه اصلی سرور با موفقیت بارگذاری شد. برای بررسی وضعیت سرویس و داده‌های بازار از مسیرهای زیر استفاده کنید.</p>
<a href="/health">وضعیت سلامت سرور</a>
<a href="/api/auto/status">وضعیت موتور معاملات آزمایشی</a>
<a href="/api/wallet/demo">کیف پول مجازی</a>
<a href="/api/scan">اسکن بازار</a>
<div class="note">معاملات این نسخه آزمایشی هستند؛ اتصال و سفارش واقعی صرافی قفل است.</div>
</main></body></html>"""

@app.get('/health')
def health():
    try:
        with db() as c: c.execute('SELECT 1').fetchone()
        return jsonify({'ok':True,'database':'connected','database_backend':'postgresql' if os.getenv('DATABASE_URL') else 'sqlite','service':'WHALE RADAR AI PRO','version':'3.1','market_data':'CoinGecko','api_key_configured':bool(COINGECKO_API_KEY)})
    except Exception as exc:
        app.logger.exception('database health check failed')
        return jsonify({'ok':False,'database':'disconnected','error':str(exc)[:160]}),503

@app.get('/api/coins')
def coins_endpoint():
    try:
        rows=refresh_coin_list(); return jsonify({'coins':rows,'count':len(rows),'source':'CoinGecko','updated_at':now()})
    except Exception as e: return jsonify({'coins':[],'count':0,'error':str(e)[:160]}),503

@app.get('/api/analysis/<symbol>')
def single_analysis(symbol):
    symbol=str(symbol).upper()
    try:
        refresh_coin_list(); days=int(request.args.get('days','1')); days=days if days in (1,7,14,30,90,180,365) else 1
        result=analyze(symbol,days)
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
    return jsonify({**w,'open_positions':enriched,**get_fees(user_id),**get_fx(user_id)})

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
    stored=get_fees(user); fr=fee_rate(d,'fee_rate',stored['buy_fee_rate']); fee=amount*fr; qty=amount/price
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute('INSERT OR IGNORE INTO wallets VALUES(?,?,?)',(user,INITIAL_BALANCE,INITIAL_BALANCE))
        cur=c.execute('UPDATE wallets SET balance=balance-? WHERE user_id=? AND balance>=?',(amount+fee,user,amount+fee))
        if cur.rowcount != 1: return jsonify({'error':'insufficient virtual balance'}),400
        cur=c.execute('INSERT INTO positions(user_id,symbol,qty,entry,status,created,remaining_qty) VALUES(?,?,?,?,?,?,?)',(user,symbol,qty,price,'OPEN',now(),qty))
        pid=cur.lastrowid
        c.execute('INSERT INTO trades(user_id,symbol,side,qty,price,fee,pnl,created) VALUES(?,?,?,?,?,?,?,?)',(user,symbol,'BUY',qty,price,fee,0,now()))
        balance=c.execute('SELECT balance FROM wallets WHERE user_id=?',(user,)).fetchone()['balance']
    return jsonify({'ok':True,'position_id':pid,'symbol':symbol,'quantity':qty,'entry':price,'fee':fee,'fee_rate':fr,'spent':amount+fee,'balance':balance,'price_currency':'USD'})

@app.post('/api/paper/sell')
def paper_sell():
    d=request.get_json(silent=True) or {}; user=str(d.get('user_id','demo'))
    try:
        pid=int(d.get('position_id',0)); stored=get_fees(user)
        fr=fee_rate(d,'fee_rate',stored['sell_fee_rate'])
        requested=float(d.get('quantity',0) or 0)
    except (TypeError,ValueError) as e:
        return jsonify({'error':str(e) or '賲賯丿丕乇 賮乇賵卮 賳丕賲毓鬲亘乇 丕爻鬲'}),400
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        pos=c.execute("SELECT * FROM positions WHERE id=? AND user_id=? AND status='OPEN'",(pid,user)).fetchone()
        if not pos: return jsonify({'error':'賲賵賯毓蹖鬲 亘丕夭 倬蹖丿丕 賳卮丿 蹖丕 賯亘賱丕賸 亘爻鬲賴 卮丿賴 丕爻鬲'}),404
        available=float(pos['remaining_qty'] if pos['remaining_qty'] is not None else pos['qty'])
        qty=available if requested<=0 else requested
        if qty<=0 or qty>available+max(1e-12,available*1e-9):
            return jsonify({'error':f'賲賯丿丕乇 賮乇賵卮 亘蹖卮鬲乇 丕夭 賲賵噩賵丿蹖 賳蹖爻鬲貨 賲賵噩賵丿蹖: {available:.10g}'}),400
        try: price=ticker_price(pos['symbol'])
        except Exception as e: return jsonify({'error':'賯蹖賲鬲 亘丕夭丕乇 丿乇 丿爻鬲乇爻 賳蹖爻鬲','details':str(e)[:150]}),503
        gross=qty*price; fee=gross*fr; pnl=gross-fee-qty*float(pos['entry'])
        remaining=max(0.0,available-qty)
        c.execute('UPDATE wallets SET balance=balance+? WHERE user_id=?',(gross-fee,user))
        c.execute("UPDATE positions SET remaining_qty=?,qty=?,status=? WHERE id=? AND status='OPEN'",(remaining,remaining,'CLOSED' if remaining<=max(1e-12,available*1e-10) else 'OPEN',pid))
        c.execute('INSERT INTO trades(user_id,symbol,side,qty,price,fee,pnl,created) VALUES(?,?,?,?,?,?,?,?)',(user,pos['symbol'],'SELL',qty,price,fee,pnl,now()))
        balance=c.execute('SELECT balance FROM wallets WHERE user_id=?',(user,)).fetchone()['balance']
    return jsonify({'ok':True,'position_id':pid,'symbol':pos['symbol'],'quantity_sold':qty,'remaining_quantity':remaining,'sell_price':price,'gross':gross,'pnl':pnl,'fee':fee,'fee_rate':fr,'net_received':gross-fee,'balance':balance,'price_currency':'USD'})


SCAN_CACHE={'at':0,'signals':[]}
SCAN_LOCK=threading.Lock()
NEWS_CACHE={'at':0,'items':[]}
NEWS_LOCK=threading.Lock()
BINANCE_DATA_BASE='https://data-api.binance.vision/api/v3'
CG_SCAN_CACHE={}
CG_SCAN_CACHE_LOCK=threading.Lock()


def _scan_ema(values, period):
    if not values: return []
    alpha=2.0/(period+1.0); out=[float(values[0])]
    for value in values[1:]: out.append(alpha*float(value)+(1-alpha)*out[-1])
    return out


def _scan_rsi(values, period=14):
    if len(values)<=period: return 50.0
    changes=[float(b)-float(a) for a,b in zip(values[-period-1:-1],values[-period:])]
    gains=[max(x,0.0) for x in changes]; losses=[max(-x,0.0) for x in changes]
    avg_gain=sum(gains)/period; avg_loss=sum(losses)/period
    if avg_loss==0: return 100.0 if avg_gain else 50.0
    return 100.0-(100.0/(1.0+avg_gain/avg_loss))


def _get_scan_news():
    with NEWS_LOCK:
        if NEWS_CACHE['items'] and time.time()-NEWS_CACHE['at']<600:
            return NEWS_CACHE['items']
        try:
            response=requests.get('https://min-api.cryptocompare.com/data/v2/news/',params={'lang':'EN'},timeout=12,
                                  headers={'User-Agent':'WHALE-RADAR-AI/3.1'})
            response.raise_for_status()
            payload=response.json()
            items=payload.get('Data') or []
            clean=[]
            for item in items[:100]:
                clean.append({'title':str(item.get('title') or ''),'body':str(item.get('body') or '')[:900],
                              'categories':str(item.get('categories') or ''),'published_on':int(item.get('published_on') or 0),
                              'source':str((item.get('source_info') or {}).get('name') or item.get('source') or '')})
            NEWS_CACHE.update(at=time.time(),items=clean)
        except Exception:
            # Keep the last successful news snapshot if the provider is temporarily unavailable.
            pass
        return NEWS_CACHE['items']


def _scan_news_sentiment(row, news_items):
    symbol=str(row.get('symbol') or '').upper()
    name=str(row.get('name') or '').lower()
    positive=('surge','rally','adoption','approved','approval','partnership','launch','integration','inflow','bullish','breakout','upgrade','record high','etf','محبوب')
    negative=('hack','exploit','lawsuit','ban','investigation','outflow','bearish','crash','delist','liquidation','sec sues','breach','fraud','downgrade')
    matched=[]
    pos=neg=0.0
    now_ts=time.time()
    for item in news_items:
        title=item.get('title',''); body=item.get('body',''); cats=item.get('categories','')
        hay=(title+' '+body+' '+cats).lower()
        symbol_match=bool(symbol and ((' '+symbol.lower()+' ') in (' '+hay+' ')))
        name_match=bool(name and len(name)>3 and name in hay)
        if not (symbol_match or name_match): continue
        age=max(0,now_ts-float(item.get('published_on') or now_ts))
        freshness=1.0 if age<86400 else 0.65 if age<3*86400 else 0.35
        p=sum(1 for word in positive if word in hay)
        n=sum(1 for word in negative if word in hay)
        pos+=p*freshness; neg+=n*freshness
        if len(matched)<3: matched.append(title[:150])
    total=pos+neg
    score=50.0 if total==0 else max(0.0,min(100.0,50.0+50.0*(pos-neg)/(total+1.0)))
    return round(score,1),matched


def _scan_coin_market_series(row):
    """Use CoinGecko market history as the canonical source for scan candles."""
    symbol=str(row.get('symbol') or '').upper()+'USDT'
    try:
        response=HTTP.get(BINANCE_DATA_BASE+'/klines',
                          params={'symbol':symbol,'interval':'1h','limit':100},
                          timeout=18,headers={'User-Agent':'WHALE-RADAR-AI/3.1'})
        response.raise_for_status()
        candles=response.json()
        if isinstance(candles,list) and len(candles)>=55:
            return ([float(c[4]) for c in candles],
                    [float(c[5]) for c in candles], 'Binance')
        raise ValueError('Binance returned insufficient candle data')
    except Exception as binance_error:
        cid=str(row.get('id') or '') or coin_id(symbol)
        now_ts=time.time()
        with CG_SCAN_CACHE_LOCK:
            cached=CG_SCAN_CACHE.get(cid)
            if cached and now_ts-cached[0]<600:
                return cached[1],cached[2],'CoinGecko'
        payload=cg_get(f'/coins/{cid}/market_chart',
                       {'vs_currency':'usd','days':'7'})
        prices=payload.get('prices') or []
        volumes=payload.get('total_volumes') or []
        closes=[float(item[1]) for item in prices if isinstance(item,list) and len(item)>1]
        volume_values=[float(item[1]) for item in volumes if isinstance(item,list) and len(item)>1]
        if len(closes)<55 or len(volume_values)<2:
            raise ValueError(f'Binance unavailable ({str(binance_error)[:80]}); CoinGecko history insufficient')
        if len(volume_values)<len(closes):
            volume_values=([volume_values[0]]*(len(closes)-len(volume_values)))+volume_values
        elif len(volume_values)>len(closes):
            volume_values=volume_values[-len(closes):]
        closes=closes[-100:]; volume_values=volume_values[-100:]
        with CG_SCAN_CACHE_LOCK:
            CG_SCAN_CACHE[cid]=(now_ts,closes,volume_values)
        return closes,volume_values,'CoinGecko'


def _analyze_scan_coin(row, news_items):
    closes,volumes,data_source=_scan_coin_market_series(row)
    if len(closes)<55:
        raise ValueError('داده کندل کافی نیست')
    price=closes[-1]; ema20=_scan_ema(closes,20)[-1]; ema50=_scan_ema(closes,50)[-1]
    ema12=_scan_ema(closes,12); ema26=_scan_ema(closes,26)
    macd_line=[a-b for a,b in zip(ema12,ema26)]
    signal_line=_scan_ema(macd_line,9)
    macd=macd_line[-1]; macd_hist=macd-signal_line[-1]
    rsi=_scan_rsi(closes,14)
    momentum=(closes[-1]/closes[-25]-1.0)*100.0 if closes[-25] else 0.0
    avg_volume=sum(volumes[-21:-1])/max(1,len(volumes[-21:-1]))
    volume_ratio=volumes[-1]/avg_volume if avg_volume>0 else 1.0
    technical=50.0
    if price>ema20>ema50: technical+=20
    elif price<ema20<ema50: technical-=20
    elif price>ema20: technical+=8
    elif price<ema20: technical-=8
    if rsi<30: technical+=12
    elif rsi<45: technical+=5
    elif rsi>75: technical-=12
    elif rsi>65: technical-=5
    technical+=10 if macd_hist>0 else -10
    if momentum>1.5: technical+=8
    elif momentum<-1.5: technical-=8
    if volume_ratio>1.5 and momentum>0: technical+=7
    elif volume_ratio>1.5 and momentum<0: technical-=7
    technical=max(0.0,min(100.0,technical))
    news_score,headlines=_scan_news_sentiment(row,news_items)
    try: day_change=float(row.get('change_24h') or 0)
    except (TypeError,ValueError): day_change=0.0
    market_score=max(0.0,min(100.0,50.0+day_change*3.0))
    overall=max(0.0,min(100.0,technical*0.65+news_score*0.20+market_score*0.15))
    growth=int(round(overall)); decline=100-growth
    signal='BUY' if growth>=65 else 'SELL' if growth<=35 else 'WAIT'
    signal_fa={'BUY':'فرصت صعود','SELL':'ریسک ریزش','WAIT':'نیازمند تأیید'}[signal]
    reasons=[]
    reasons.append('روند EMA20/EMA50 صعودی است' if price>ema20>ema50 else 'روند EMA20/EMA50 نزولی است' if price<ema20<ema50 else 'روند میانگین‌های متحرک هنوز هم‌جهت نیست')
    reasons.append(f'RSI برابر {rsi:.1f}')
    reasons.append('MACD مثبت' if macd_hist>0 else 'MACD منفی')
    reasons.append(f'قدرت حجم {volume_ratio:.2f} برابر میانگین')
    reasons.append('احساس اخبار مثبت‌تر است' if news_score>55 else 'احساس اخبار منفی‌تر است' if news_score<45 else 'اخبار مرتبط خنثی یا ناکافی است')
    return {'symbol':str(row.get('symbol') or '').upper()+'USDT','name':row.get('name'),'image':row.get('image'),'price':price,
            'change_24h':day_change,'market_cap':row.get('market_cap'),'volume_24h':row.get('volume_24h'),
            'score':growth,'growth_probability':growth,'decline_probability':decline,'signal':signal,'signal_fa':signal_fa,
            'technical_score':round(technical,1),'news_score':news_score,'rsi':round(rsi,1),
            'ema20':ema20,'ema50':ema50,'macd_histogram':macd_hist,'momentum_24h':round(momentum,2),
            'volume_ratio':round(volume_ratio,2),'news_headlines':headlines,
            'reason':'؛ '.join(reasons),'method':'technical_news_sentiment_v1','timeframe':'1h',
            'news_source':'CryptoCompare','market_data_source':data_source}


@app.get('/api/scan')
def scan_market():
    # Cached, multi-factor scan. Up to 200 liquid market-cap-ranked assets are screened.
    with SCAN_LOCK:
        if SCAN_CACHE['signals'] and time.time()-SCAN_CACHE['at']<600:
            return jsonify({'signals':SCAN_CACHE['signals'],'count':len(SCAN_CACHE['signals']),
                            'cached':True,'method':'technical_news_sentiment_v1','updated_at':now()})
        try:
            rows=refresh_coin_list()
            news_items=_get_scan_news()
            results=[]; errors=[]
            candidates=rows[:200]
            with ThreadPoolExecutor(max_workers=8) as pool:
                futures={pool.submit(_analyze_scan_coin,row,news_items):row for row in candidates}
                for future in as_completed(futures):
                    row=futures[future]
                    try: results.append(future.result())
                    except Exception as exc: errors.append({'symbol':str(row.get('symbol','')).upper(),'error':str(exc)[:100]})
            results.sort(key=lambda x:(x['growth_probability'],float(x.get('volume_24h') or 0)),reverse=True)
            for index,item in enumerate(results,1): item['rank']=index
            SCAN_CACHE.update(at=time.time(),signals=results)
            return jsonify({'signals':results,'count':len(results),'requested':len(candidates),
                            'errors':len(errors),'error_samples':errors[:8],'cached':False,
                            'method':'technical_news_sentiment_v1','updated_at':now(),
                            'note':'درصدها برآورد امتیازی‌اند و احتمال آماری تضمین‌شده نیستند.'})
        except Exception as e:
            return jsonify({'error':str(e)[:160]}),503

@app.get('/api/trades/<user_id>')
def trade_history(user_id):
    with db() as c: rows=c.execute('SELECT * FROM trades WHERE user_id=? ORDER BY id DESC LIMIT 100',(user_id,)).fetchall()
    return jsonify({'trades':[dict(x) for x in rows]})


# Multi-exchange spot account endpoints. All credential/order routes require a
# server-side access token; never embed this token or exchange secrets in the APK.
import hmac
import exchange_trading as exchange_service


def _exchange_auth_ok():
    expected = os.getenv('EXCHANGE_API_ACCESS_TOKEN', '').strip()
    supplied = request.headers.get('X-Exchange-Access-Token', '').strip()
    return bool(expected and supplied and hmac.compare_digest(expected, supplied))


def _exchange_auth_error():
    return jsonify({'error': 'اتصال امن صرافی هنوز روی سرور پیکربندی نشده است'}), 503


@app.get('/api/exchanges')
def exchange_accounts():
    if not _exchange_auth_ok(): return _exchange_auth_error()
    user = str(request.args.get('user_id', 'demo'))
    return jsonify({'accounts': exchange_service.list_accounts(user),
                    'supported': sorted(exchange_service.SUPPORTED_EXCHANGES)})


@app.post('/api/exchanges/connect')
def exchange_connect():
    # Live wallet linking is intentionally locked in this release.
    return jsonify({'error': 'اتصال کیف پول واقعی فعلاً قفل است؛ معاملات فقط مجازی هستند',
                    'live_wallet_locked': True, 'mode': 'paper_only'}), 423


@app.get('/api/exchanges/balance/<exchange_id>')
def exchange_balance(exchange_id):
    return jsonify({'error': 'اتصال کیف پول واقعی در این نسخه قفل است',
                    'live_wallet_locked': True, 'mode': 'paper_only'}), 423


@app.get('/api/auto/settings')
def auto_settings_read():
    user = str(request.args.get('user_id', 'demo'))
    if user != 'demo': return jsonify({'error':'only demo paper account is enabled'}), 403
    return jsonify(exchange_service.get_auto_settings(user))


@app.post('/api/auto/settings')
def auto_settings_write():
    d = request.get_json(silent=True) or {}
    user = str(d.get('user_id', 'demo'))
    if user != 'demo' or str(d.get('mode','paper')) != 'paper': return jsonify({'error':'فقط حساب مجازی مجاز است'}), 403
    try: return jsonify(exchange_service.save_auto_settings(user, d))
    except Exception as exc: return jsonify({'error': str(exc)[:180]}), 400


@app.post('/api/auto/control')
def auto_control():
    d=request.get_json(silent=True) or {}; user=str(d.get('user_id','demo')); enabled=bool(d.get('enabled'))
    if user!='demo': return jsonify({'error':'only demo paper account is enabled'}),403
    current=exchange_service.get_auto_settings(user)
    current.update(enabled=enabled,mode='paper')
    try: return jsonify(exchange_service.save_auto_settings(user,current))
    except Exception as exc: return jsonify({'error':str(exc)[:180]}),400


@app.get('/api/auto/status')
def auto_status():
    settings=exchange_service.get_auto_settings('demo')
    with db() as c:
        lock=c.execute('SELECT lease_until FROM auto_worker_lock WHERE id=1').fetchone()
    return jsonify({**settings,'worker_alive':bool(lock and float(lock['lease_until'])>time.time()),'mode':'paper'})


@app.post('/api/exchanges/order')
def exchange_spot_order():
    # Explicit release safety lock: no real exchange orders in this version.
    return jsonify({'error': 'معاملات واقعی غیرفعال است؛ فقط کیف پول مجازی ۱۰۰ میلیون تومانی قابل استفاده است',
                    'mode': 'paper_only'}), 403



# Single-owner paper-trading engine. It runs inside the web service so it shares
# the same persistent disk/database as the API; a SQLite lease prevents duplicate
# execution when Gunicorn starts multiple worker processes.
_AUTO_WORKER_ID = str(uuid.uuid4())

def _auto_claim_lease():
    now_ts=time.time()
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute('SELECT owner,lease_until FROM auto_worker_lock WHERE id=1').fetchone()
        if row and row['owner']!=_AUTO_WORKER_ID and float(row['lease_until'])>now_ts:
            return False
        c.execute('INSERT INTO auto_worker_lock(id,owner,lease_until) VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET owner=excluded.owner,lease_until=excluded.lease_until',
                  (_AUTO_WORKER_ID,now_ts+900))
        return True

def _auto_heartbeat():
    with db() as c:
        c.execute('UPDATE auto_worker_lock SET lease_until=? WHERE id=1 AND owner=?',(time.time()+900,_AUTO_WORKER_ID))

def _auto_cycle():
    settings=exchange_service.get_auto_settings('demo')
    if not settings.get('enabled') or settings.get('mode')!='paper': return
    client=app.test_client()
    stop=float(settings.get('stop_loss_pct',2)); take=float(settings.get('take_profit_pct',4))
    sell_fee=get_fees('demo').get('sell_fee_rate',DEFAULT_SELL_FEE)
    with db() as c:
        positions=[dict(x) for x in c.execute("SELECT * FROM positions WHERE user_id='demo' AND status='OPEN'").fetchall()]
    # Exit positions first, using fresh prices and the existing atomic paper-sell route.
    for pos in positions:
        try:
            price=ticker_price(pos['symbol']); entry=float(pos['entry'])
            if entry<=0: continue
            change=(price-entry)/entry*100
            if change<=-stop or change>=take:
                client.post('/api/paper/sell',json={'user_id':'demo','position_id':pos['id'],
                    'quantity':float(pos.get('remaining_qty') or pos['qty']),'fee_rate':sell_fee})
        except Exception as exc:
            app.logger.warning('auto exit skipped for %s: %s',pos.get('symbol'),str(exc)[:120])
    # Daily loss guard uses realized P/L in the same quote currency as the wallet.
    today=datetime.now(timezone.utc).date().isoformat()
    with db() as c:
        rows=c.execute("SELECT COALESCE(SUM(pnl),0) AS pnl FROM trades WHERE user_id='demo' AND side='SELL' AND created LIKE ?",(today+'%',)).fetchone()
        realized=float(rows['pnl'] or 0)
    if realized<=-abs(float(settings.get('max_daily_loss',20))):
        settings['enabled']=False
        exchange_service.save_auto_settings('demo',settings)
        app.logger.warning('paper auto-trading paused by daily loss limit')
        return
    # Refresh scan on its own 10-minute cache; never enter the same symbol twice.
    response=client.get('/api/scan')
    if response.status_code!=200: return
    signals=(response.get_json(silent=True) or {}).get('signals',[])
    with db() as c:
        opened=[x['symbol'] for x in c.execute("SELECT symbol FROM positions WHERE user_id='demo' AND status='OPEN'").fetchall()]
        count=len(opened)
    max_positions=int(settings.get('max_open_positions',3))
    if count>=max_positions: return
    wallet_data=wallet('demo'); balance=float(wallet_data.get('balance') or 0)
    size=float(settings.get('order_size',10))
    if balance<=0 or size<=0: return
    for signal in signals:
        symbol=str(signal.get('symbol') or '').upper()
        score=float(signal.get('score') or signal.get('growth_probability') or 0)
        if not symbol.endswith('USDT') or symbol in opened or signal.get('signal')!='BUY' or score<70: continue
        order=min(size,balance/(1+get_fees('demo').get('buy_fee_rate',DEFAULT_BUY_FEE)))
        if order<1: break
        result=client.post('/api/paper/buy',json={'user_id':'demo','symbol':symbol,'quote_amount':order,
            'fee_rate':get_fees('demo').get('buy_fee_rate',DEFAULT_BUY_FEE)})
        if result.status_code==200: break

def _auto_worker_loop():
    while True:
        try:
            if _auto_claim_lease():
                _auto_heartbeat()
                _auto_cycle()
                _auto_heartbeat()
        except Exception as exc:
            app.logger.exception('paper auto engine cycle failed: %s',str(exc)[:180])
        time.sleep(60)

init()
threading.Thread(target=_auto_worker_loop,name='paper-auto-engine',daemon=True).start()
if __name__=='__main__': app.run(host='0.0.0.0',port=int(os.environ.get('PORT','8000')))
