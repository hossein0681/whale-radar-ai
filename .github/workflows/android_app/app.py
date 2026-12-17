
import threading
import requests

from kivy.app import App
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.clock import Clock


class WhaleRadar(App):
    def build(self):
        self.layout = BoxLayout(
            orientation="vertical",
            padding=15,
            spacing=12
        )

        self.layout.add_widget(Label(
            text="WHALE RADAR AI",
            font_size=25,
            bold=True,
            size_hint_y=0.2
        ))

        self.result = Label(
            text="برای شروع اسکن دکمه را بزنید",
            font_size=16
        )
        self.layout.add_widget(self.result)

        btn = Button(
            text="شروع اسکن نهنگ‌ها",
            size_hint_y=0.2
        )
        btn.bind(on_press=self.start_scan)
        self.layout.add_widget(btn)

        return self.layout

    def start_scan(self, instance):
        self.result.text = "در حال دریافت اطلاعات..."
        threading.Thread(
            target=self.scan,
            daemon=True
        ).start()

    def scan(self):
        coins = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
        lines = []

        for coin in coins:
            try:
                url = (
                    "https://fapi.binance.com/fapi/v1/aggTrades"
                    f"?symbol={coin}&limit=100"
                )

                data = requests.get(
                    url, timeout=20
                ).json()

                buys = 0
                sells = 0
                count = 0

                for trade in data:
                    value = float(trade["p"]) * float(trade["q"])

                    if value >= 100000:
                        count += 1
                        if trade["m"]:
                            sells += value
                        else:
                            buys += value

                pressure = "BUY" if buys > sells else "SELL"

                lines.append(
                    f"{coin}\n"
                    f"Large trades: {count}\n"
                    f"BUY: ${buys:,.0f}\n"
                    f"SELL: ${sells:,.0f}\n"
                    f"PRESSURE: {pressure}\n"
                )

            except Exception as e:
                lines.append(f"{coin}: Error: {e}")

        Clock.schedule_once(
            lambda dt: self.show_result("\n".join(lines))
        )

    def show_result(self, text):
        self.result.text = text


if __name__ == "__main__":
    WhaleRadar().run()
