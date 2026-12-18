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
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.textinput import TextInput
from kivy.uix.scrollview import ScrollView
from kivy.core.window import Window
from kivy.core.text import LabelBase
from kivy.uix.image import AsyncImage
from kivy.uix.widget import Widget
from kivy.graphics import Color, Line, RoundedRectangle

API_BASE='https://whale-radar-ai.onrender.com'
BG=(.018,.024,.038,1); PANEL=(.055,.075,.105,1); YELLOW=(1,.76,.08,1); GREEN=(.15,.78,.48,1); RED=(.95,.28,.30,1); WHITE=(.95,.97,1,1); MUTED=(.68,.73,.80,1)
FONT_PATH=os.path.join(os.path.dirname(os.path.abspath(__file__)),'Vazirmatn-Regular.ttf')
FONT_NAME='Roboto'
# Register Vazirmatn for both explicit app labels and Kivy's default font.
# Supplying every style avoids Kivy falling back to a Latin-only bold/italic face.
if os.path.isfile(FONT_PATH):
    try:
        LabelBase.register(name='Vazirmatn', fn_regular=FONT_PATH, fn_bold=FONT_PATH,
                           fn_italic=FONT_PATH, fn_bolditalic=FONT_PATH)
        LabelBase.register(name='Roboto', fn_regular=FONT_PATH, fn_bold=FONT_PATH,
                           fn_italic=FONT_PATH, fn_bolditalic=FONT_PATH)
        FONT_NAME='Vazirmatn'
    except Exception as font_error:
        print('FONT_LOAD_ERROR:', repr(font_error))
else:
    print('FONT_FILE_MISSING:', FONT_PATH)

def fa(v):
    s=str(v)
    # Keep English tickers, numbers and symbols in natural left-to-right order.
    if not any('\u0600' <= ch <= '\u06ff' or '\u0750' <= ch <= '\u077f' or '\u08a0' <= ch <= '\u08ff' for ch in s):
        return s
    try: return get_display(arabic_reshaper.reshape(s), base_dir='R')
    except Exception: return s

USD_TOMAN_RATE=0.0

def money(v):
    try:
        n=float(v)
        if USD_TOMAN_RATE>0:
            return f"{n*USD_TOMAN_RATE:,.0f} تومان"
        return f"${n:,.6f}" if abs(n)<1 else f"${n:,.2f}"
    except Exception: return '—'

def signed_money(v):
    try:
        n=float(v)
        if USD_TOMAN_RATE>0: return f"{n*USD_TOMAN_RATE:+,.0f} تومان"
        return f"${n:+,.2f}"
    except Exception: return '—'

def field(hint,value=''):
    return TextInput(text=str(value),hint_text=fa(hint),multiline=False,size_hint_y=None,height=42,font_name=FONT_NAME,font_size=sp(12),background_color=PANEL,foreground_color=WHITE,cursor_color=YELLOW)

class CoinCard(ButtonBehavior, BoxLayout):
    """Entire market card opens the selected coin's dedicated analysis page."""
    pass

class CandleChart(Widget):
    def __init__(self,candles,**kw):
        super().__init__(**kw); self.candles=candles or []; self.bind(pos=self.draw,size=self.draw); Clock.schedule_once(self.draw,0)
    def draw(self,*_):
        self.canvas.clear(); data=self.candles[-65:]
        if len(data)<2 or self.width<5 or self.height<5:return
        lo=min(float(c[3]) for c in data); hi=max(float(c[2]) for c in data); span=max(hi-lo,abs(hi)*.00001,1e-12)
        pad=dp(12); ch=self.height-2*pad; cw=self.width-2*pad; step=cw/len(data); bw=max(dp(2),step*.58)
        def yy(v): return self.y+pad+ch*(float(v)-lo)/span
        with self.canvas:
            Color(.12,.16,.22,1)
            for i in range(1,5):
                y=self.y+self.height*i/5; Line(points=[self.x,y,self.right,y],width=dp(.55))
            for i,c in enumerate(data):
                o,h,l,cl=[float(v) for v in c[1:5]]; x=self.x+pad+(i+.5)*step
                if cl>=o: Color(.15,.78,.48,1)
                else: Color(.95,.28,.30,1)
                Line(points=[x,yy(l),x,yy(h)],width=dp(1.1))
                y1=yy(min(o,cl)); y2=yy(max(o,cl)); RoundedRectangle(pos=(x-bw/2,y1),size=(bw,max(dp(2),y2-y1)),radius=[dp(1)])

class RadarApp(App):
    def build(self):
        Window.clearcolor=BG
        self.busy=False;self.exchange_access_token='';self.exchange_id='binance';self.coins=[];self.filtered=[];self.page_size=30;self.visible_count=0;self.signal_map={};self.selected_coin=None
        self.buy_fee=.001;self.sell_fee=.001;self.wallet_data={};self.category='ALL';self.sort_key='market_cap';self.timeframe_days=1
        self.coin_price_labels={};self.position_pnl_labels={};self.live_refresh_busy=False
        self.root=BoxLayout(orientation='vertical',padding=[dp(10),dp(8),dp(10),dp(34)],spacing=dp(6))
        head=BoxLayout(size_hint_y=None,height=dp(62),spacing=dp(8),padding=[dp(5),dp(3)])
        brand=BoxLayout(orientation='vertical',spacing=0)
        brand.add_widget(Label(text='[b]WHALE RADAR [color=ffc51b]AI PRO[/color][/b]',markup=True,font_name=FONT_NAME,font_size=sp(19),color=WHITE,halign='center'))
        brand.add_widget(Label(text=fa('تحلیل هوشمند بازار ارزهای دیجیتال'),font_name=FONT_NAME,font_size=sp(9),color=MUTED))
        head.add_widget(brand);self.root.add_widget(head)
        self.market_line=Label(text=fa('رصد بازار | تحلیل تکنیکال | معاملات آزمایشی'),font_name=FONT_NAME,color=YELLOW,font_size=sp(10),size_hint_y=None,height=dp(25),halign='center')
        self.root.add_widget(self.market_line)
        self.balance=Label(text=fa('در حال اتصال به کیف پول...'),font_name=FONT_NAME,color=GREEN,font_size=sp(11),size_hint_y=None,height=dp(25),halign='center');self.root.add_widget(self.balance)
        self.search=field('جست‌وجوی نام یا نماد ارز...');self.search.bind(text=self.filter_coins);self.root.add_widget(self.search)
        self.status=Label(text=fa(''),font_name=FONT_NAME,color=MUTED,font_size=sp(9),size_hint_y=None,height=dp(23),halign='right');self.root.add_widget(self.status)
        self.scroll=ScrollView(do_scroll_x=False,bar_width=dp(3),scroll_type=['bars','content'])
        self.items=GridLayout(cols=1,spacing=dp(8),size_hint_y=None,padding=[0,dp(3),0,dp(12)]);self.items.bind(minimum_height=self.items.setter('height'));self.scroll.add_widget(self.items);self.root.add_widget(self.scroll)
        # Fixed, thumb-friendly bottom navigation; each destination opens its own view.
        nav=BoxLayout(size_hint_y=None,height=dp(54),spacing=dp(4),padding=[dp(2),dp(3)])
        nav_items=[('کیف پول',self.load_wallet),('فرصت‌ها',self.load_coins),('تحلیل',self.open_selected_analysis),('تاریخچه',self.load_history),('صرافی‌ها',self.load_exchange_settings)]
        self.nav_buttons=[]
        for label,fn in nav_items:
            btn=Button(text=fa(label),font_name=FONT_NAME,font_size=sp(10),halign='center',valign='middle',
                       background_normal='',background_down='',background_color=PANEL,color=WHITE,
                       size_hint_x=1)
            btn.bind(on_press=fn);nav.add_widget(btn);self.nav_buttons.append(btn)
        self.root.add_widget(nav)
        self.refresh_wallet_summary();self.load_coins();Clock.schedule_interval(self._auto_refresh,15);return self.root

    def open_selected_analysis(self,*_):
        if self.selected_coin:self.analyze_coin(self.selected_coin)
        else:self.set_status('ابتدا یک ارز را از فهرست انتخاب کن.',YELLOW)

    def card(self,height=None,padding=10,bg=PANEL):
        box=BoxLayout(orientation='vertical',padding=dp(padding),spacing=dp(5),size_hint_y=None)
        if height is not None:box.height=dp(height)
        else:box.bind(minimum_height=box.setter('height'))
        with box.canvas.before:
            Color(*bg);box._bg=RoundedRectangle(pos=box.pos,size=box.size,radius=[dp(12)])
        box.bind(pos=lambda w,v:setattr(w._bg,'pos',v),size=lambda w,v:setattr(w._bg,'size',v))
        self.items.add_widget(box);return box

    def card_text(self,parent,text,color=WHITE,size=11,bold=False,height=None,align='right'):
        label=Label(text=fa(text),font_name=FONT_NAME,font_size=sp(size),color=color,markup=False,halign=align,valign='middle',size_hint_y=None)
        if bold:label.text='[b]'+fa(text)+'[/b]';label.markup=True
        label.bind(width=lambda w,v:setattr(w,'text_size',(v,None)),texture_size=lambda w,v:setattr(w,'height',max(dp(24),v[1]+dp(5))) if height is None else None)
        if height is not None:label.height=dp(height)
        else:
            label.texture_update();label.height=max(dp(24),label.texture_size[1]+dp(5))
        parent.add_widget(label);return label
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
        headers={'X-Exchange-Access-Token':self.exchange_access_token} if self.exchange_access_token else {};r=requests.request(method,API_BASE.rstrip('/')+path,json=payload,headers=headers,timeout=60)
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
        try:
            self._load_exchange_rate()
            d=self.request('/api/coins');Clock.schedule_once(lambda dt:self.show_coins(d),0)
        except Exception as e:Clock.schedule_once(lambda dt:self.finish_error('خطا در دریافت ارزها: '+str(e)[:120]),0)
    def show_coins(self,d):
        self.busy=False;self.coin_price_labels={};self.coins=d.get('coins',[]);self.filtered=list(self.coins);self.market_line.text=fa(f'فهرست بازار | {len(self.coins)} دارایی قابل بررسی');self.render_page(True);self.set_status(f"{len(self.coins)} ارز دریافت شد؛ قیمت‌ها هر ۱۵ ثانیه تازه می‌شوند.",GREEN)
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
        self.sort_key='growth_probability';self.category='ALL';self.filter_coins()
        count=len(self.signal_map);requested=int(d.get('requested') or 200);errors=int(d.get('errors') or 0)
        self.set_status(f"اسکن هوشمند تمام شد: {count} ارز تحلیل شد از {requested} | خطا: {errors}",GREEN if count else RED)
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
            if key in ('growth_probability','decline_probability'):
                item=self.signal_map.get(c.get('symbol','').upper()+'USDT',{})
                v=item.get(key,0)
            else:
                v=c.get({'growth':'change_24h','decline':'change_24h','volume':'volume_24h','market_cap':'market_cap'}[key])
            try:return float(v or 0)
            except Exception:return 0
        rows.sort(key=val,reverse=(key not in ('decline','decline_probability')))
        self.filtered=rows;self.render_page(True)
    def render_controls(self):
        self.add_button('اسکن هوشمند ۲۰۰ ارز | اخبار + تکنیکال',YELLOW,(.04,.04,.04,1),42,fn=self.scan_market)
        row=BoxLayout(size_hint_y=None,height=36,spacing=dp(4))
        for label,cat in [('همه','ALL'),('فرصت خرید','BUY'),('فرصت فروش','SELL'),('منتظر بمان','WAIT')]:
            b=self.button(label,PANEL,GREEN if cat=='BUY' else RED if cat=='SELL' else YELLOW if cat=='WAIT' else WHITE);b.bind(on_press=lambda *_ , x=cat:self.set_category(x));row.add_widget(b)
        self.items.add_widget(row)
        row2=BoxLayout(size_hint_y=None,height=36,spacing=dp(4))
        for label,key in [('احتمال رشد','growth_probability'),('احتمال ریزش','decline_probability'),('حجم معاملات','volume'),('ارزش بازار','market_cap')]:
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
            b=self.button('نمایش ارزهای بیشتر',YELLOW,(.04,.04,.04,1));b.size_hint_y=None;b.height=40;b.bind(on_press=lambda *_:self.render_page());self.more_button=b;self.items.add_widget(b)
    def add_coin_card(self,c):
        row=CoinCard(size_hint_y=None,height=dp(116),padding=dp(10),spacing=dp(8))
        with row.canvas.before:
            Color(*PANEL); row._bg=RoundedRectangle(pos=row.pos,size=row.size,radius=[dp(13)])
        row.bind(pos=lambda w,v:setattr(w._bg,'pos',v),size=lambda w,v:setattr(w._bg,'size',v))
        if c.get('image'):row.add_widget(AsyncImage(source=c['image'],size_hint=(None,None),size=(dp(40),dp(40))))
        labels=BoxLayout(orientation='vertical',spacing=dp(1))
        labels.add_widget(Label(text=fa(f"{c.get('name','')} ({c.get('symbol','')})"),font_name=FONT_NAME,color=WHITE,font_size=sp(10),halign='right'))
        try:ch=float(c.get('change_24h'));ct=f'{ch:+.2f}%';col=GREEN if ch>=0 else RED
        except Exception:ct='—';col=MUTED
        price_label=Label(text=fa(f"قیمت {money(c.get('price'))} | تغییر ۲۴ساعته {ct}"),font_name=FONT_NAME,color=col,font_size=sp(8),halign='right')
        labels.add_widget(price_label);self.coin_price_labels[str(c.get('symbol','')).upper()]=price_label
        scan=self.signal_map.get(c.get('symbol','').upper()+'USDT')
        sig=scan.get('signal') if scan else None
        st={'BUY':'فرصت صعود','SELL':'ریسک ریزش','WAIT':'نیازمند تأیید'}.get(sig,'تحلیل نشده')
        sc=GREEN if sig=='BUY' else RED if sig=='SELL' else YELLOW if sig=='WAIT' else MUTED
        labels.add_widget(Label(text=fa('وضعیت: '+st),font_name=FONT_NAME,color=sc,font_size=sp(9),halign='right'))
        if scan:
            gp=int(scan.get('growth_probability',scan.get('score',50)) or 0)
            dpct=int(scan.get('decline_probability',100-gp) or 0)
            labels.add_widget(Label(text=fa(f'احتمال برآوردی رشد {gp}% | ریزش {dpct}% | امتیاز {scan.get("score",gp)}/100'),font_name=FONT_NAME,color=sc,font_size=sp(8),halign='right'))
            headlines=scan.get('news_headlines') or []
            news_text=('خبر: '+headlines[0][:65]) if headlines else 'خبر مرتبط کافی پیدا نشد؛ امتیاز خبر خنثی است'
            labels.add_widget(Label(text=fa(news_text),font_name=FONT_NAME,color=MUTED,font_size=sp(7),halign='right'))
        row.add_widget(labels)
        hint=Label(text=fa('مشاهده\nتحلیل  ›'),font_name=FONT_NAME,color=YELLOW,font_size=sp(9),halign='center',valign='middle',size_hint_x=None,width=dp(54))
        row.add_widget(hint)
        row.bind(on_press=lambda *_ , coin=c:self.analyze_coin(coin))
        self.items.add_widget(row)
    def analyze_coin(self,c):
        if self.busy:return
        self.busy=True;self.selected_coin=c;self.set_status('در حال تحلیل '+c.get('name',''));self.worker(self._analysis_worker,c,getattr(self,'timeframe_days',1))
    def _analysis_worker(self,c,days=1):
        try:d=self.request('/api/analysis/'+c.get('symbol','').upper()+'USDT?days='+str(days));Clock.schedule_once(lambda dt:self.show_analysis(d,c),0)
        except Exception as e:Clock.schedule_once(lambda dt:self.finish_error('تحلیل ناموفق: '+str(e)[:120]),0)
    def show_analysis(self,x,c):
        self.busy=False
        if x.get('error'):self.set_status(x['error'],RED);return
        self.items.clear_widgets();self.scroll.scroll_y=1;sig=x.get('signal','WAIT');col=GREEN if sig=='BUY' else RED if sig=='SELL' else YELLOW
        status={'BUY':'فرصت خرید','SELL':'فرصت فروش','WAIT':'منتظر بمان'}.get(sig,'منتظر بمان')
        name=f"{c.get('name','')} ({c.get('symbol','')})"
        price=x.get('price'); score=x.get('score','—'); rsi=x.get('rsi','—'); macd=x.get('macd','—')
        # Real market summary cards, sourced from the selected coin's market-list data.
        summary=self.card(height=76,padding=7)
        sr=BoxLayout(size_hint_y=None,height=dp(58),spacing=dp(4))
        try: change=float(c.get('change_24h') or 0); change_text=f'{change:+.2f}%'; change_color=GREEN if change>=0 else RED
        except Exception: change_text='—'; change_color=MUTED
        for title,value,clr in [('تغییر ۲۴ ساعت',change_text,change_color),('حجم ۲۴ ساعت',money(c.get('volume_24h')),WHITE),('ارزش بازار',money(c.get('market_cap')),YELLOW)]:
            cell=BoxLayout(orientation='vertical',spacing=dp(2))
            self.card_text(cell,title,MUTED,8,height=21,align='center')
            self.card_text(cell,value,clr,9,True,height=27,align='center')
            sr.add_widget(cell)
        summary.add_widget(sr)
        hero=self.card(height=112,padding=12,bg=(.055,.10,.12,1) if sig=='BUY' else (.12,.055,.07,1) if sig=='SELL' else (.12,.10,.045,1))
        coinrow=BoxLayout(size_hint_y=None,height=dp(82),spacing=dp(10))
        if c.get('image'):
            coinrow.add_widget(AsyncImage(source=c['image'],size_hint=(None,None),size=(dp(52),dp(52))))
        details=BoxLayout(orientation='vertical',spacing=dp(2))
        self.card_text(details,name,WHITE,16,True,31)
        self.card_text(details,status,col,15,True,29)
        self.card_text(details,'سیگنال راهنماست و تضمین سود نیست',MUTED,8,height=18)
        coinrow.add_widget(details);hero.add_widget(coinrow)
        metrics=self.card(height=104,padding=8)
        row=BoxLayout(size_hint_y=None,height=dp(76),spacing=dp(5))
        for title,value,clr in [('قیمت فعلی',money(price),WHITE),('امتیاز تحلیل',f'{score}/100',YELLOW),('تغییر روند',status,col)]:
            cell=BoxLayout(orientation='vertical',padding=dp(5),spacing=dp(4))
            self.card_text(cell,title,MUTED,9,height=24,align='center')
            self.card_text(cell,value,clr,11,True,height=32,align='center')
            row.add_widget(cell)
        metrics.add_widget(row)
        self.card_text(self.items,'نمودار و بازه زمانی تحلیل',YELLOW,12,True,height=28)
        tfrow=BoxLayout(size_hint_y=None,height=dp(38),spacing=dp(4))
        for label,days in [('۱ روز',1),('۷ روز',7),('۱۴ روز',14),('۳۰ روز',30),('۹۰ روز',90),('۱۸۰ روز',180),('۱ سال',365)]:
            b=self.button(label,YELLOW if getattr(self,'timeframe_days',1)==days else PANEL,(.04,.04,.04,1) if getattr(self,'timeframe_days',1)==days else WHITE)
            b.bind(on_press=lambda *_ , d=days:self.change_timeframe(d));tfrow.add_widget(b)
        self.items.add_widget(tfrow)
        chartbox=self.card(height=210,padding=6,bg=(.025,.035,.052,1))
        chart=CandleChart(x.get('candles',[]),size_hint_y=None,height=dp(165));chartbox.add_widget(chart)
        self.card_text(chartbox,'کندل سبز: صعودی  |  کندل قرمز: نزولی',MUTED,9,height=22,align='center')
        self.card_text(self.items,'شاخص‌های تکنیکال',YELLOW,12,True,height=28)
        ind=self.card(height=92,padding=8)
        ir=BoxLayout(size_hint_y=None,height=dp(68),spacing=dp(6))
        for title,value,clr in [('RSI (14)',str(rsi),YELLOW),('EMA20',money(x.get('ema20')),WHITE),('EMA50',money(x.get('ema50')),GREEN)]:
            cell=BoxLayout(orientation='vertical',spacing=dp(3))
            self.card_text(cell,title,MUTED,9,height=23,align='center')
            self.card_text(cell,value,clr,10,True,height=30,align='center')
            ir.add_widget(cell)
        ind.add_widget(ir)
        mac=self.card(height=58,padding=8)
        try:
            macd_value=float(macd)
            macd_color=GREEN if macd_value>=0 else RED
        except (TypeError,ValueError,OverflowError):
            macd_color=MUTED
        self.card_text(mac,f'MACD: {macd}',macd_color,12,True,height=36,align='center')

        reason=self.card(padding=11,bg=(.035,.105,.075,1) if sig=='BUY' else (.11,.045,.055,1) if sig=='SELL' else (.10,.085,.035,1))
        self.card_text(reason,'دلیل پیشنهاد تحلیل',col,13,True,height=30)
        self.card_text(reason,x.get('reason','دلیل کافی از داده‌های فعلی استخراج نشد.'),WHITE,11,height=None)
        factors=x.get('factors',[])
        if factors:
            self.card_text(reason,'بررسی اندیکاتورها',YELLOW,10,True,height=25)
            for f in factors:
                positive=bool(f.get('positive'))
                self.card_text(reason,('تأیید | ' if positive else 'هشدار | ')+f.get('text',''),GREEN if positive else RED,10,height=None)
        else:
            self.card_text(reason,'جزئیات تأیید اندیکاتورها در داده دریافتی موجود نیست.',MUTED,9,height=25)

        extra=[]
        if x.get('support') is not None:extra.append(('حمایت',money(x.get('support')),GREEN))
        if x.get('resistance') is not None:extra.append(('مقاومت',money(x.get('resistance')),RED))
        if extra:
            levels=self.card(height=74,padding=8)
            rr=BoxLayout(size_hint_y=None,height=dp(52),spacing=dp(5))
            for t,v,cl in extra:
                cell=BoxLayout(orientation='vertical')
                self.card_text(cell,t,MUTED,9,height=22,align='center');self.card_text(cell,v,cl,11,True,height=26,align='center');rr.add_widget(cell)
            levels.add_widget(rr)

        self.card_text(self.items,'خرید و فروش آزمایشی',YELLOW,12,True,height=28)
        trade=self.card(height=150,padding=10)
        self.card_text(trade,'مبلغ خرید (تومان)',MUTED,10,height=22)
        self.amount_input=field('مثلاً ۵۰۰۰۰۰۰ تومان','5000000');trade.add_widget(self.amount_input)
        actions=BoxLayout(size_hint_y=None,height=dp(44),spacing=dp(7))
        buy=self.button('خرید آزمایشی',GREEN,(.02,.04,.03,1));buy.bind(on_press=lambda *_:self.paper_buy(x['symbol']))
        sell=self.button('فروش دارایی',RED,WHITE);sell.bind(on_press=lambda *_:self.load_wallet())
        actions.add_widget(buy);actions.add_widget(sell);trade.add_widget(actions)
        self.add_button('بازگشت به فرصت‌های بازار',PANEL,YELLOW,42).bind(on_press=lambda *_:self.load_coins())
        self.set_status('تحلیل کندلی آماده است | بازه انتخابی اعمال شد',GREEN)

    def change_timeframe(self,days):
        if not self.selected_coin:return
        self.timeframe_days=days
        self.analyze_coin(self.selected_coin)


    def _auto_refresh(self,dt):
        if self.live_refresh_busy or not getattr(self,'root',None): return
        self.live_refresh_busy=True
        self.worker(self._live_refresh_worker)
    def _live_refresh_worker(self):
        try:
            coins=self.request('/api/coins')
            wallet=self.request('/api/wallet/demo')
            Clock.schedule_once(lambda dt:self._apply_live_data(coins,wallet),0)
        except Exception as e:
            Clock.schedule_once(lambda dt:self._live_refresh_failed(),0)
    def _live_refresh_failed(self):
        self.live_refresh_busy=False
    def _apply_live_data(self,coins,wallet):
        global USD_TOMAN_RATE
        self.live_refresh_busy=False
        rate=float(wallet.get('usd_toman_rate') or 0)
        if rate>0:
            USD_TOMAN_RATE=rate;self.usd_toman_rate=rate
        rows=coins.get('coins',[])
        by_symbol={str(c.get('symbol','')).upper():c for c in rows}
        for c in self.coins:
            fresh=by_symbol.get(str(c.get('symbol','')).upper())
            if fresh:c.update(fresh)
        for symbol,label in list(self.coin_price_labels.items()):
            c=by_symbol.get(symbol)
            if c:
                try:
                    ch=float(c.get('change_24h') or 0); color=GREEN if ch>=0 else RED
                    label.text=fa(f"قیمت {money(c.get('price'))} | تغییر ۲۴ساعته {ch:+.2f}%")
                    label.color=color
                except Exception: pass
        self.wallet_data=wallet
        self.buy_fee=float(wallet.get('buy_fee_rate',self.buy_fee));self.sell_fee=float(wallet.get('sell_fee_rate',self.sell_fee))
        self.balance.text=fa(f"موجودی: {money(wallet.get('balance',0))}")
        for pos in wallet.get('open_positions',[]):
            label=self.position_pnl_labels.get(str(pos.get('id')))
            if label:
                pnl=pos.get('unrealized_pnl')
                label.text=fa(signed_money(pnl))
                label.color=GREEN if (pnl or 0)>=0 else RED

    # Wallet and partial sales
    def refresh_wallet_summary(self,*_):self.worker(self._wallet_summary_worker)
    def _load_exchange_rate(self):
        global USD_TOMAN_RATE
        settings=self.request('/api/settings/fees/demo')
        rate=float(settings.get('usd_toman_rate') or 0)
        if rate>0:
            USD_TOMAN_RATE=rate
            self.usd_toman_rate=rate
        return rate
    def _wallet_summary_worker(self):
        try:
            self._load_exchange_rate()
            d=self.request('/api/wallet/demo');Clock.schedule_once(lambda dt:self.show_wallet_summary(d),0)
        except Exception as e:Clock.schedule_once(lambda dt:self.set_status('خطای کیف پول: '+str(e)[:110],RED),0)
    def show_wallet_summary(self,d):
        self.wallet_data=d;self.buy_fee=float(d.get('buy_fee_rate',self.buy_fee));self.sell_fee=float(d.get('sell_fee_rate',self.sell_fee))
        global USD_TOMAN_RATE
        response_rate=float(d.get('usd_toman_rate') or 0)
        if response_rate>0: USD_TOMAN_RATE=response_rate
        self.balance.text=fa(f"موجودی: {money(d.get('balance',0))}")
    def load_wallet(self,*_):self.worker(self._wallet_page_worker)
    def _wallet_page_worker(self):
        try:
            self._load_exchange_rate()
            # Load the coin catalog before rendering wallet positions so each
            # held asset can show its market icon even on a cold app launch.
            if not self.coins:
                catalog=self.request('/api/coins')
                self.coins=catalog.get('coins',[])
            d=self.request('/api/wallet/demo');Clock.schedule_once(lambda dt:self.show_wallet_page(d),0)
        except Exception as e:Clock.schedule_once(lambda dt:self.set_status('خطای کیف پول: '+str(e)[:110],RED),0)
    def show_wallet_page(self,d):
        self.wallet_data=d;self.buy_fee=float(d.get('buy_fee_rate',self.buy_fee));self.sell_fee=float(d.get('sell_fee_rate',self.sell_fee))
        global USD_TOMAN_RATE
        USD_TOMAN_RATE=float(d.get('usd_toman_rate') or 0)
        self.balance.text=fa(f"موجودی: {money(d.get('balance',0))}")
        self.items.clear_widgets();self.scroll.scroll_y=1;self.add_label('کیف پول آزمایشی',YELLOW,17)
        self.add_label(f"موجودی قابل استفاده: {money(d.get('balance'))}",GREEN,13)
        positions=d.get('open_positions',[])
        if not positions:self.add_label('هنوز دارایی بازی ثبت نشده است.',MUTED,11)
        coinmap={x.get('symbol','').upper():x for x in self.coins}
        self.position_pnl_labels={}
        for pos in positions:
            position_card=self.card(padding=10)
            sym=str(pos.get('symbol','')).replace('USDT','');coin=coinmap.get(sym,{})
            row=BoxLayout(size_hint_y=None,height=55,spacing=dp(6))
            if coin.get('image'):row.add_widget(AsyncImage(source=coin['image'],size_hint=(None,None),size=(dp(38),dp(38))))
            name_label=Label(text=fa(f"{coin.get('name',sym)} ({sym})"),font_name=FONT_NAME,color=WHITE,font_size=sp(11),halign='right')
            row.add_widget(name_label)
            qty=float(pos.get('remaining_qty') or pos.get('qty') or 0);pnl=pos.get('unrealized_pnl');pc=GREEN if (pnl or 0)>=0 else RED
            pnl_label=Label(text=fa(signed_money(pnl)),font_name=FONT_NAME,color=pc,font_size=sp(15),bold=True,halign='left')
            row.add_widget(pnl_label);self.position_pnl_labels[str(pos.get('id'))]=pnl_label
            position_card.add_widget(row)
            try: pnl_pct=(float(pnl)/(qty*float(pos.get('entry') or 0)))*100 if qty and pos.get('entry') else 0.0
            except Exception: pnl_pct=0.0
            pnl_text=signed_money(pnl)
            self.card_text(position_card,f"موجودی: {qty:.10g} | قیمت خرید: {money(pos.get('entry'))}\nقیمت فعلی: {money(pos.get('current_price'))} | ارزش فعلی: {money(pos.get('market_value'))}\nدرصد سود/زیان: {pnl_pct:+.2f}٪ - پیش از کارمزد فروش",WHITE,10)
            inp=field('مقدار ارز برای فروش',str(qty));position_card.add_widget(inp)
            self.card_text(position_card,'انتخاب سریع درصد فروش',MUTED,9)
            pctrow=BoxLayout(size_hint_y=None,height=34,spacing=dp(4))
            for pct in (25,50,75,100):
                b=self.button(f'{pct}%',PANEL,YELLOW);b.bind(on_press=lambda *_ , w=inp,q=qty,k=pct:setattr(w,'text',str(q*k/100)));pctrow.add_widget(b)
            position_card.add_widget(pctrow)
            b=self.button('فروش مقدار واردشده',RED,WHITE);b.size_hint_y=None;b.height=40;b.bind(on_press=lambda *_ , pid=pos['id'],w=inp,q=qty:self.sell_position(pid,w,q));position_card.add_widget(b)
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
        self.set_status(f"فروش ثبت شد | فروخته‌شده: {r.get('quantity_sold')} | باقی‌مانده: {r.get('remaining_quantity')} | کارمزد: {money(r.get('fee'))} | سود/زیان: {signed_money(r.get('pnl'))}",GREEN);self.load_wallet()


    # Secure multi-exchange connection and auto-trading controls.
    def load_exchange_settings(self,*_):
        self.items.clear_widgets();self.scroll.scroll_y=1
        self.add_label('مدیریت معاملات و اتصال کیف پول',YELLOW,17)
        self.card_text(self.items,'معاملات دستی مجازی فعال است. معاملات خودکار با موتور سرور اجرا می‌شود و وضعیت آن از همین بخش کنترل خواهد شد.',MUTED,10)
        self.add_label('کیف پول واقعی',YELLOW,15)
        self.card_text(self.items,'اتصال کیف پول واقعی فعلاً قفل است. هیچ API Key یا Secret دریافت یا ذخیره نمی‌شود و هیچ سفارش واقعی ارسال نخواهد شد.',RED,10)
        self.add_button('🔒 اتصال کیف پول واقعی — فعلاً غیرفعال',PANEL,MUTED,42)
        self.add_label('تنظیمات معاملات خودکار مجازی',YELLOW,15)
        self.card_text(self.items,'سرمایه این بخش از کیف پول مجازی ۱۰۰ میلیون تومانی تأمین می‌شود.',GREEN,10)
        self.card_text(self.items,'مبلغ هر معامله (USDT)',YELLOW,10);self.auto_size_input=field('مثلاً 10','10');self.items.add_widget(self.auto_size_input)
        self.card_text(self.items,'حد ضرر درصدی',YELLOW,10);self.auto_stop_input=field('مثلاً 2','2');self.items.add_widget(self.auto_stop_input)
        self.card_text(self.items,'حد سود درصدی',YELLOW,10);self.auto_take_input=field('مثلاً 4','4');self.items.add_widget(self.auto_take_input)
        self.add_button('ذخیره تنظیمات ربات آزمایشی',GREEN,(.02,.04,.03,1),42).bind(on_press=self.save_auto_settings)
        self.add_button('▶ شروع معاملات خودکار مجازی',GREEN,(.02,.04,.03,1),44).bind(on_press=lambda *_:self.set_auto_running(True))
        self.add_button('■ توقف معاملات خودکار',RED,WHITE,44).bind(on_press=lambda *_:self.set_auto_running(False))
        self.add_button('وضعیت موتور اجرا',PANEL,YELLOW,38).bind(on_press=self.refresh_auto_status)
        self.add_button('تنظیمات کارمزد',PANEL,WHITE,38).bind(on_press=self.load_fee_settings)
        self.add_button('بازگشت به بازار',PANEL,WHITE,38).bind(on_press=self.load_coins)

    def set_auto_running(self,enabled):
        self.worker(self._auto_control_worker,enabled)
    def _auto_control_worker(self,enabled):
        try:
            d=self.request('/api/auto/control','POST',{'user_id':'demo','enabled':bool(enabled),'mode':'paper'})
            Clock.schedule_once(lambda dt:self.set_status('موتور معاملات مجازی '+('شروع شد' if enabled else 'متوقف شد'),GREEN if enabled else YELLOW),0)
        except Exception as e:Clock.schedule_once(lambda dt:self.set_status('تغییر وضعیت موتور ناموفق: '+str(e)[:120],RED),0)
    def refresh_auto_status(self,*_):
        self.worker(self._auto_status_worker)
    def _auto_status_worker(self):
        try:
            d=self.request('/api/auto/status')
            msg=('فعال' if d.get('enabled') else 'متوقف')+' | موتور سرور: '+('در حال اجرا' if d.get('worker_alive') else 'در انتظار')+' | فقط مجازی'
            Clock.schedule_once(lambda dt:self.set_status(msg,GREEN if d.get('enabled') and d.get('worker_alive') else YELLOW),0)
        except Exception as e:Clock.schedule_once(lambda dt:self.set_status('دریافت وضعیت ناموفق: '+str(e)[:100],RED),0)

    def save_auto_settings(self,*_):
        try:
            size=float(self.auto_size_input.text.strip());stop=float(self.auto_stop_input.text.strip());take=float(self.auto_take_input.text.strip())
            if not (1<=size<=10000 and .2<=stop<=20 and .2<=take<=50):raise ValueError('مقادیر خارج از محدوده مجاز هستند.')
        except Exception as e:self.set_status(str(e),RED);return
        self.worker(self._save_auto_worker,{'user_id':'demo','enabled':False,'mode':'paper','order_size':size,'stop_loss_pct':stop,'take_profit_pct':take,'max_open_positions':3,'max_daily_loss':20})
    def _save_auto_worker(self,payload):
        try:
            d=self.request('/api/auto/settings','POST',payload)
            Clock.schedule_once(lambda dt:self.set_status('تنظیمات ذخیره شد؛ برای اجرا دکمه شروع معاملات خودکار را بزن.',GREEN),0)
        except Exception as e:Clock.schedule_once(lambda dt:self.set_status('ذخیره تنظیمات ناموفق: '+str(e)[:130],RED),0)

    # Independent fee settings menu, not embedded in wallet
    def load_fee_settings(self,*_):
        self.worker(self._fee_worker)
    def _fee_worker(self):
        try:d=self.request('/api/settings/fees/demo');Clock.schedule_once(lambda dt:self.show_fee_settings(d),0)
        except Exception as e:Clock.schedule_once(lambda dt:self.set_status('خطای تنظیمات کارمزد: '+str(e)[:100],RED),0)
    def show_fee_settings(self,d):
        self.buy_fee=float(d.get('buy_fee_rate',self.buy_fee));self.sell_fee=float(d.get('sell_fee_rate',self.sell_fee))
        self.usd_toman_rate=float(d.get('usd_toman_rate') or 0)
        if self.usd_toman_rate>0:
            global USD_TOMAN_RATE
            USD_TOMAN_RATE=self.usd_toman_rate
        self.items.clear_widgets();self.scroll.scroll_y=1;self.add_label('تنظیمات مستقل کارمزد معاملات',YELLOW,17)
        settings=self.card(padding=12)
        self.card_text(settings,'این بخش جدا از کیف پول است. مقدار هر کارمزد بین صفر تا ۵ درصد قابل تنظیم است.',MUTED,10)
        self.card_text(settings,'نرخ دلار بازار آزاد (دریافت خودکار از اینترنت)',YELLOW,11)
        self.card_text(settings,f"هر دلار: {USD_TOMAN_RATE:,.0f} تومان | منبع: NerkhAra",GREEN,12,True)
        self.card_text(settings,'نرخ به‌صورت خودکار تازه می‌شود و نیازی به ورود دستی ندارد.',MUTED,9)
        self.card_text(settings,'کارمزد خرید (%)',YELLOW,11);self.buy_fee_input=field('مثلاً 0.1',f'{self.buy_fee*100:g}');settings.add_widget(self.buy_fee_input)
        self.card_text(settings,'کارمزد فروش (%)',YELLOW,11);self.sell_fee_input=field('مثلاً 0.1',f'{self.sell_fee*100:g}');settings.add_widget(self.sell_fee_input)
        self.add_button('ذخیره تنظیمات کارمزد',YELLOW,(.04,.04,.04,1),43).bind(on_press=self.save_fee_settings)
        self.add_button('بازگشت به کیف پول',PANEL,WHITE,38).bind(on_press=self.load_wallet)
        self.add_button('بازگشت به فهرست ارزها',PANEL,WHITE,38).bind(on_press=self.load_coins)
    def save_fx_rate(self,*_):
        try: rate=float(self.fx_rate_input.text.strip().replace(',','').replace('،',''))
        except Exception: self.set_status('نرخ تبدیل معتبر نیست.',RED);return
        if not 1000<=rate<=10000000: self.set_status('نرخ دلار باید بین ۱٬۰۰۰ تا ۱۰٬۰۰۰٬۰۰۰ تومان باشد.',RED);return
        self.set_status('در حال ذخیره نرخ تبدیل...');self.worker(self._save_fx_worker,rate)
    def _save_fx_worker(self,rate):
        try:d=self.request('/api/settings/fx/demo','POST',{'usd_toman_rate':rate});Clock.schedule_once(lambda dt:self.fx_saved(d),0)
        except Exception as e:Clock.schedule_once(lambda dt:self.set_status('ذخیره نرخ تبدیل ناموفق: '+str(e)[:120],RED),0)
    def fx_saved(self,d):
        global USD_TOMAN_RATE
        USD_TOMAN_RATE=float(d['usd_toman_rate']);self.usd_toman_rate=USD_TOMAN_RATE
        self.set_status('نرخ دلار به‌صورت خودکار دریافت می‌شود.',GREEN)
        self.load_wallet()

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
        if USD_TOMAN_RATE<=0:
            self.set_status('ابتدا نرخ دلار به تومان را در تنظیمات وارد و ذخیره کن.',RED);return
        amount_usd=amount/USD_TOMAN_RATE
        available=float(self.wallet_data.get('balance',0)) if getattr(self,'wallet_data',None) else 0
        total=amount_usd*(1+self.buy_fee)
        if available and total>available+1e-9:
            self.set_status(f'موجودی کافی نیست؛ حداکثر مبلغ خرید با کارمزد حدود {money(available/(1+self.buy_fee))} است.',RED);return
        self.set_status('در حال ثبت خرید آزمایشی...');self.worker(self._buy_worker,symbol,amount_usd,self.buy_fee)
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
        self.items.clear_widgets();self.scroll.scroll_y=1;self.add_label('تاریخچه ۱۰۰ معامله اخیر',YELLOW,15)
        for t in d.get('trades',[]):
            tc=self.card(padding=9)
            realized = '—' if t.get('side') == 'BUY' else signed_money(t.get('pnl'))
            self.card_text(tc,f"{t.get('side')} | {t.get('symbol')} | مقدار: {float(t.get('qty',0)):.8g}\nقیمت: {money(t.get('price'))} | کارمزد: {money(t.get('fee'))} | سود/زیان: {realized}",WHITE,10)
        self.add_button('بازگشت به کیف پول',PANEL,WHITE,40).bind(on_press=self.load_wallet)

if __name__=='__main__':RadarApp().run()
