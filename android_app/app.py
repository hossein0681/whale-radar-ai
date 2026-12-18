import os
import threading
from datetime import datetime

import requests
import arabic_reshaper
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

API_BASE = "https://whale-radar-ai.onrender.com"
BG = (0.035, 0.045, 0.065, 1)
PANEL = (0.08, 0.10, 0.14, 1)
YELLOW = (1, .78, .12, 1)
GREEN = (.15, .78, .48, 1)
RED = (.95, .28, .30, 1)
WHITE = (.95, .97, 1, 1)
MUTED = (.68, .73, .80, 1)
FONT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Vazirmatn-Regular.ttf")
FONT_NAME = "Roboto"
if os.path.exists(FONT_PATH):
    LabelBase.register(name="Vazirmatn", fn_regular=FONT_PATH)
    FONT_NAME = "Vazirmatn"


def fa(value):
    value = str(value)
    try:
        return get_display(arabic_reshaper.reshape(value))
    except Exception:
        return value


def money(value):
    try:
        return f"${float(value):,.4f}" if abs(float(value)) < 1 else f"${float(value):,.2f}"
    except Exception:
        return "—"


class RadarApp(App):
    def build(self):
        Window.clearcolor = BG
        self.busy = False
        self.coins = []
        self.filtered = []
        self.page_size = 30
        self.visible_count = 0
        self.selected_coin = None

        root = BoxLayout(orientation="vertical", padding=[dp(10), dp(10), dp(10), dp(28)], spacing=dp(7))
        title = Label(text="[b]WHALE RADAR AI PRO[/b]", markup=True, font_name=FONT_NAME,
                      color=YELLOW, font_size=sp(21), size_hint_y=None, height=dp(38))
        root.add_widget(title)
        subtitle = Label(text=fa("۲۰۰ ارز معتبر | تحلیل ساده برای همه"), font_name=FONT_NAME,
                         color=MUTED, font_size=sp(11), size_hint_y=None, height=dp(24))
        root.add_widget(subtitle)

        top = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(7))
        self.coins_btn = Button(text=fa("فهرست ارزها"), font_name=FONT_NAME, background_normal="",
                                background_color=YELLOW, color=(.05,.05,.05,1))
        self.coins_btn.bind(on_press=self.load_coins)
        self.wallet_btn = Button(text=fa("به‌روزرسانی کیف پول"), font_name=FONT_NAME,
                                 background_normal="", background_color=PANEL, color=WHITE)
        self.wallet_btn.bind(on_press=self.load_wallet)
        top.add_widget(self.coins_btn); top.add_widget(self.wallet_btn); root.add_widget(top)

        self.balance = Label(text=fa("در حال اتصال به سرور..."), font_name=FONT_NAME, color=GREEN,
                             font_size=sp(12), size_hint_y=None, height=dp(30), halign="right")
        self.balance.bind(size=lambda o,v: setattr(o,"text_size",v)); root.add_widget(self.balance)
        self.search = TextInput(hint_text=fa("جست‌وجوی نام یا نماد ارز..."), multiline=False,
                                size_hint_y=None, height=dp(42), font_name=FONT_NAME,
                                background_color=PANEL, foreground_color=WHITE, cursor_color=YELLOW)
        self.search.bind(text=self.filter_coins); root.add_widget(self.search)
        self.status = Label(text=fa("برای دریافت فهرست ارزها روی دکمه زرد بزنید"), font_name=FONT_NAME,
                            color=MUTED, font_size=sp(10), size_hint_y=None, height=dp(30), halign="right")
        self.status.bind(size=lambda o,v: setattr(o,"text_size",v)); root.add_widget(self.status)

        self.scroll = ScrollView(do_scroll_x=False)
        self.items = GridLayout(cols=1, spacing=dp(7), size_hint_y=None, padding=[0,0,0,dp(15)])
        self.items.bind(minimum_height=self.items.setter("height"))
        self.scroll.add_widget(self.items); root.add_widget(self.scroll)
        self.load_wallet(); self.load_coins()
        return root

    def request(self, path, method="GET", payload=None):
        response = requests.request(method, API_BASE.rstrip("/")+path, json=payload, timeout=35)
        response.raise_for_status(); return response.json()

    def set_status(self, text, color=MUTED):
        self.status.text = fa(text); self.status.color = color

    def load_wallet(self, *_):
        threading.Thread(target=self._wallet_worker, daemon=True).start()

    def _wallet_worker(self):
        try:
            data = self.request("/api/wallet/demo")
            Clock.schedule_once(lambda dt: self.show_wallet(data), 0)
        except Exception as e:
            msg = str(e)[:100]
            Clock.schedule_once(lambda dt: self.set_status("خطای کیف پول: "+msg, RED), 0)

    def show_wallet(self, data):
        balance = float(data.get("balance",0)); initial = float(data.get("initial_balance",0))
        pnl = balance-initial
        self.balance.text = fa(f"موجودی آزمایشی: {balance:,.2f} USDT  |  سود/زیان تحقق‌یافته: {pnl:+,.2f}")

    def load_coins(self, *_):
        if self.busy: return
        self.busy = True; self.set_status("در حال دریافت فهرست ارزهای معتبر...")
        threading.Thread(target=self._coins_worker, daemon=True).start()

    def _coins_worker(self):
        try:
            data = self.request("/api/coins")
            Clock.schedule_once(lambda dt: self.show_coins(data), 0)
        except Exception as e:
            msg=str(e)[:130]; Clock.schedule_once(lambda dt: self.finish_error("خطا در دریافت ارزها: "+msg),0)

    def finish_error(self, message):
        self.busy=False; self.set_status(message,RED)

    def filter_coins(self, *_):
        term=self.search.text.strip().lower()
        self.filtered=[c for c in self.coins if term in c.get("name","").lower() or term in c.get("symbol","").lower()] if term else list(self.coins)
        self.render_page(reset=True)

    def show_coins(self, data):
        self.busy=False
        self.coins=data.get("coins",[]); self.filtered=list(self.coins)
        self.visible_count=0; self.render_page(reset=True)
        self.set_status(f"{len(self.coins)} ارز معتبر دریافت شد | برای جزئیات روی هر ارز بزنید",GREEN)

    def render_page(self, reset=False):
        if reset:
            self.items.clear_widgets(); self.visible_count=0
        if getattr(self, "more_button", None) is not None and self.more_button.parent is self.items:
            self.items.remove_widget(self.more_button)
        batch=self.filtered[self.visible_count:self.visible_count+self.page_size]
        for coin in batch: self.add_coin_card(coin)
        self.visible_count += len(batch)
        self.more_button = None
        if self.visible_count < len(self.filtered):
            more=Button(text=fa("نمایش ارزهای بیشتر"),font_name=FONT_NAME,size_hint_y=None,height=dp(42),
                        background_normal="",background_color=YELLOW,color=(.04,.04,.04,1))
            more.bind(on_press=lambda *_: self.render_page()); self.more_button=more; self.items.add_widget(more)

    def add_coin_card(self, coin):
        card=BoxLayout(orientation="horizontal",padding=dp(8),spacing=dp(8),size_hint_y=None,height=dp(76))
        from kivy.graphics import Color, RoundedRectangle
        with card.canvas.before:
            Color(*PANEL); card.bg=RoundedRectangle(pos=card.pos,size=card.size,radius=[dp(10)])
        card.bind(pos=lambda o,v:setattr(o.bg,"pos",v),size=lambda o,v:setattr(o.bg,"size",v))
        if coin.get("image"):
            img=AsyncImage(source=coin["image"],size_hint=(None,None),size=(dp(42),dp(42)),allow_stretch=True)
            card.add_widget(img)
        labels=BoxLayout(orientation="vertical",spacing=dp(2))
        nm=Label(text=f"[b]{coin.get('name','')}  ({coin.get('symbol','')})[/b]",markup=True,
                 font_name=FONT_NAME,color=WHITE,font_size=sp(12),halign="right")
        nm.bind(size=lambda o,v:setattr(o,"text_size",v)); labels.add_widget(nm)
        p=coin.get("price"); ch=coin.get("change_24h")
        try: change_text=f"تغییر ۲۴ساعته: {float(ch):+.2f}%"; chcolor=GREEN if float(ch)>=0 else RED
        except Exception: change_text="تغییر ۲۴ساعته: —"; chcolor=MUTED
        detail=Label(text=fa(f"قیمت: {money(p)}  |  {change_text}"),font_name=FONT_NAME,color=chcolor,font_size=sp(10),halign="right")
        detail.bind(size=lambda o,v:setattr(o,"text_size",v)); labels.add_widget(detail)
        card.add_widget(labels)
        btn=Button(text=fa("تحلیل"),font_name=FONT_NAME,size_hint=(None,1),width=dp(62),
                   background_normal="",background_color=YELLOW,color=(.04,.04,.04,1))
        btn.bind(on_press=lambda *_ , c=coin:self.analyze_coin(c)); card.add_widget(btn)
        self.items.add_widget(card)

    def analyze_coin(self, coin):
        if self.busy:return
        self.busy=True; self.set_status("در حال تحلیل "+coin.get("name","")+" ...")
        threading.Thread(target=self._analysis_worker,args=(coin,),daemon=True).start()

    def _analysis_worker(self, coin):
        symbol=coin.get("symbol","").upper()+"USDT"
        try:
            data=self.request("/api/analysis/"+symbol)
            Clock.schedule_once(lambda dt:self.show_analysis(data,coin),0)
        except Exception as e:
            msg=str(e)[:130]; Clock.schedule_once(lambda dt:self.finish_error("تحلیل در دسترس نیست: "+msg),0)

    def show_analysis(self, x, coin):
        self.busy=False; self.items.clear_widgets()
        signal=x.get("signal","WAIT")
        color=GREEN if signal=="BUY" else RED if signal=="SELL" else YELLOW
        title=Label(text=f"[b]{fa(coin.get('name',''))} ({coin.get('symbol','')})[/b]",markup=True,
                    font_name=FONT_NAME,color=WHITE,font_size=sp(17),size_hint_y=None,height=dp(40))
        self.items.add_widget(title)
        try: badge={"BUY":"فرصت خرید","SELL":"فروش / خروج","WAIT":"منتظر بمان"}[signal]
        except Exception: badge="منتظر بمان"
        self.info_card("وضعیت بازار: "+badge,color)
        self.info_card(f"قیمت: {money(x.get('price'))}\nامتیاز شرایط: {x.get('score','—')} از ۱۰۰\nRSI: {x.get('rsi','—')}\nEMA20: {x.get('ema20','—')}\nEMA50: {x.get('ema50','—')}\nMACD: {x.get('macd','—')}",WHITE)
        self.info_card("توضیح ساده: "+x.get("reason","شاخص‌ها را بررسی کنید."),MUTED)
        self.info_card("این فقط تحلیل تقریبی بازار است و تضمین سود نیست. ابتدا با مبلغ مجازی تمرین کنید.",YELLOW)
        if signal=="BUY":
            b=Button(text=fa("خرید آزمایشی ۱۰۰ تتر"),font_name=FONT_NAME,size_hint_y=None,height=dp(44),
                     background_normal="",background_color=YELLOW,color=(.04,.04,.04,1))
            b.bind(on_press=lambda *_:self.paper_buy(x["symbol"],100)); self.items.add_widget(b)
        back=Button(text=fa("بازگشت به فهرست ۲۰۰ ارز"),font_name=FONT_NAME,size_hint_y=None,height=dp(42),
                    background_normal="",background_color=PANEL,color=WHITE)
        back.bind(on_press=lambda *_:self.render_page(reset=True)); self.items.add_widget(back)
        self.set_status("تحلیل تکمیل شد | داده‌های CoinGecko",GREEN)

    def info_card(self,text,color):
        lbl=Label(text=fa(text),font_name=FONT_NAME,color=color,font_size=sp(12),halign="right",valign="middle",
                  size_hint_y=None)
        lbl.bind(width=lambda o,v:setattr(o,"text_size",(v,None)),texture_size=lambda o,v:setattr(o,"height",max(dp(42),v[1]+dp(18))))
        from kivy.graphics import Color, RoundedRectangle
        wrap=BoxLayout(padding=dp(8),size_hint_y=None); wrap.add_widget(lbl); wrap.bind(minimum_height=wrap.setter("height"))
        with wrap.canvas.before:
            Color(*PANEL); wrap.bg=RoundedRectangle(pos=wrap.pos,size=wrap.size,radius=[dp(9)])
        wrap.bind(pos=lambda o,v:setattr(o.bg,"pos",v),size=lambda o,v:setattr(o.bg,"size",v))
        self.items.add_widget(wrap)

    def paper_buy(self,symbol,amount):
        self.set_status("در حال ثبت معامله آزمایشی...")
        threading.Thread(target=self._buy_worker,args=(symbol,amount),daemon=True).start()

    def _buy_worker(self,symbol,amount):
        try:
            result=self.request("/api/paper/buy","POST",{"user_id":"demo","symbol":symbol,"quote_amount":amount})
            Clock.schedule_once(lambda dt:self.buy_done(result),0)
        except Exception as e:
            msg=str(e)[:120]; Clock.schedule_once(lambda dt:self.finish_error("خطای معامله آزمایشی: "+msg),0)

    def buy_done(self,result):
        self.set_status("خرید آزمایشی ثبت شد: "+str(result.get("symbol","")),GREEN); self.load_wallet()


if __name__ == "__main__":
    RadarApp().run()
