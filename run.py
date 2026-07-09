"""Start moneybox locally: python run.py"""

import threading
import time
import webbrowser

import uvicorn

URL = "http://127.0.0.1:8477"


def open_browser() -> None:
    time.sleep(1.2)
    webbrowser.open(URL)


if __name__ == "__main__":
    print(
        "\n  moneybox — personal finance manager\n"
        f"  opening {URL} (local only, nothing leaves this laptop)\n"
    )
    threading.Thread(target=open_browser, daemon=True).start()
    uvicorn.run("app.main:app", host="127.0.0.1", port=8477, log_level="warning")
