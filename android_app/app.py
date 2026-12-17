import json, threading
from datetime import datetime
import requests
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

API_BASE = "http://127.0.0.1:8000"  # Replace with your deployed HTTPS server URL.
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT", "LINKUSDT"]
BG=(0.035,0.045,0.065,1); PANEL=(0.08,0.10,0.14,1); YELLOW=(1,.78,.12,1)
GREEN=(.15,.78,.48,1); RED=(.95,.28,.30,1); WHITE=(.95,.97,1,1); MUTED=(.68,.73,.80,1)

class RadarApp(App):
    def build(self):
        Window.clearcolor=BG
        self.busy=False
        root=BoxLayout(orientation="vertical",padding=[dp(12),dp(12),dp(12),dp(34)],spacing=dp(8))
        title=Label(text="[b]WHALE RADAR AI PRO[/b]",markup=True,color=YELLOW,font_size=sp(22),size_hint_y=None,height=dp(42))
        root.add_widget(title)
        sub=Label(text="تحلیل بازار و تمرین معاملات مجازی | Binance Spot",color=MUTED,font_size=sp(12),size_hint_y=None,height=dp(28))
        root.add_widget(sub)
        row=BoxLayout(size_hint_y=None,height=dp(46),spacing=dp(8))
        self.scan_btn=Button(text="تحلیل بازار",background_normal="",background_color=YELLOW,color=(.05,.05,.05,1))
        self.scan_btn.bind(on_press=self.scan)
        self.refresh_btn=Button(text="به‌روزرسانی کیف پول",background_normal="",background_color=PANEL,color=WHITE)
        self.refresh_btn.bind(on_press=self.load_wallet)
        row.add_widget(self.scan_btn); row.add_widget(self.refresh_btn); root.add_widget(row)
        self.balance=Label(text="موجودی مجازی: در انتظار اتصال",color=GREEN,font_size=sp(15),size_hint_y=None,height=dp(34))
        root.add_widget(self.balance)
        self.status=Label(text="برای شروع، تحلیل بازار را انتخاب کنید.",color=MUTED,font_size=sp(11),size_hint_y=None,height=dp(32))
        root.add_widget(self.status)
        self.scroll=ScrollView()
        self.items=GridLayout(cols=1,spacing=dp(8),size_hint_y=None,padding=[0,0,0,dp(20)])
        self.items.bind(minimum_height=self.items.setter("height"))
        self.scroll.add_widget(self.items); root.add_widget(self.scroll)
        self.load_wallet()
        return root

    def card(self, heading, body, accent=YELLOW, button_text=None, callback=None):
        box=BoxLayout(orientation="vertical",padding=dp(10),spacing=dp(5),size_hint_y=None)
        box.bind(minimum_height=box.setter("height"))
        h=Label(text=f"[b]{heading}[/b]",markup=True,color=accent,font_size=sp(15),size_hint_y=None,height=dp(28),halign="left")
        h.bind(size=lambda o,v:setattr(o,"text_size",v))
        b=Label(text=body,color=WHITE,font_size=sp(12),size_hint_y=None,halign="left",valign="top")
        b.bind(texture_size=lambda o,v:setattr(o,"height",v[1]+dp(8)))
        b.bind(width=lambda o,v:setattr(o,"text_size",(v,None)))
        box.add_widget(h); box.add_widget(b)
        if button_text:
            btn=Button(text=button_text,size_hint_y=None,height=dp(40),background_normal="",background_color=YELLOW,color=(.05,.05,.05,1))
            btn.bind(on_press=callback); box.add_widget(btn)
        from kivy.graphics import Color, RoundedRectangle
        with box.canvas.before:
            Color(*PANEL); box.bg=RoundedRectangle(pos=box.pos,size=box.size,radius=[dp(10)])
        box.bind(pos=lambda o,v:setattr(o.bg,"pos",v),size=lambda o,v:setattr(o.bg,"size",v))
        self.items.add_widget(box)

    def request(self, path, method="GET", payload=None):
        url=API_BASE.rstrip("/") + path
        r=requests.request(method,url,json=payload,timeout=12)
        r.raise_for_status()
        return r.json()

    def load_wallet(self,*_):
        threading.Thread(target=self._wallet_worker,daemon=True).start()

    def _wallet_worker(self):
        try:
            data=self.request("/api/wallet/demo")
            Clock.schedule_once(lambda dt:self._show_wallet(data),0)
        except Exception as e:
            Clock.schedule_once(lambda dt:setattr(self.balance,"text","سرور متصل نیست؛ آدرس سرور باید تنظیم شود."),0)
            Clock.schedule_once(lambda dt:setattr(self.status,"text",str(e)[:140]),0)

    def _show_wallet(self,data):
        self.balance.text=f"موجودی مجازی: {data.get('balance',0):,.2f} USDT | سود/زیان: {data.get('equity',0)-data.get('initial_balance',0):+,.2f}"

    def scan(self,*_):
        if self.busy:return
        self.busy=True; self.scan_btn.disabled=True; self.status.text="در حال دریافت داده و تحلیل بازار..."
        threading.Thread(target=self._scan_worker,daemon=True).start()

    def _scan_worker(self):
        try:
            data=self.request("/api/analysis")
            Clock.schedule_once(lambda dt:self._show_analysis(data),0)
        except Exception as e:
            Clock.schedule_once(lambda dt:self._scan_error(e),0)

    def _scan_error(self,e):
        self.busy=False; self.scan_btn.disabled=False; self.status.text="خطا در تحلیل: "+str(e)[:150]

    def _show_analysis(self,data):
        self.items.clear_widgets()
        for x in data.get("signals",[]):
            body=(f"قیمت: {x['price']:,.6f} USDT\n"
                  f"RSI: {x['rsi']:.1f} | EMA20: {x['ema20']:,.6f}\n"
                  f"MACD: {x['macd']:.6f}\n"
                  f"وضعیت: {x['signal_fa']}\n"
                  f"امتیاز شرایط: {x['score']}/100\n"
                  f"توضیح: {x['reason']}")
            self.card(x["symbol"],body,GREEN if x["signal"]=="BUY" else RED if x["signal"]=="SELL" else MUTED,
                      "خرید مجازی 100 USDT" if x["signal"]=="BUY" else None,
                      (lambda *_ , symbol=x["symbol"]: self.paper_buy(symbol,100)) if x["signal"]=="BUY" else None)
        self.status.text=f"تحلیل تکمیل شد: {len(data.get('signals',[]))} ارز | {datetime.now().strftime('%H:%M:%S')}"
        self.busy=False; self.scan_btn.disabled=False

    def paper_buy(self,symbol,amount):
        def work():
            try:
                result=self.request("/api/paper/buy","POST",{"user_id":"demo","symbol":symbol,"quote_amount":amount})
                Clock.schedule_once(lambda dt:self._trade_done(result),0)
            except Exception as e:
                Clock.schedule_once(lambda dt:setattr(self.status,"text","خطای معامله مجازی: "+str(e)[:120]),0)
        threading.Thread(target=work,daemon=True).start()

    def _trade_done(self,result):
        self.status.text=f"خرید مجازی ثبت شد: {result.get('symbol')} | مقدار: {result.get('quantity')}"
        self.load_wallet()

if __name__=="__main__":
    RadarApp().run()
