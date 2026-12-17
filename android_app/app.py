import json
import os
import threading
from datetime import datetime

import requests
from kivy.app import App
from kivy.clock import Clock
from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput
from kivy.core.window import Window

# Public Binance market-data endpoints. No API key is required.
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT", "LINKUSDT"]
SPOT_URL = "https://api.binance.com/api/v3/aggTrades"
FUTURES_URL = "https://fapi.binance.com/fapi/v1/aggTrades"
SCAN_INTERVAL_SECONDS = 60

BG = (0.035, 0.045, 0.065, 1)
PANEL = (0.075, 0.09, 0.12, 1)
YELLOW = (1.0, 0.78, 0.12, 1)
GREEN = (0.15, 0.78, 0.48, 1)
RED = (0.95, 0.28, 0.30, 1)
MUTED = (0.68, 0.73, 0.80, 1)
WHITE = (0.95, 0.97, 1.0, 1)


class WhaleRadarPro(App):
    def build(self):
        Window.clearcolor = BG
        Window.softinput_mode = "below_target"
        self.busy = False
        self.auto_event = None
        self.last_results = []
        self.history_path = os.path.join(self.user_data_dir, "scan_history.json")

        root = BoxLayout(orientation="vertical", padding=[dp(12), dp(10), dp(12), dp(18)], spacing=dp(8))

        header = BoxLayout(orientation="vertical", size_hint_y=None, height=dp(66), spacing=dp(2))
        header.add_widget(Label(text="[b]WHALE RADAR AI PRO[/b]", markup=True, color=YELLOW,
                                font_size=sp(23), halign="center", valign="middle"))
        header.add_widget(Label(text="SPOT  +  USDⓈ-M FUTURES  |  BINANCE PUBLIC DATA", color=MUTED,
                                font_size=sp(10), halign="center"))
        root.add_widget(header)

        controls = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(7))
        self.scan_button = Button(text="START SCAN", bold=True, font_size=sp(15),
                                  background_normal="", background_color=YELLOW, color=(0.06, 0.07, 0.09, 1))
        self.scan_button.bind(on_press=self.start_scan)
        controls.add_widget(self.scan_button)
        self.auto_button = Button(text="AUTO: OFF", size_hint_x=0.42, font_size=sp(12),
                                  background_normal="", background_color=PANEL, color=WHITE)
        self.auto_button.bind(on_press=self.toggle_auto)
        controls.add_widget(self.auto_button)
        root.add_widget(controls)

        settings = BoxLayout(size_hint_y=None, height=dp(42), spacing=dp(7))
        settings.add_widget(Label(text="Large trade threshold ($)", color=MUTED, font_size=sp(11), size_hint_x=0.62))
        self.threshold_input = TextInput(text="100000", multiline=False, input_filter="int",
                                         font_size=sp(14), size_hint_x=0.38, padding=[dp(8), dp(8)],
                                         background_normal="", background_active="", background_color=PANEL,
                                         foreground_color=WHITE, cursor_color=YELLOW)
        settings.add_widget(self.threshold_input)
        root.add_widget(settings)

        self.summary = Label(text="[b]READY[/b]  |  8 coins  |  2 markets", markup=True,
                             color=WHITE, font_size=sp(13), size_hint_y=None, height=dp(32),
                             halign="left", valign="middle")
        self.summary.bind(size=lambda obj, value: setattr(obj, "text_size", value))
        root.add_widget(self.summary)

        self.scroll = ScrollView(do_scroll_x=False, bar_width=dp(4), scroll_type=["bars", "content"])
        self.cards = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(8), padding=[0, 0, 0, dp(8)])
        self.cards.bind(minimum_height=self.cards.setter("height"))
        self.scroll.add_widget(self.cards)
        root.add_widget(self.scroll)

        self.status = Label(text="Ready. Tap START SCAN to fetch recent large trades.", color=MUTED,
                            font_size=sp(10), size_hint_y=None, height=dp(30), halign="left", valign="middle")
        self.status.bind(size=lambda obj, value: setattr(obj, "text_size", value))
        root.add_widget(self.status)
        self.show_welcome()
        return root

    def show_welcome(self):
        self.cards.clear_widgets()
        self.add_card("HOW TO READ THE RADAR", [
            "BUY / SELL = aggressive volume among trades above your threshold.",
            "Pressure is descriptive, not a guaranteed price direction.",
            "Data is sampled from the latest 1,000 aggregate trades per market.",
            "A large trade does not reveal the trader's identity."
        ], MUTED)

    def add_card(self, title, lines, accent=YELLOW):
        card = BoxLayout(orientation="vertical", size_hint_y=None, height=dp(126), padding=dp(10), spacing=dp(3))
        card.canvas.before.clear()
        from kivy.graphics import Color, RoundedRectangle
        with card.canvas.before:
            Color(*PANEL)
            card._bg = RoundedRectangle(pos=card.pos, size=card.size, radius=[dp(9)])
        card.bind(pos=lambda obj, val: setattr(obj._bg, "pos", val),
                  size=lambda obj, val: setattr(obj._bg, "size", val))
        title_label = Label(text=f"[b]{title}[/b]", markup=True, color=accent, font_size=sp(14),
                            size_hint_y=None, height=dp(25), halign="left", valign="middle")
        title_label.bind(size=lambda obj, val: setattr(obj, "text_size", val))
        card.add_widget(title_label)
        body = "\n".join(lines)
        text_label = Label(text=body, color=WHITE, font_size=sp(11), halign="left", valign="top")
        text_label.bind(size=lambda obj, val: setattr(obj, "text_size", val))
        card.add_widget(text_label)
        self.cards.add_widget(card)

    def start_scan(self, *_):
        if self.busy:
            return
        try:
            threshold = int(self.threshold_input.text.strip())
            if threshold < 1:
                raise ValueError()
        except Exception:
            self.status.text = "Enter a valid threshold greater than zero."
            return
        self.busy = True
        self.scan_button.disabled = True
        self.scan_button.text = "SCANNING..."
        self.status.text = "Fetching spot and futures market data..."
        threading.Thread(target=self.scan_worker, args=(threshold,), daemon=True).start()

    def scan_worker(self, threshold):
        results = []
        for symbol in SYMBOLS:
            item = {"symbol": symbol, "spot": None, "futures": None}
            for market, url in (("spot", SPOT_URL), ("futures", FUTURES_URL)):
                try:
                    response = requests.get(url, params={"symbol": symbol, "limit": 1000}, timeout=18,
                                            headers={"User-Agent": "WhaleRadarAI/1.0"})
                    response.raise_for_status()
                    trades = response.json()
                    if not isinstance(trades, list):
                        raise ValueError("Unexpected market response")
                    buy = 0.0
                    sell = 0.0
                    count = 0
                    for trade in trades:
                        value = float(trade["p"]) * float(trade["q"])
                        if value >= threshold:
                            count += 1
                            # m=True means buyer was maker; the aggressor was selling.
                            if trade.get("m", False):
                                sell += value
                            else:
                                buy += value
                    total = buy + sell
                    if buy > sell:
                        pressure = "BUY PRESSURE"
                    elif sell > buy:
                        pressure = "SELL PRESSURE"
                    else:
                        pressure = "BALANCED"
                    ratio = abs(buy - sell) / total if total else 0.0
                    strength = min(100, round(ratio * 100 * min(1.0, count / 5.0))) if total else 0
                    item[market] = {"count": count, "buy": round(buy), "sell": round(sell),
                                    "total": round(total), "pressure": pressure, "strength": strength}
                except Exception as exc:
                    item[market] = {"error": str(exc)[:150]}
            results.append(item)
        Clock.schedule_once(lambda dt: self.finish_scan(results, threshold), 0)

    def finish_scan(self, results, threshold):
        self.busy = False
        self.scan_button.disabled = False
        self.scan_button.text = "START SCAN"
        self.last_results = results
        self.cards.clear_widgets()
        successful = 0
        total_large = 0
        for item in results:
            lines = []
            for market_name, market_title in (("spot", "SPOT"), ("futures", "FUTURES")):
                data = item.get(market_name)
                if data and "error" not in data:
                    successful += 1
                    total_large += data["count"]
                    lines.append(f"{market_title}: {data['pressure']}  |  large trades: {data['count']}")
                    lines.append(f"BUY ${data['buy']:,}   /   SELL ${data['sell']:,}")
                    lines.append(f"Flow strength: {data['strength']}/100  |  total: ${data['total']:,}")
                else:
                    message = data.get("error", "No data") if data else "No data"
                    lines.append(f"{market_title}: DATA ERROR - {message}")
            accent = GREEN if any((item.get(m) or {}).get("pressure") == "BUY PRESSURE" for m in ("spot", "futures")) else RED
            self.add_card(item["symbol"], lines, accent)

        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.summary.text = f"[b]SCAN COMPLETE[/b]  |  {successful}/16 markets  |  {total_large} large trades"
        self.status.text = f"Updated {now}  |  Threshold ${threshold:,}  |  Results are not trade advice."
        self.save_history(now, threshold, results)

    def save_history(self, timestamp, threshold, results):
        try:
            history = []
            if os.path.exists(self.history_path):
                with open(self.history_path, "r", encoding="utf-8") as file:
                    history = json.load(file)
            history.insert(0, {"time": timestamp, "threshold": threshold, "results": results})
            history = history[:50]
            with open(self.history_path, "w", encoding="utf-8") as file:
                json.dump(history, file, ensure_ascii=False)
        except Exception:
            pass

    def toggle_auto(self, *_):
        if self.auto_event is None:
            self.auto_event = Clock.schedule_interval(lambda dt: self.start_scan(), SCAN_INTERVAL_SECONDS)
            self.auto_button.text = "AUTO: ON"
            self.auto_button.background_color = GREEN
            self.status.text = "Auto scan enabled: every 60 seconds."
            self.start_scan()
        else:
            self.auto_event.cancel()
            self.auto_event = None
            self.auto_button.text = "AUTO: OFF"
            self.auto_button.background_color = PANEL
            self.status.text = "Auto scan disabled."

    def on_stop(self):
        if self.auto_event is not None:
            self.auto_event.cancel()
            self.auto_event = None


if __name__ == "__main__":
    WhaleRadarPro().run()
