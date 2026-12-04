import json
import os
import re
import time
import urllib.error
import urllib.request
from playwright.sync_api import sync_playwright

URLS = {
    "PS5 Slim Digital": "https://www.o2.sk/e-shop/produkt/sony-playstation-5-digital-d-chassis-slim",
    "PS5 Slim Bundle": "https://www.o2.sk/e-shop/produkt/sony-playstation-5-slim-plus-dualsense-white-plus-dobijacia-stanica",
}

STATE_FILE = "state.json"
NTFY_TOPIC = "slajm-ps5-o2-7391"
NTFY_URL = "https://ntfy.sh/" + NTFY_TOPIC


def clean_text(value):
    return " ".join(str(value or "").split()).strip()


def dismiss_cookies(page):
    selectors = [
        "button:has-text('Prijať všetko')",
        "button:has-text('Súhlasím')",
        "button:has-text('Povoliť všetko')",
        "button:has-text('Odmietnuť všetko')",
        "[id*='cookie'] button",
    ]
    for sel in selectors:
        try:
            btn = page.locator(sel)
            if btn.count() > 0 and btn.first.is_visible():
                btn.first.click(timeout=2000)
                page.wait_for_timeout(800)
                return
        except Exception:
            pass


def inspect_product(page, url):
    page.goto(url, wait_until="domcontentloaded", timeout=45000)
    page.wait_for_timeout(2500)
    dismiss_cookies(page)
    page.wait_for_timeout(1500)

    body_text = clean_text(page.locator("body").inner_text())
    low_body = body_text.lower()

    eshop_in_stock = False
    if "na sklade na e-shope" in low_body or (
        "na sklade" in low_body and "nedostupný v e-shope" not in low_body
    ):
        eshop_in_stock = True

    store_count = 0
    match_plural = re.search(r"dostupn[ýá]\s+v\s+(\d+)\s+predajniach", low_body)
    match_singular = re.search(r"dostupn[ýá]\s+v\s+1\s+predajni", low_body)
    if match_plural:
        store_count = int(match_plural.group(1))
    elif match_singular:
        store_count = 1

    return {
        "eshop_in_stock": eshop_in_stock,
        "store_count": store_count,
    }


def format_message(result):
    eshop_text = "ano" if result["eshop_in_stock"] else "nie"
    return "E-shop: " + eshop_text + " | Predajne: " + str(result["store_count"])


def load_state():
    if not os.path.exists(STATE_FILE):
        return {}
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)


def send_ntfy(title, message, url):
    headers = {
        "Title": title.encode("utf-8"),
        "Priority": "high",
        "Click": url,
    }
    req = urllib.request.Request(
        NTFY_URL,
        data=message.encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            resp.read()
        print("Odoslana ntfy notifikacia: " + title)
    except urllib.error.URLError as e:
        print("Chyba ntfy: " + str(e))


def run_once(previous_state):
    current_state = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            locale="sk-SK",
            viewport={"width": 1280, "height": 900},
        )
        page = context.new_page()

        for name, url in URLS.items():
            try:
                result = inspect_product(page, url)
            except Exception as e:
                print("[" + name + "] Chyba: " + str(e))
                result = previous_state.get(name, {
                    "eshop_in_stock": False,
                    "store_count": 0,
                })

            current_state[name] = result
            old_result = previous_state.get(name)
            summary = format_message(result)
            print("[" + name + "] " + summary)

            if old_result is not None and result != old_result:
                send_ntfy(
                    title="PS5 O2: " + name,
                    message=summary,
                    url=url,
                )

        browser.close()

    return current_state


def main():
    state = load_state()
    rounds = 4
    sleep_seconds = 60

    for i in range(rounds):
        print("Kontrola " + str(i + 1) + "/" + str(rounds))
        state = run_once(state)
        if i < rounds - 1:
            time.sleep(sleep_seconds)

    save_state(state)


if __name__ == "__main__":
    main()
