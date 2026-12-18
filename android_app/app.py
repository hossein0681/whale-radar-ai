import os, threading
import requests, arabic_reshaper
from bidi.algorithm import get_display
from kivy.app import App
from kivy.clock import Clock
from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.textinput import TextInput
from kivy.uix.scrollview import ScrollView
from kivy.core.window import Window
from kivy.core.text import LabelBase
from kivy.uix.image import AsyncImage
from kivy.uix.widget import Widget
from kivy.graphics import Color, Line

API_BASE='https://whale-radar-ai.onrender.com'
BG=(.035,.045,.065,1); PANEL=(.08,.10,.14,1); YELLOW=(1,.78,.12,1); GREEN=(.15,.78,.48,1); RED=(.95,.28,.30,1); WHITE=(.95,.97,1,1); MUTED=(.68,.73,.80,1)
FONT_PATH=os.path.join(os.path.dirname(os.path.abspath(__file__)),'Vazirmatn-Regular.ttf'); FONT_NAME='Roboto'
if os.path.exists(FONT_PATH):
    LabelBase.register(name='Vazirmatn',fn_regular=FONT_PATH); FONT_NAME='Vazirmatn'

def fa(v):
    s=str(v)
    try: return get_display(arabic_reshaper.reshape(s))
    except Exception: return s

def money(v):
    try:
        n=float(v)
        return f"${n:,.6f}" if abs(n)<1 else f"${n:,.2f}"
    except Exception: return '—'

def field(hint,value=''):
    return TextInput(text=str(value),hint_text=fa(hint),multiline=False,size_hint_y=None,height=dp(42),font_name=FONT_NAME,font_size=sp(12),background_color=PANEL,foreground_color=WHITE,cursor_color=YELLOW)

class PriceChart(Widget):
    def __init__(self,prices,e20,e50,**kw):
        super().__init__(**kw); self.prices=prices or []; self.e20=e20 or []; self.e50=e50 or []; self.bind(pos=self.draw,size=self.draw); Clock.schedule_once(self.draw,0)
    def draw(self,*_):
        self.canvas.clear()
        if len(self.prices)<2 or self.width<5 or self.height<5:return
        vals=self.prices+self.e20+self.e50; lo=min(vals); hi=max(vals); span=max(hi-lo,abs(hi)*.00001,1e-12); pad=dp(8)
        def pts(seq):
            n=len(self.prices); out=[]
            for i,v in enumerate(seq[-n:]):out.extend([self.x+pad+(self.width-2*pad)*i/max(1,n-1),self.y+pad+(self.height-2*pad)*(float(v)-lo)/span])
            return out
        with self.canvas:
            Color(.25,.65,1,1);Line(points=pts(self.prices),width=dp(1.7))
            Color(1,.75,.12,1);Line(points=pts(self.e20),width=dp(1.2))
            Color(.25,.85,.55,1);Line(points=pts(self.e50),width=dp(1.2))

class RadarApp(App):
    def build(self):
        Window.clearcolor=BG
        self.busy=False;self.coins=[];self.filtered=[];self.page_size=30;self.visible_count=0;self.signal_map={};self.selected_coin=None
        self.buy_fee=.001;self.sell_fee=.001;self.wallet_data={}
        self.root=BoxLayout(orientation='vertical',padding=[dp(10),dp(8),dp(10),dp(25)],spacing=dp(5))
        self.header=Label(text='[b]WHALE RADAR AI PRO[/b]',markup=True,font_name=FONT_NAME,color=YELLOW,font_size=sp(20),size_hint_y=None,height=dp(34));self.root.add_widget(self.header)
        nav=BoxLayout(size_hint_y=None,height=dp(40),spacing=dp(5))
        for title,fn,bg,fg in [('فهرست ارزها',self.load_coins,YELLOW,(.04,.04,.04,1)),('کیف پول',self.load_wallet,PANEL,WHITE),('تنظیمات کارمزد',self.load_fee_settings,PANEL,YELLOW)]:
            b=self.button(title,bg,fg);b.bind(on_press=fn);nav.add_widget(b)
        self.root.add_widget(nav)
        self.balance=Label(text=fa('در حال اتصال...'),font_name=FONT_NAME,color=GREEN,font_size=sp(11),size_hint_y=None,height=dp(25),halign='right');self.root.add_widget(self.balance)
        self.search=field('جست‌وجوی نام یا نماد ارز...');self.search.bind(text=self.filter_coins);self.root.add_widget(self.search)
        self.status=Label(text=fa(''),font_name=FONT_NAME,color=MUTED,font_size=sp(10),size_hint_y=None,height=dp(27),halign='right');self.root.add_widget(self.status)
        self.scroll=ScrollView(do_scroll_x=False);self.items=GridLayout(cols=1,spacing=dp(6),size_hint_y=None,padding=[0,0,0,dp(15)]);self.items.bind(minimum_height=self.items.setter('height'));self.scroll.add_widget(self.items);self.root.add_widget(self.scroll)
        self.refresh_wallet_summary();self.load_coins();return self.root

    def button(self,text,bg=PANEL,fg=WHITE):
        return Button(text=fa(text),font_name=FONT_NAME,font_size=sp(10),background_normal='',background_color=bg,color=fg)
    def add_button(self,text,bg=PANEL,fg=WHITE,height=40,fn=None):
        b=self.button(text,bg,fg);b.size_hint_y=None;b.height=dp(height)
        if fn is not None:b.bind(on_press=fn)
        self.items.add_widget(b);return b
    def add_label(self,t,color=MUTED,size=11):
        l=Label(text=fa(t),font_name=FONT_NAME,color=color,font_size=sp(size),halign='right',valign='middle',size_hint_y=None)
        l.bind(width=lambda o,v:setattr(o,'text_size',(v,None)),texture_size=lambda o,v:setattr(o,'height',max(dp(28),v[1]+dp(7))))
        self.items.add_widget(l);return l
    def request(self,path,method='GET',payload=None):
        r=requests.request(method,API_BASE.rstrip('/')+path,json=payload,timeout=60)
        try:data=r.json()
        except Exception:data={}
        if not r.ok:raise ValueError(data.get('error') or data.get('details') or f'خطای سرور {r.status_code}')
        return data
    def set_status(self,t,c=MUTED):self.status.text=fa(t);self.status.color=c
    def worker(self,fn,*args):threading.Thread(target=fn,args=args,daemon=True).start()
    def finish_error(self,msg):self.busy=False;self.set_status(msg,RED)

    # Coin list, scanner categories and sorting
    def load_coins(self,*_):
        if self.busy:return
        self.busy=True;self.set_status('در حال دریافت فهرست ارزها...');self.worker(self._coins_worker)
    def _coins_worker(self):
        try:d=self.request('/api/coins');Clock.schedule_once(lambda dt:self.show_coins(d),0)
        except Exception as e:Clock.schedule_once(lambda dt:self.finish_error('خطا در دریافت ارزها: '+str(e)[:120]),0)
    def show_coins(self,d):
        self.busy=False;self.coins=d.get('coins',[]);self.filtered=list(self.coins);self.render_page(True);self.set_status(f"{len(self.coins)} ارز دریافت شد؛ برای دسته‌بندی تحلیل بازار را اجرا کن.",GREEN)
    def filter_coins(self,*_):
        self.apply_filters()
    def scan_market(self,*_):
        if self.busy:return
        self.busy=True;self.set_status('در حال تحلیل دسته‌بندی بازار؛ ممکن است کمی زمان ببرد...')
        self.worker(self._scan_worker)
    def _scan_worker(self):
        try:d=self.request('/api/scan');Clock.schedule_once(lambda dt:self.show_scan(d),0)
        except Exception as e:Clock.schedule_once(lambda dt:self.finish_error('تحلیل دسته‌بندی ناموفق: '+str(e)[:120]),0)
    def show_scan(self,d):
        self.busy=False;self.signal_map={x.get('symbol'):x for x in d.get('signals',[])}
        self.filter_coins();self.set_status(f"دسته‌بندی {len(self.signal_map)} ارز آماده شد.",GREEN)
    def set_category(self,cat):
        self.category=cat;self.apply_filters()
    def sort_by(self,key):
        self.sort_key=key;self.apply_filters()
    def apply_filters(self):
        q=self.search.text.strip().lower();rows=list(self.coins)
        if q:rows=[c for c in rows if q in c.get('name','').lower() or q in c.get('symbol','').lower()]
        cat=getattr(self,'category','ALL')
        if cat!='ALL':
            rows=[c for c in rows if self.signal_map.get(c.get('symbol','').upper()+'USDT',{}).get('signal','WAIT')==cat]
        key=getattr(self,'sort_key','market_cap')
        def val(c):
            v=c.get({'growth':'change_24h','decline':'change_24h','volume':'volume_24h','market_cap':'market_cap'}[key])
            try:return float(v or 0)
            except Exception:return 0
        rows.sort(key=val,reverse=(key!='decline'))
        self.filtered=rows;self.render_page(True)
    def render_controls(self):
        self.add_button('اسکن و دسته‌بندی ۲۰۰ ارز',YELLOW,(.04,.04,.04,1),38,fn=self.scan_market)
        row=BoxLayout(size_hint_y=None,height=dp(36),spacing=dp(4))
        for label,cat in [('همه','ALL'),('فرصت خرید','BUY'),('فرصت فروش','SELL'),('منتظر بمان','WAIT')]:
            b=self.button(label,PANEL,GREEN if cat=='BUY' else RED if cat=='SELL' else YELLOW if cat=='WAIT' else WHITE);b.bind(on_press=lambda *_ , x=cat:self.set_category(x));row.add_widget(b)
        self.items.add_widget(row)
        row2=BoxLayout(size_hint_y=None,height=dp(36),spacing=dp(4))
        for label,key in [('بیشترین رشد','growth'),('بیشترین نزول','decline'),('حجم معاملات','volume'),('ارزش بازار','market_cap')]:
            b=self.button(label,PANEL,YELLOW);b.bind(on_press=lambda *_ , x=key:self.sort_by(x));row2.add_widget(b)
        self.items.add_widget(row2)
    def render_page(self,reset=False):
        if reset:
            self.items.clear_widgets();self.visible_count=0;self.render_controls()
        if getattr(self,'more_button',None) and self.more_button.parent is self.items:self.items.remove_widget(self.more_button)
        batch=self.filtered[self.visible_count:self.visible_count+self.page_size]
        for c in batch:self.add_coin_card(c)
        self.visible_count+=len(batch);self.more_button=None
        if self.visible_count<len(self.filtered):
            b=self.button('نمایش ارزهای بیشتر',YELLOW,(.04,.04,.04,1));b.size_hint_y=None;b.height=dp(40);b.bind(on_press=lambda *_:self.render_page());self.more_button=b;self.items.add_widget(b)
    def add_coin_card(self,c):
        row=BoxLayout(size_hint_y=None,height=dp(75),padding=dp(4),spacing=dp(5))
        if c.get('image'):row.add_widget(AsyncImage(source=c['image'],size_hint=(None,None),size=(dp(38),dp(38))))
        labels=BoxLayout(orientation='vertical')
        labels.add_widget(Label(text=fa(f"{c.get('name','')} ({c.get('symbol','')})"),font_name=FONT_NAME,color=WHITE,font_size=sp(10),halign='right'))
        try:ch=float(c.get('change_24h'));ct=f'{ch:+.2f}%';col=GREEN if ch>=0 else RED
        except Exception:ct='—';col=MUTED
        labels.add_widget(Label(text=fa(f"قیمت {money(c.get('price'))} | تغییر ۲۴ساعته {ct}"),font_name=FONT_NAME,color=col,font_size=sp(9),halign='right'))
        scan=self.signal_map.get(c.get('symbol','').upper()+'USDT')
        sig=scan.get('signal') if scan else None
        st={'BUY':'فرصت خرید','SELL':'فرصت فروش','WAIT':'منتظر بمان'}.get(sig,'تحلیل نشده')
        sc=GREEN if sig=='BUY' else RED if sig=='SELL' else YELLOW if sig=='WAIT' else MUTED
        labels.add_widget(Label(text=fa('وضعیت: '+st),font_name=FONT_NAME,color=sc,font_size=sp(9),halign='right'))
        row.add_widget(labels);b=self.button('تحلیل',YELLOW,(.04,.04,.04,1));b.size_hint_x=None;b.width=dp(55);b.bind(on_press=lambda *_ , coin=c:self.analyze_coin(coin));row.add_widget(b);self.items.add_widget(row)
    def analyze_coin(self,c):
        if self.busy:return
        self.busy=True;self.selected_coin=c;self.set_status('در حال تحلیل '+c.get('name',''));self.worker(self._analysis_worker,c)
    def _analysis_worker(self,c):
        try:d=self.request('/api/analysis/'+c.get('symbol','').upper()+'USDT');Clock.schedule_once(lambda dt:self.show_analysis(d,c),0)
        except Exception as e:Clock.schedule_once(lambda dt:self.finish_error('تحلیل ناموفق: '+str(e)[:120]),0)
    def show_analysis(self,x,c):
        self.busy=False
        if x.get('error'):self.set_status(x['error'],RED);return
        self.items.clear_widgets();sig=x.get('signal','WAIT');col=GREEN if sig=='BUY' else RED if sig=='SELL' else YELLOW
        self.add_label(f"{c.get('name')} ({c.get('symbol')})",WHITE,16)
        self.add_label('وضعیت: '+x.get('signal_fa',{'BUY':'فرصت خرید','SELL':'فرصت فروش','WAIT':'منتظر بمان'}.get(sig,'منتظر بمان')),col,14)
        chart=PriceChart(x.get('prices',[]),x.get('ema20_series',[]),x.get('ema50_series',[]),size_hint_y=None,height=dp(170));self.items.add_widget(chart)
        self.add_label('نمودار قیمت آبی | EMA20 زرد | EMA50 سبز',MUTED,9)
        self.add_label(f"قیمت: {money(x.get('price'))} | امتیاز: {x.get('score','—')}/100\nRSI: {x.get('rsi','—')} | EMA20: {money(x.get('ema20'))}\nEMA50: {money(x.get('ema50'))} | MACD: {x.get('macd','—')}",WHITE,10)
        self.add_label('دلیل تحلیل:',YELLOW,11);self.add_label(x.get('reason','دلیل کافی از داده‌های فعلی استخراج نشد.'),WHITE,10)
        for f in x.get('factors',[]):
            self.add_label(('✓ ' if f.get('positive') else '• ')+f.get('text',''),GREEN if f.get('positive') else RED,9)
        self.add_label('مبلغ خرید آزمایشی (USDT)',YELLOW,10);self.amount_input=field('مثلاً 100','100');self.items.add_widget(self.amount_input)
        self.add_button('ثبت خرید آزمایشی',YELLOW,(.04,.04,.04,1),43).bind(on_press=lambda *_:self.paper_buy(x['symbol']))
        self.add_button('فروش از دارایی‌های این ارز',RED,WHITE,40).bind(on_press=lambda *_:self.load_wallet())
        self.add_button('تنظیمات کارمزد',PANEL,YELLOW,38).bind(on_press=self.load_fee_settings)
        self.add_button('بازگشت به فهرست ارزها',PANEL,WHITE,38).bind(on_press=lambda *_:self.render_page(True))
        self.set_status('تحلیل آماده است؛ سیگنال راهنماست و تضمین سود نیست.',GREEN)

    # Wallet and partial sales
    def refresh_wallet_summary(self,*_):self.worker(self._wallet_summary_worker)
    def _wallet_summary_worker(self):
        try:d=self.request('/api/wallet/demo');Clock.schedule_once(lambda dt:self.show_wallet_summary(d),0)
        except Exception as e:Clock.schedule_once(lambda dt:self.set_status('خطای کیف پول: '+str(e)[:110],RED),0)
    def show_wallet_summary(self,d):
        self.wallet_data=d;self.buy_fee=float(d.get('buy_fee_rate',self.buy_fee));self.sell_fee=float(d.get('sell_fee_rate',self.sell_fee))
        self.balance.text=fa(f"موجودی: {float(d.get('balance',0)):,.2f} USDT")
    def load_wallet(self,*_):self.worker(self._wallet_page_worker)
    def _wallet_page_worker(self):
        try:d=self.request('/api/wallet/demo');Clock.schedule_once(lambda dt:self.show_wallet_page(d),0)
        except Exception as e:Clock.schedule_once(lambda dt:self.set_status('خطای کیف پول: '+str(e)[:110],RED),0)
    def show_wallet_page(self,d):
        self.wallet_data=d;self.buy_fee=float(d.get('buy_fee_rate',self.buy_fee));self.sell_fee=float(d.get('sell_fee_rate',self.sell_fee))
        self.balance.text=fa(f"موجودی: {float(d.get('balance',0)):,.2f} USDT")
        self.items.clear_widgets();self.add_label('کیف پول آزمایشی',YELLOW,16)
        self.add_label(f"موجودی قابل استفاده: {money(d.get('balance'))} USDT",GREEN,13)
        positions=d.get('open_positions',[])
        if not positions:self.add_label('هنوز دارایی بازی ثبت نشده است.',MUTED,11)
        coinmap={x.get('symbol','').upper():x for x in self.coins}
        for pos in positions:
            sym=str(pos.get('symbol','')).replace('USDT','');coin=coinmap.get(sym,{})
            row=BoxLayout(size_hint_y=None,height=dp(55),spacing=dp(6))
            if coin.get('image'):row.add_widget(AsyncImage(source=coin['image'],size_hint=(None,None),size=(dp(38),dp(38))))
            row.add_widget(Label(text=fa(f"{coin.get('name',sym)} ({sym})"),font_name=FONT_NAME,color=WHITE,font_size=sp(11),halign='right'))
            self.items.add_widget(row)
            qty=float(pos.get('remaining_qty') or pos.get('qty') or 0);pnl=pos.get('unrealized_pnl');pc=GREEN if (pnl or 0)>=0 else RED
            self.add_label(f"موجودی: {qty:.10g} | خرید: {money(pos.get('entry'))}\nقیمت فعلی: {money(pos.get('current_price'))} | ارزش: {money(pos.get('market_value'))}\nسود/زیان باز: {money(pnl)}",pc,10)
            inp=field('مقدار ارز برای فروش',str(qty));self.items.add_widget(inp)
            self.add_label('انتخاب سریع درصد فروش',MUTED,9)
            pctrow=BoxLayout(size_hint_y=None,height=dp(34),spacing=dp(4))
            for pct in (25,50,75,100):
                b=self.button(f'{pct}%',PANEL,YELLOW);b.bind(on_press=lambda *_ , w=inp,q=qty,k=pct:setattr(w,'text',str(q*k/100)));pctrow.add_widget(b)
            self.items.add_widget(pctrow)
            b=self.button('فروش مقدار واردشده',RED,WHITE);b.size_hint_y=None;b.height=dp(40);b.bind(on_press=lambda *_ , pid=pos['id'],w=inp,q=qty:self.sell_position(pid,w,q));self.items.add_widget(b)
        self.add_button('تاریخچه معاملات',PANEL,YELLOW,38).bind(on_press=self.load_history)
        self.add_button('تنظیمات کارمزد (منوی مستقل)',PANEL,YELLOW,38).bind(on_press=self.load_fee_settings)
        self.add_button('بازگشت به فهرست ارزها',PANEL,WHITE,38).bind(on_press=lambda *_:self.load_coins())
        self.set_status('کیف پول به‌روزرسانی شد',GREEN)
    def sell_position(self,pid,widget,available):
        try:qty=float(widget.text.strip().replace(',','.'))
        except Exception:self.set_status('مقدار فروش معتبر نیست',RED);return
        if qty<=0 or qty>available+max(1e-12,available*1e-9):
            self.set_status(f'مقدار فروش باید بین صفر و {available:.10g} باشد.',RED);return
        self.set_status('در حال ثبت فروش آزمایشی...');self.worker(self._sell_worker,pid,qty,self.sell_fee)
    def _sell_worker(self,pid,qty,fr):
        try:r=self.request('/api/paper/sell','POST',{'user_id':'demo','position_id':pid,'quantity':qty,'fee_rate':fr});Clock.schedule_once(lambda dt:self.sell_done(r),0)
        except Exception as e:Clock.schedule_once(lambda dt:self.set_status('فروش انجام نشد: '+str(e)[:130],RED),0)
    def sell_done(self,r):
        self.set_status(f"فروش ثبت شد | فروخته‌شده: {r.get('quantity_sold')} | باقی‌مانده: {r.get('remaining_quantity')} | کارمزد: {money(r.get('fee'))}",GREEN);self.load_wallet()

    # Independent fee settings menu, not embedded in wallet
    def load_fee_settings(self,*_):
        self.worker(self._fee_worker)
    def _fee_worker(self):
        try:d=self.request('/api/settings/fees/demo');Clock.schedule_once(lambda dt:self.show_fee_settings(d),0)
        except Exception as e:Clock.schedule_once(lambda dt:self.set_status('خطای تنظیمات کارمزد: '+str(e)[:100],RED),0)
    def show_fee_settings(self,d):
        self.buy_fee=float(d.get('buy_fee_rate',self.buy_fee));self.sell_fee=float(d.get('sell_fee_rate',self.sell_fee))
        self.items.clear_widgets();self.add_label('تنظیمات مستقل کارمزد معاملات',YELLOW,16)
        self.add_label('این بخش جدا از کیف پول است. مقدار بین صفر تا ۵ درصد قابل تنظیم است.',MUTED,10)
        self.add_label('کارمزد خرید (%)',YELLOW,11);self.buy_fee_input=field('مثلاً 0.1',f'{self.buy_fee*100:g}');self.items.add_widget(self.buy_fee_input)
        self.add_label('کارمزد فروش (%)',YELLOW,11);self.sell_fee_input=field('مثلاً 0.1',f'{self.sell_fee*100:g}');self.items.add_widget(self.sell_fee_input)
        self.add_button('ذخیره تنظیمات کارمزد',YELLOW,(.04,.04,.04,1),43).bind(on_press=self.save_fee_settings)
        self.add_button('بازگشت به کیف پول',PANEL,WHITE,38).bind(on_press=self.load_wallet)
        self.add_button('بازگشت به فهرست ارزها',PANEL,WHITE,38).bind(on_press=self.load_coins)
    def save_fee_settings(self,*_):
        try:
            bf=float(self.buy_fee_input.text.strip().replace(',','.'))/100;sf=float(self.sell_fee_input.text.strip().replace(',','.'))/100
            if not (0<=bf<=.05 and 0<=sf<=.05):raise ValueError('هر کارمزد باید بین صفر تا ۵ درصد باشد.')
        except Exception as e:self.set_status(str(e),RED);return
        self.set_status('در حال ذخیره کارمزد...');self.worker(self._save_fee_worker,bf,sf)
    def _save_fee_worker(self,bf,sf):
        try:d=self.request('/api/settings/fees/demo','POST',{'buy_fee_rate':bf,'sell_fee_rate':sf});Clock.schedule_once(lambda dt:self.fee_saved(d),0)
        except Exception as e:Clock.schedule_once(lambda dt:self.set_status('ذخیره کارمزد ناموفق: '+str(e)[:120],RED),0)
    def fee_saved(self,d):
        self.buy_fee=float(d['buy_fee_rate']);self.sell_fee=float(d['sell_fee_rate']);self.set_status(f"کارمزد ذخیره شد | خرید {self.buy_fee*100:g}% و فروش {self.sell_fee*100:g}%",GREEN)

    # Paper buys and history
    def paper_buy(self,symbol):
        try:amount=float(self.amount_input.text.strip().replace(',','').replace('،','.'))
        except Exception:self.set_status('مبلغ خرید معتبر نیست.',RED);return
        if amount<=0:self.set_status('مبلغ خرید باید بیشتر از صفر باشد.',RED);return
        available=float(self.wallet_data.get('balance',0)) if getattr(self,'wallet_data',None) else 0
        total=amount*(1+self.buy_fee)
        if available and total>available+1e-9:
            self.set_status(f'موجودی کافی نیست؛ با کارمزد، حداکثر مبلغ خرید حدود {available/(1+self.buy_fee):.2f} USDT است.',RED);return
        self.set_status('در حال ثبت خرید آزمایشی...');self.worker(self._buy_worker,symbol,amount,self.buy_fee)
    def _buy_worker(self,symbol,amount,fr):
        try:r=self.request('/api/paper/buy','POST',{'user_id':'demo','symbol':symbol,'quote_amount':amount,'fee_rate':fr});Clock.schedule_once(lambda dt:self.buy_done(r),0)
        except Exception as e:Clock.schedule_once(lambda dt:self.set_status('خرید انجام نشد: '+str(e)[:130],RED),0)
    def buy_done(self,r):
        self.set_status(f"خرید ثبت شد | مقدار ارز: {r.get('quantity')} | کارمزد: {money(r.get('fee'))}",GREEN);self.load_wallet()
    def load_history(self,*_):self.worker(self._history_worker)
    def _history_worker(self):
        try:d=self.request('/api/trades/demo');Clock.schedule_once(lambda dt:self.show_history(d),0)
        except Exception as e:Clock.schedule_once(lambda dt:self.set_status('خطای تاریخچه: '+str(e)[:100],RED),0)
    def show_history(self,d):
        self.items.clear_widgets();self.add_label('تاریخچه ۱۰۰ معامله اخیر',YELLOW,15)
        for t in d.get('trades',[]):self.add_label(f"{t.get('side')} | {t.get('symbol')} | مقدار: {float(t.get('qty',0)):.8g}\nقیمت: {money(t.get('price'))} | کارمزد: {money(t.get('fee'))} | سود/زیان: {money(t.get('pnl'))}",WHITE,10)
        self.add_button('بازگشت به کیف پول',PANEL,WHITE,40).bind(on_press=self.load_wallet)

if __name__=='__main__':RadarApp().run()
