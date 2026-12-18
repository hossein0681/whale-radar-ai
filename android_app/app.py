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
if os.path.exists(FONT_PATH): LabelBase.register(name='Vazirmatn',fn_regular=FONT_PATH); FONT_NAME='Vazirmatn'
def fa(v):
    s=str(v)
    try: return get_display(arabic_reshaper.reshape(s))
    except Exception: return s
def money(v):
    try: return f"${float(v):,.6f}" if abs(float(v))<1 else f"${float(v):,.2f}"
    except Exception: return '—'
def field(hint, value=''):
    return TextInput(text=str(value),hint_text=fa(hint),multiline=False,size_hint_y=None,height=dp(42),font_name=FONT_NAME,font_size=sp(12),background_color=PANEL,foreground_color=WHITE,cursor_color=YELLOW)

class PriceChart(Widget):
    def __init__(self, prices, e20, e50, **kw):
        super().__init__(**kw); self.prices=prices or []; self.e20=e20 or []; self.e50=e50 or []; self.bind(pos=self.draw,size=self.draw); Clock.schedule_once(self.draw,0)
    def draw(self,*_):
        self.canvas.clear()
        if len(self.prices)<2 or self.width<5 or self.height<5: return
        vals=self.prices+self.e20+self.e50; lo=min(vals); hi=max(vals); span=max(hi-lo,abs(hi)*.00001,1e-12); pad=dp(8)
        def pts(seq):
            n=len(self.prices); out=[]
            for i,v in enumerate(seq[-n:]): out.extend([self.x+pad+(self.width-2*pad)*i/max(1,n-1),self.y+pad+(self.height-2*pad)*(float(v)-lo)/span])
            return out
        with self.canvas:
            Color(.25,.65,1,1); Line(points=pts(self.prices),width=dp(1.7))
            Color(1,.75,.12,1); Line(points=pts(self.e20),width=dp(1.2))
            Color(.25,.85,.55,1); Line(points=pts(self.e50),width=dp(1.2))

class RadarApp(App):
    def build(self):
        Window.clearcolor=BG; self.busy=False; self.coins=[]; self.filtered=[]; self.page_size=30; self.visible_count=0; self.selected_coin=None; self.buy_fee=.001; self.sell_fee=.001; self.fee_loaded=False
        self.root=BoxLayout(orientation='vertical',padding=[dp(10),dp(8),dp(10),dp(25)],spacing=dp(6))
        self.header=Label(text='[b]WHALE RADAR AI PRO[/b]',markup=True,font_name=FONT_NAME,color=YELLOW,font_size=sp(20),size_hint_y=None,height=dp(34)); self.root.add_widget(self.header)
        nav=BoxLayout(size_hint_y=None,height=dp(42),spacing=dp(6))
        self.coins_btn=self.button('فهرست ارزها',YELLOW,(.04,.04,.04,1)); self.coins_btn.bind(on_press=self.load_coins)
        self.wallet_btn=self.button('کیف پول',PANEL,WHITE); self.wallet_btn.bind(on_press=self.load_wallet)
        nav.add_widget(self.coins_btn); nav.add_widget(self.wallet_btn); self.root.add_widget(nav)
        self.balance=Label(text=fa('در حال اتصال...'),font_name=FONT_NAME,color=GREEN,font_size=sp(11),size_hint_y=None,height=dp(28),halign='right'); self.root.add_widget(self.balance)
        self.search=field('جست‌وجوی نام یا نماد ارز...'); self.search.bind(text=self.filter_coins); self.root.add_widget(self.search)
        self.status=Label(text=fa(''),font_name=FONT_NAME,color=MUTED,font_size=sp(10),size_hint_y=None,height=dp(27),halign='right'); self.root.add_widget(self.status)
        self.scroll=ScrollView(do_scroll_x=False); self.items=GridLayout(cols=1,spacing=dp(7),size_hint_y=None,padding=[0,0,0,dp(15)]); self.items.bind(minimum_height=self.items.setter('height')); self.scroll.add_widget(self.items); self.root.add_widget(self.scroll)
        self.load_wallet(); self.load_coins(); return self.root
    def button(self,text,bg=PANEL,fg=WHITE): return Button(text=fa(text),font_name=FONT_NAME,font_size=sp(11),background_normal='',background_color=bg,color=fg)
    def request(self,path,method='GET',payload=None):
        r=requests.request(method,API_BASE.rstrip('/')+path,json=payload,timeout=45); r.raise_for_status(); return r.json()
    def set_status(self,t,c=MUTED): self.status.text=fa(t); self.status.color=c
    def worker(self,fn,*args): threading.Thread(target=fn,args=args,daemon=True).start()
    def load_wallet(self,*_): self.worker(self._wallet_worker)
    def _wallet_worker(self):
        try: d=self.request('/api/wallet/demo'); Clock.schedule_once(lambda dt:self.show_wallet(d),0)
        except Exception as e: Clock.schedule_once(lambda dt:self.set_status('خطای کیف پول: '+str(e)[:100],RED),0)
    def show_wallet(self,d):
        self.wallet_data=d
        if not self.fee_loaded:
            self.buy_fee=float(d.get('buy_fee_rate',.001)); self.sell_fee=float(d.get('sell_fee_rate',.001)); self.fee_loaded=True
        self.balance.text=fa(f"موجودی: {float(d.get('balance',0)):,.2f} USDT")
    def load_coins(self,*_):
        if self.busy:return
        self.busy=True; self.set_status('در حال دریافت فهرست ۲۰۰ ارز...'); self.worker(self._coins_worker)
    def _coins_worker(self):
        try: d=self.request('/api/coins'); Clock.schedule_once(lambda dt:self.show_coins(d),0)
        except Exception as e: Clock.schedule_once(lambda dt:self.finish_error('خطا: '+str(e)[:120]),0)
    def finish_error(self,msg): self.busy=False; self.set_status(msg,RED)
    def filter_coins(self,*_):
        q=self.search.text.strip().lower(); self.filtered=[c for c in self.coins if q in c.get('name','').lower() or q in c.get('symbol','').lower()] if q else list(self.coins); self.render_page(True)
    def show_coins(self,d): self.busy=False; self.coins=d.get('coins',[]); self.filtered=list(self.coins); self.render_page(True); self.set_status(f"{len(self.coins)} ارز دریافت شد",GREEN)
    def render_page(self,reset=False):
        if reset:self.items.clear_widgets(); self.visible_count=0
        if getattr(self,'more_button',None) and self.more_button.parent is self.items:self.items.remove_widget(self.more_button)
        for c in self.filtered[self.visible_count:self.visible_count+self.page_size]: self.add_coin_card(c)
        self.visible_count+=len(self.filtered[self.visible_count:self.visible_count+self.page_size]); self.more_button=None
        if self.visible_count<len(self.filtered):
            b=self.button('نمایش ارزهای بیشتر',YELLOW,(.04,.04,.04,1)); b.size_hint_y=None; b.height=dp(40); b.bind(on_press=lambda *_:self.render_page()); self.more_button=b; self.items.add_widget(b)
    def add_coin_card(self,c):
        row=BoxLayout(size_hint_y=None,height=dp(68),padding=dp(5),spacing=dp(6))
        if c.get('image'): row.add_widget(AsyncImage(source=c['image'],size_hint=(None,None),size=(dp(38),dp(38))))
        labels=BoxLayout(orientation='vertical')
        a=Label(text=f"[b]{c.get('name','')} ({c.get('symbol','')})[/b]",markup=True,font_name=FONT_NAME,color=WHITE,font_size=sp(11),halign='right'); labels.add_widget(a)
        try: ch=float(c.get('change_24h')); ct=f'{ch:+.2f}%'; col=GREEN if ch>=0 else RED
        except Exception: ct='—'; col=MUTED
        labels.add_widget(Label(text=fa(f"قیمت {money(c.get('price'))} | تغییر ۲۴ساعته {ct}"),font_name=FONT_NAME,color=col,font_size=sp(9),halign='right')); row.add_widget(labels)
        b=self.button('تحلیل',YELLOW,(.04,.04,.04,1)); b.size_hint_x=None; b.width=dp(58); b.bind(on_press=lambda *_ , coin=c:self.analyze_coin(coin)); row.add_widget(b); self.items.add_widget(row)
    def analyze_coin(self,c):
        if self.busy:return
        self.busy=True; self.selected_coin=c; self.set_status('در حال تحلیل '+c.get('name','')); self.worker(self._analysis_worker,c)
    def _analysis_worker(self,c):
        try:d=self.request('/api/analysis/'+c.get('symbol','').upper()+'USDT'); Clock.schedule_once(lambda dt:self.show_analysis(d,c),0)
        except Exception as e: Clock.schedule_once(lambda dt:self.finish_error('تحلیل ناموفق: '+str(e)[:120]),0)
    def show_analysis(self,x,c):
        self.busy=False
        if x.get('error'): self.set_status(x['error'],RED); return
        self.items.clear_widgets(); sig=x.get('signal','WAIT'); col=GREEN if sig=='BUY' else RED if sig=='SELL' else YELLOW
        self.add_label(f"{c.get('name')} ({c.get('symbol')})",WHITE,17)
        self.add_label('وضعیت: '+x.get('signal_fa',{'BUY':'فرصت خرید','SELL':'فروش / خروج','WAIT':'منتظر بمان'}.get(sig,'منتظر بمان')),col,14)
        chart=PriceChart(x.get('prices',[]),x.get('ema20_series',[]),x.get('ema50_series',[]),size_hint_y=None,height=dp(175)); self.items.add_widget(chart)
        self.add_label('نمودار قیمت آبی | EMA20 زرد | EMA50 سبز',MUTED,9)
        self.add_label(f"قیمت: {money(x.get('price'))} | امتیاز: {x.get('score','—')}/100\nRSI: {x.get('rsi','—')} | EMA20: {money(x.get('ema20'))}\nEMA50: {money(x.get('ema50'))} | MACD: {x.get('macd','—')}",WHITE,11)
        self.add_label(x.get('reason',''),MUTED,10)
        self.add_label('مبلغ خرید (USDT)',YELLOW,10); self.amount_input=field('مثلاً 100','100'); self.items.add_widget(self.amount_input)
        self.add_label('کارمزد خرید (درصد)',YELLOW,10); self.buy_fee_input=field('مثلاً 0.1',str(self.buy_fee*100)); self.items.add_widget(self.buy_fee_input)
        self.add_label('کارمزد فروش (درصد)',YELLOW,10); self.sell_fee_input=field('مثلاً 0.1',str(self.sell_fee*100)); self.items.add_widget(self.sell_fee_input)
        if sig=='BUY':
            b=self.button('ثبت خرید آزمایشی',YELLOW,(.04,.04,.04,1)); b.size_hint_y=None;b.height=dp(43);b.bind(on_press=lambda *_:self.paper_buy(x['symbol']));self.items.add_widget(b)
        back=self.button('بازگشت به فهرست ارزها'); back.size_hint_y=None;back.height=dp(40);back.bind(on_press=lambda *_:self.render_page(True));self.items.add_widget(back)
        self.set_status('تحلیل و نمودار آماده است؛ داده‌ها نمونه قیمت CoinGecko هستند.',GREEN)
    def add_label(self,t,color=MUTED,size=11):
        l=Label(text=fa(t),font_name=FONT_NAME,color=color,font_size=sp(size),halign='right',valign='middle',size_hint_y=None)
        l.bind(width=lambda o,v:setattr(o,'text_size',(v,None)),texture_size=lambda o,v:setattr(o,'height',max(dp(30),v[1]+dp(8)))); self.items.add_widget(l); return l
    def read_fee(self,widget):
        v=float(widget.text.strip().replace(',','.'))/100
        if not 0<=v<=.05: raise ValueError('کارمزد باید بین صفر تا ۵ درصد باشد')
        return v
    def paper_buy(self,symbol):
        try: amount=float(self.amount_input.text.replace(',','')); fr=self.read_fee(self.buy_fee_input); self.read_fee(self.sell_fee_input)
        except Exception as e:self.set_status(str(e),RED);return
        if amount<=0:self.set_status('مبلغ خرید معتبر نیست',RED);return
        self.buy_fee=fr; self.sell_fee=self.read_fee(self.sell_fee_input); self.set_status('در حال ثبت خرید...'); self.worker(self._buy_worker,symbol,amount,fr)
    def _buy_worker(self,symbol,amount,fr):
        try:r=self.request('/api/paper/buy','POST',{'user_id':'demo','symbol':symbol,'quote_amount':amount,'fee_rate':fr}); Clock.schedule_once(lambda dt:self.trade_done(r,'خرید'),0)
        except Exception as e:Clock.schedule_once(lambda dt:self.finish_error('خطای خرید: '+str(e)[:120]),0)
    def trade_done(self,r,verb):
        if not r.get('ok'):self.set_status(r.get('error','خطای معامله'),RED);return
        self.set_status(f"{verb} ثبت شد | کارمزد: {money(r.get('fee'))}",GREEN); self.load_wallet()
    def show_wallet_page(self,d):
        self.show_wallet(d); self.items.clear_widgets(); self.add_label('کیف پول آزمایشی',YELLOW,16)
        self.add_label(f"موجودی قابل استفاده: {money(d.get('balance'))} USDT",GREEN,13)
        self.add_label('تنظیم کارمزد معاملات (درصد)',YELLOW,11)
        self.add_label('کارمزد خرید',MUTED,9); self.buy_fee_input=field('مثلاً 0.1',f"{self.buy_fee*100:g}"); self.items.add_widget(self.buy_fee_input)
        self.add_label('کارمزد فروش',MUTED,9); self.sell_fee_input=field('مثلاً 0.1',f"{self.sell_fee*100:g}"); self.items.add_widget(self.sell_fee_input)
        save=self.button('ذخیره تنظیم کارمزد برای معاملات بعدی',YELLOW,(.04,.04,.04,1)); save.size_hint_y=None; save.height=dp(38); save.bind(on_press=self.save_fee_settings); self.items.add_widget(save)
        positions=d.get('open_positions',[])
        if not positions:self.add_label('هنوز دارایی بازی ثبت نشده است.',MUTED,11)
        for p in positions:
            pnl=p.get('unrealized_pnl'); pc=GREEN if (pnl or 0)>=0 else RED
            self.add_label(f"{p.get('symbol')} | تعداد: {float(p.get('qty',0)):.8g}\nخرید: {money(p.get('entry'))} | قیمت فعلی: {money(p.get('current_price'))}\nارزش: {money(p.get('market_value'))} | سود/زیان: {money(pnl)}",pc,10)
            b=self.button('فروش این دارایی',RED,WHITE); b.size_hint_y=None;b.height=dp(39);b.bind(on_press=lambda *_ , pid=p['id']:self.sell_position(pid));self.items.add_widget(b)
        h=self.button('تاریخچه معاملات');h.size_hint_y=None;h.height=dp(40);h.bind(on_press=lambda *_:self.load_history());self.items.add_widget(h)
        back=self.button('بازگشت به فهرست ارزها');back.size_hint_y=None;back.height=dp(40);back.bind(on_press=lambda *_:self.render_page(True));self.items.add_widget(back)
        self.set_status('کیف پول به‌روزرسانی شد',GREEN)
    def load_wallet(self,*_): self.worker(self._wallet_page_worker)
    def _wallet_page_worker(self):
        try:d=self.request('/api/wallet/demo');Clock.schedule_once(lambda dt:self.show_wallet_page(d),0)
        except Exception as e:Clock.schedule_once(lambda dt:self.set_status('خطای کیف پول: '+str(e)[:100],RED),0)
    def save_fee_settings(self,*_):
        try:
            self.buy_fee=self.read_fee(self.buy_fee_input); self.sell_fee=self.read_fee(self.sell_fee_input)
            self.set_status(f"کارمزد تنظیم شد | خرید {self.buy_fee*100:g}% | فروش {self.sell_fee*100:g}%",GREEN)
        except Exception as e: self.set_status(str(e),RED)
    def sell_position(self,pid):
        try: fr=self.read_fee(self.sell_fee_input) if hasattr(self,'sell_fee_input') else self.sell_fee
        except Exception as e:self.set_status(str(e),RED);return
        self.sell_fee=fr; self.set_status('در حال فروش آزمایشی...'); self.worker(self._sell_worker,pid,fr)
    def _sell_worker(self,pid,fr):
        try:r=self.request('/api/paper/sell','POST',{'user_id':'demo','position_id':pid,'fee_rate':fr});Clock.schedule_once(lambda dt:self.sell_done(r),0)
        except Exception as e:Clock.schedule_once(lambda dt:self.finish_error('خطای فروش: '+str(e)[:120]),0)
    def sell_done(self,r):
        if not r.get('ok'):self.set_status(r.get('error','خطای فروش'),RED);return
        self.set_status(f"فروش انجام شد | سود/زیان: {money(r.get('pnl'))} | کارمزد: {money(r.get('fee'))}",GREEN);self.load_wallet()
    def load_history(self):self.worker(self._history_worker)
    def _history_worker(self):
        try:d=self.request('/api/trades/demo');Clock.schedule_once(lambda dt:self.show_history(d),0)
        except Exception as e:Clock.schedule_once(lambda dt:self.set_status('خطای تاریخچه: '+str(e)[:100],RED),0)
    def show_history(self,d):
        self.items.clear_widgets();self.add_label('تاریخچه ۱۰۰ معامله اخیر',YELLOW,15)
        for t in d.get('trades',[]):self.add_label(f"{t.get('side')} | {t.get('symbol')} | مقدار: {float(t.get('qty',0)):.7g}\nقیمت: {money(t.get('price'))} | کارمزد: {money(t.get('fee'))} | سود/زیان: {money(t.get('pnl'))}",WHITE,10)
        b=self.button('بازگشت به کیف پول');b.size_hint_y=None;b.height=dp(40);b.bind(on_press=self.load_wallet);self.items.add_widget(b)

if __name__=='__main__': RadarApp().run()
