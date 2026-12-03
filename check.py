import json
import os
import re
import urllib.error
import urllib.request
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

URLS = {
    "PS5 Slim Digital": "https://www.o2.sk/e-shop/produkt/sony-playstation-5-digital-d-chassis-slim",
    "PS5 Slim Bundle": "https://www.o2.sk/e-shop/produkt/sony-playstation-5-slim-1-tb-dualsense-ovladac-dobijacia-stanica",
}

STATE_FILE = "state.json"
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "o2-ps5-monitor-sk")
NTFY_URL = "https://ntfy.sh/" + NTFY_TOPIC


def clean_text(value):
    return " ".join(str(value or "").split()).strip()


def parse_stores_from_html(html):
    soup = BeautifulSoup(html, "html.parser")
    lines = [clean_text(x) for x in soup.get_text("\n").splitlines() if clean_text(x)]
    stores = []
    for i, line in enumerate(lines):
        low = line.lower()
        if "odberu" in low and "nedostupn" not in low:
            name = lines[i - 2] if i >= 2 else "Predajna"
            address = lines[i - 1] if i >= 1 else ""
            qty_match = re.search(r"\((\d+\s*ks)\)", line, re.IGNORECASE)
            qty = qty_match.group(1) if qty_match else ""
            pickup = re.sub(r"\(\d+\s*ks\)", "", line, flags=re.IGNORECASE).strip()
            stores.append({
                "store": name,
                "address": address,
                "availability": pickup,
                "qty": qty,
            })
    return stores


def inspect_product(page, url):
    page.goto(url, wait_until="networkidle", timeout=45000)
    page.wait_for_timeout(1500)
    body_text = clean_text(page.locator("body").inner_text())
    low_body = body_text.lower()

    eshop_in_stock = False
    if "na sklade na e-shope" in low_body or ("na sklade" in low_body and "nedostupný v e-shope" not in low_body):
        eshop_in_stock = True

    store_count_match = re.search(r"dostupn[ýá]\s+v\s+(\d+)\s+predajniach", low_body)
    store_count = int(store_count_match.group(1)) if store_count_match else 0

    stores = []
    if store_count > 0 or "predajniach" in low_body or "predajni" in low_body:
        triggers = page.locator("text=/predajniach|dostupnosť tovaru|osobný odber na predajni/i")
        if triggers.count() > 0:
            try:
                triggers.first.click(timeout=5000)
                page.wait_for_timeout(1500)
            except Exception:
                pass
        stores = parse_stores_from_html(page.content())

    if eshop_in_stock and stores:
        status = "eshop_and_stores"
    elif eshop_in_stock:
        status = "eshop_in_stock"
    elif stores or store_count > 0:
        status = "stores_only"
    elif "dočasne nedostupný" in low_body or "nedostupný" in low_body:
        status = "out_of_stock"
    else:
        status = "unknown"

    return {
        "status": status,
        "eshop_in_stock": eshop_in_stock,
        "stores": stores,
    }


def format_store_summary(stores):
    if not stores:
        return ""
    parts = []
    for s in stores:
        info = s["store"]
        details = []
        if s["availability"]:
            details.append(s["availability"])
        if s["qty"]:
            details.append(s["qty"])
        if details:
            info = info + " (" + ", ".join(details) + ")"
        parts.append(info)
    return " | ".join(parts)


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


def main():
    previous_state = load_state()
    current_state = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(locale="sk-SK")
        page = context.new_page()

        for name, url in URLS.items():
            try:
                result = inspect_product(page, url)
            except Exception as e:
                print("[" + name + "] Chyba: " + str(e))
                result = previous_state.get(name, {
                    "status": "unknown",
                    "eshop_in_stock": False,
                    "stores": [],
                })

            current_state[name] = result
            old_result = previous_state.get(name, {})
            store_text = format_store_summary(result.get("stores", []))
            print("[" + name + "] Stav: " + result["status"] + " | Predajne: " + (store_text or "ziadne"))

            changed = json.dumps(result, sort_keys=True) != json.dumps(old_result, sort_keys=True)
            has_stock = result["status"] in ("eshop_in_stock", "eshop_and_stores", "stores_only")

            if changed and has_stock:
                msg_parts = []
                if result["eshop_in_stock"]:
                    msg_parts.append("Na sklade na e-shope")
                if store_text:
                    msg_parts.append("Predajne: " + store_text)
                send_ntfy(
                    title="PS5 O2: " + name,
                    message=" / ".join(msg_parts),
                    url=url,
                )

        browser.close()

    save_state(current_state)


if __name__ == "__main__":
    main()
