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
FX_CACHE = {'rate': 0.0, 'at': 0.0, 'updated_at': None}
FX_LOCK = threading.Lock()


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
        c.execute('''CREATE TABLE IF NOT EXISTS fee_settings(user_id TEXT PRIMARY KEY,buy_fee REAL NOT NULL,sell_fee REAL NOT NULL,updated TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS fx_settings(user_id TEXT PRIMARY KEY,usd_toman REAL NOT NULL,updated TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS app_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)''')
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

@app.get('/api/scan')
def scan_market():
    # A lightweight first-pass screen based on the single market-list response.
    # Detailed EMA/RSI/MACD analysis is still fetched only when a coin is opened.
    try:
        rows=refresh_coin_list()
        results=[]
        for row in rows:
            try: change=float(row.get('change_24h') or 0)
            except (TypeError,ValueError): change=0.0
            if change >= 3.0:
                signal='BUY'; label='賮乇氐鬲 禺乇蹖丿'; reason=f'睾乇亘丕賱 丕賵賱蹖賴: 乇卮丿 鄄鄞爻丕毓鬲賴 {change:.2f}侏貨 亘乇丕蹖 鬲兀蹖蹖丿貙 鬲丨賱蹖賱 丕賳丿蹖讴丕鬲賵乇賴丕 乇丕 亘丕夭 讴賳蹖丿.'
            elif change <= -3.0:
                signal='SELL'; label='賮乇氐鬲 賮乇賵卮'; reason=f'睾乇亘丕賱 丕賵賱蹖賴: 丕賮鬲 鄄鄞爻丕毓鬲賴 {change:.2f}侏貨 亘乇丕蹖 鬲兀蹖蹖丿貙 鬲丨賱蹖賱 丕賳丿蹖讴丕鬲賵乇賴丕 乇丕 亘丕夭 讴賳蹖丿.'
            else:
                signal='WAIT'; label='賲賳鬲馗乇 亘賲丕賳'; reason=f'睾乇亘丕賱 丕賵賱蹖賴: 鬲睾蹖蹖乇 鄄鄞爻丕毓鬲賴 {change:+.2f}侏貨 丨乇讴鬲 讴丕賮蹖 亘乇丕蹖 丿爻鬲賴鈥屫ㄙ嗀� 禺乇蹖丿/賮乇賵卮 丿蹖丿賴 賳賲蹖鈥屫促堌�.'
            results.append({'symbol':row['symbol']+'USDT','name':row['name'],'image':row['image'],'price':row['price'],'change_24h':row['change_24h'],'market_cap':row['market_cap'],'volume_24h':row['volume_24h'],'signal':signal,'signal_fa':label,'score':None,'reason':reason,'method':'24h_market_screen'})
        SCAN_CACHE.update(at=time.time(),signals=results)
        return jsonify({'signals':results,'cached':False,'method':'24h_market_screen','updated_at':now()})
    except Exception as e:
        return jsonify({'error':str(e)[:160]}),503

@app.get('/api/trades/<user_id>')
def trade_history(user_id):
    with db() as c: rows=c.execute('SELECT * FROM trades WHERE user_id=? ORDER BY id DESC LIMIT 100',(user_id,)).fetchall()
    return jsonify({'trades':[dict(x) for x in rows]})

init()
if __name__=='__main__': app.run(host='0.0.0.0',port=int(os.environ.get('PORT','8000')))
