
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
from kivy.uix.scrollview import ScrollView
from kivy.core.window import Window
from kivy.core.text import LabelBase


API_BASE = "https://whale-radar-ai.onrender.com"

BG = (0.035, 0.045, 0.065, 1)
PANEL = (0.08, 0.10, 0.14, 1)
YELLOW = (1, .78, .12, 1)
GREEN = (.15, .78, .48, 1)
RED = (.95, .28, .30, 1)
WHITE = (.95, .97, 1, 1)
MUTED = (.68, .73, .80, 1)

FONT_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "Vazirmatn-Regular.ttf"
)

FONT_NAME = "Roboto"

if os.path.exists(FONT_PATH):
    LabelBase.register(
        name="Vazirmatn",
        fn_regular=FONT_PATH
    )
    FONT_NAME = "Vazirmatn"


def fa(text):
    """Persian text shaping and right-to-left display."""
    text = str(text)
    try:
        reshaped = arabic_reshaper.reshape(text)
        return get_display(reshaped)
    except Exception:
        return text


def fa_lines(text):
    """Shape each line separately to preserve line breaks."""
    return "\n".join(fa(line) for line in str(text).split("\n"))


class RadarApp(App):

    def build(self):
        Window.clearcolor = BG
        self.busy = False

        root = BoxLayout(
            orientation="vertical",
            padding=[dp(12), dp(12), dp(12), dp(34)],
            spacing=dp(8)
        )

        title = Label(
            text="[b]WHALE RADAR AI PRO[/b]",
            markup=True,
            font_name=FONT_NAME,
            color=YELLOW,
            font_size=sp(22),
            size_hint_y=None,
            height=dp(42)
        )
        root.add_widget(title)

        sub = Label(
            text=fa("تحلیل بازار و تمرین معاملات مجازی | Binance Spot"),
            font_name=FONT_NAME,
            color=MUTED,
            font_size=sp(12),
            size_hint_y=None,
            height=dp(28),
            halign="right"
        )
        sub.bind(size=lambda o, v: setattr(o, "text_size", v))
        root.add_widget(sub)

        row = BoxLayout(
            size_hint_y=None,
            height=dp(46),
            spacing=dp(8)
        )

        self.scan_btn = Button(
            text=fa("تحلیل بازار"),
            font_name=FONT_NAME,
            background_normal="",
            background_color=YELLOW,
            color=(.05, .05, .05, 1)
        )
        self.scan_btn.bind(on_press=self.scan)

        self.refresh_btn = Button(
            text=fa("به‌روزرسانی کیف پول"),
            font_name=FONT_NAME,
            background_normal="",
            background_color=PANEL,
            color=WHITE
        )
        self.refresh_btn.bind(on_press=self.load_wallet)

        row.add_widget(self.scan_btn)
        row.add_widget(self.refresh_btn)
        root.add_widget(row)

        self.balance = Label(
            text=fa("در حال اتصال به سرور..."),
            font_name=FONT_NAME,
            color=GREEN,
            font_size=sp(13),
            size_hint_y=None,
            height=dp(45),
            halign="right",
            valign="middle"
        )
        self.balance.bind(
            size=lambda o, v: setattr(o, "text_size", v)
        )
        root.add_widget(self.balance)

        self.status = Label(
            text=fa("آماده به کار"),
            font_name=FONT_NAME,
            color=MUTED,
            font_size=sp(11),
            size_hint_y=None,
            height=dp(36),
            halign="right",
            valign="middle"
        )
        self.status.bind(
            size=lambda o, v: setattr(o, "text_size", v)
        )
        root.add_widget(self.status)

        self.scroll = ScrollView()

        self.items = GridLayout(
            cols=1,
            spacing=dp(8),
            size_hint_y=None,
            padding=[0, 0, 0, dp(20)]
        )

        self.items.bind(
            minimum_height=self.items.setter("height")
        )

        self.scroll.add_widget(self.items)
        root.add_widget(self.scroll)

        self.load_wallet()

        return root

    def request(self, path, method="GET", payload=None):
        url = API_BASE.rstrip("/") + path

        response = requests.request(
            method,
            url,
            json=payload,
            timeout=30
        )

        response.raise_for_status()
        return response.json()

    def card(
        self,
        heading,
        body,
        accent=YELLOW,
        button_text=None,
        callback=None
    ):
        box = BoxLayout(
            orientation="vertical",
            padding=dp(10),
            spacing=dp(5),
            size_hint_y=None
        )

        box.bind(minimum_height=box.setter("height"))

        h = Label(
            text=f"[b]{fa(heading)}[/b]",
            markup=True,
            font_name=FONT_NAME,
            color=accent,
            font_size=sp(15),
            size_hint_y=None,
            height=dp(30),
            halign="right",
            valign="middle"
        )

        h.bind(
            size=lambda o, v: setattr(o, "text_size", v)
        )

        b = Label(
            text=fa_lines(body),
            font_name=FONT_NAME,
            color=WHITE,
            font_size=sp(12),
            size_hint_y=None,
            halign="right",
            valign="top"
        )

        b.bind(
            texture_size=lambda o, v:
            setattr(o, "height", v[1] + dp(12))
        )

        b.bind(
            width=lambda o, v:
            setattr(o, "text_size", (v, None))
        )

        box.add_widget(h)
        box.add_widget(b)

        if button_text:
            btn = Button(
                text=fa(button_text),
                font_name=FONT_NAME,
                size_hint_y=None,
                height=dp(42),
                background_normal="",
                background_color=YELLOW,
                color=(.05, .05, .05, 1)
            )

            btn.bind(on_press=callback)
            box.add_widget(btn)

        from kivy.graphics import Color, RoundedRectangle

        with box.canvas.before:
            Color(*PANEL)
            box.bg = RoundedRectangle(
                pos=box.pos,
                size=box.size,
                radius=[dp(10)]
            )

        box.bind(
            pos=lambda o, v: setattr(o.bg, "pos", v),
            size=lambda o, v: setattr(o.bg, "size", v)
        )

        self.items.add_widget(box)

    def load_wallet(self, *_):
        self.status.text = fa("در حال دریافت کیف پول...")

        threading.Thread(
            target=self._wallet_worker,
            daemon=True
        ).start()

    def _wallet_worker(self):
        try:
            data = self.request("/api/wallet/demo")

            Clock.schedule_once(
                lambda dt: self._show_wallet(data), 0
            )

        except Exception as e:
            msg = str(e)[:150]

            Clock.schedule_once(
                lambda dt: self._connection_error(msg), 0
            )

    def _connection_error(self, msg):
        self.balance.text = fa("اتصال به سرور ناموفق بود")
        self.status.text = fa("خطا: ") + msg

    def _show_wallet(self, data):
        balance = float(data.get("balance", 0))
        initial = float(data.get("initial_balance", 0))

        self.balance.text = fa(
            f"موجودی مجازی: {balance:,.2f} USDT"
            f" | سود/زیان تحقق‌یافته: {balance-initial:+,.2f}"
        )

        self.status.text = fa("کیف پول به‌روزرسانی شد")

    def scan(self, *_):
        if self.busy:
            return

        self.busy = True
        self.scan_btn.disabled = True
        self.status.text = fa("در حال تحلیل بازار...")

        threading.Thread(
            target=self._scan_worker,
            daemon=True
        ).start()

    def _scan_worker(self):
        try:
            data = self.request("/api/analysis")

            Clock.schedule_once(
                lambda dt: self._show_analysis(data), 0
            )

        except Exception as e:
            msg = str(e)[:150]

            Clock.schedule_once(
                lambda dt: self._scan_error(msg), 0
            )

    def _scan_error(self, msg):
        self.busy = False
        self.scan_btn.disabled = False
        self.status.text = fa("خطا در تحلیل: ") + msg

    def _show_analysis(self, data):
        self.items.clear_widgets()

        signals = data.get("signals", [])

        for x in signals:
            body = (
                f"قیمت: {x['price']:,.6f} USDT\n"
                f"RSI: {x['rsi']:.1f}\n"
                f"EMA20: {x['ema20']:,.6f}\n"
                f"MACD: {x['macd']:.6f}\n"
                f"وضعیت: {x['signal_fa']}\n"
                f"امتیاز شرایط: {x['score']}/100\n"
                f"توضیح: {x['reason']}"
            )

            is_buy = x["signal"] == "BUY"
            is_sell = x["signal"] == "SELL"

            accent = (
                GREEN if is_buy
                else RED if is_sell
                else MUTED
            )

            self.card(
                x["symbol"],
                body,
                accent,
                "خرید مجازی 100 USDT" if is_buy else None,
                (
                    lambda *_,
                    symbol=x["symbol"]:
                    self.paper_buy(symbol, 100)
                ) if is_buy else None
            )

        errors = data.get("errors", [])

        self.status.text = fa(
            f"تحلیل: {len(signals)} ارز | "
            f"خطاها: {len(errors)} | "
            f"{datetime.now().strftime('%H:%M:%S')}"
        )

        if errors:
            for err in errors:
                self.card(
                    "خطای دریافت اطلاعات " + err["symbol"],
                    err["error"],
                    RED
                )

        self.busy = False
        self.scan_btn.disabled = False

    def paper_buy(self, symbol, amount):
        self.status.text = fa("در حال ثبت خرید مجازی...")

        threading.Thread(
            target=self._buy_worker,
            args=(symbol, amount),
            daemon=True
        ).start()

    def _buy_worker(self, symbol, amount):
        try:
            result = self.request(
                "/api/paper/buy",
                "POST",
                {
                    "user_id": "demo",
                    "symbol": symbol,
                    "quote_amount": amount
                }
            )

            Clock.schedule_once(
                lambda dt: self._trade_done(result), 0
            )

        except Exception as e:
            msg = str(e)[:150]

            Clock.schedule_once(
                lambda dt: setattr(
                    self.status,
                    "text",
                    fa("خطای معامله مجازی: ") + msg
                ),
                0
            )

    def _trade_done(self, result):
        self.status.text = fa(
            f"خرید مجازی ثبت شد: {result.get('symbol')} "
            f"| مقدار: {result.get('quantity', 0)}"
        )

        self.load_wallet()


if __name__ == "__main__":
    RadarApp().run()
