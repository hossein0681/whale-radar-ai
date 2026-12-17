
import threading
import requests
from kivy.app import App
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.clock import Clock

COINS = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
THRESHOLD = 100000

class WhaleRadar(App):
    def build(self):
        self.layout = BoxLayout(
            orientation="vertical",
            padding=15,
            spacing=10
        )

        self.layout.add_widget(Label(
            text="WHALE RADAR AI",
            font_size=25,
            bold=True,
            size_hint_y=None,
            height=60
        ))

        self.result = Label(
            text="برای شروع اسکن دکمه را بزنید",
            font_size=16
        )
        self.layout.add_widget(self.result)

        btn = Button(
            text="START SCAN",
            size_hint_y=None,
            height=55
        )
        btn.bind(on_press=self.start_scan)
        self.layout.add_widget(btn)

        return self.layout

    def start_scan(self, instance):
        self.result.text = "در حال دریافت اطلاعات بازار..."
        threading.Thread(
            target=self.scan_market,
            daemon=True
        ).start()

    def scan_market(self):
        lines = []

        for coin in COINS:
            try:
                url = "https://fapi.binance.com/fapi/v1/aggTrades"
                response = requests.get(
                    url,
                    params={"symbol": coin, "limit": 1000},
                    timeout=15
                )
                response.raise_for_status()
                trades = response.json()

                buy = 0
                sell = 0
                count = 0

                for trade in trades:
                    value = float(trade["p"]) * float(trade["q"])

                    if value >= THRESHOLD:
                        count += 1
                        if trade["m"]:
                            sell += value
                        else:
                            buy += value

                pressure = (
                    "BUY" if buy > sell
                    else "SELL" if sell > buy
                    else "NEUTRAL"
                )

                lines.append(
                    f"{coin}\n"
                    f"Large trades: {count}\n"
                    f"BUY: ${buy:,.0f}\n"
                    f"SELL: ${sell:,.0f}\n"
                    f"PRESSURE: {pressure}\n"
                )

            except Exception as e:
                lines.append(f"{coin}: ERROR - {e}")

        Clock.schedule_once(
            lambda dt: self.show_results("\n".join(lines))
        )

    def show_results(self, text):
        self.result.text = text

if __name__ == "__main__":
    WhaleRadar().run()
