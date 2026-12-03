import json
import os
import re
import urllib.error
import urllib.request
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

URLS = {
    "PS5 Slim Digital": "https://www.o2.sk/e-shop/produkt/sony-playstation-5-digital-d-chassis-slim",
    "PS5 Slim Bundle": "https://www.o2.sk/e-shop/produkt/sony-playstation-5-slim-plus-dualsense-white-plus-dobijacia-stanica",
}

STATE_FILE = "state.json"
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "o2-ps5-monitor-sk")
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


def parse_stores_from_html(html):
    soup = BeautifulSoup(html, "html.parser")
    lines = [clean_text(x) for x in soup.get_text("\n").splitlines() if clean_text(x)]
    stores = []
    seen = set()

    for i, line in enumerate(lines):
        low = line.lower()
        if ("odberu" in low or "skladom" in low) and "nedostupn" not in low and "e-shop" not in low:
            if "(" not in line and "hod" not in low and "ihneď" not in low and "zajtra" not in low:
                continue
            name = lines[i - 2] if i >= 2 else "Predajna"
            address = lines[i - 1] if i >= 1 else ""
            qty_match = re.search(r"\((\d+\s*ks)\)", line, re.IGNORECASE)
            qty = qty_match.group(1) if qty_match else "1 ks"
            pickup = re.sub(r"\(\d+\s*ks\)", "", line, flags=re.IGNORECASE).strip()

            key = (name, pickup, qty)
            if key in seen:
                continue
            seen.add(key)

            stores.append({
                "store": name,
                "address": address,
                "pickup_time": pickup,
                "qty": qty,
            })
    return stores


def inspect_product(page, url):
    page.goto(url, wait_until="domcontentloaded", timeout=45000)
    page.wait_for_timeout(2500)
    dismiss_cookies(page)
    page.wait_for_timeout(2000)

    body_text = clean_text(page.locator("body").inner_text())
    low_body = body_text.lower()

    eshop_in_stock = False
    eshop_label = "Nedostupny v e-shope"

    if "na sklade na e-shope" in low_body or (
        "na sklade" in low_body and "nedostupný v e-shope" not in low_body
    ):
        eshop_in_stock = True
        eshop_label = "Na sklade na e-shope"
    elif "dočasne nedostupný" in low_body:
        eshop_label = "Docasne nedostupny"

    store_count_match = re.search(r"(\d+)\s+predajniach", low_body)
    parsed_count = int(store_count_match.group(1)) if store_count_match else 0

    clicked = False
    for sel in [
        "a:has-text('predajniach')",
        "button:has-text('predajniach')",
        "text=/\\d+\\s+predajniach/i",
        "text=/predajniach/i",
    ]:
        try:
            loc = page.locator(sel)
            if loc.count() > 0:
                loc.first.click(timeout=4000, force=True)
                clicked = True
                page.wait_for_timeout(2500)
                break
        except Exception:
            pass

    if not clicked and parsed_count > 0:
        try:
            page.goto(url + "#open-stock-modal", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(2500)
        except Exception:
            pass

    stores = parse_stores_from_html(page.content())
    total_stores = max(parsed_count, len(stores))

    if eshop_in_stock and total_stores > 0:
        status = "eshop_and_stores"
    elif eshop_in_stock:
        status = "eshop_in_stock"
    elif total_stores > 0:
        status = "stores_only"
    elif "dočasne nedostupný" in low_body or "nedostupný" in low_body:
        status = "out_of_stock"
    else:
        status = "unknown"

    return {
        "status": status,
        "eshop_in_stock": eshop_in_stock,
        "eshop_label": eshop_label,
        "store_count": total_stores,
        "stores": stores,
    }


def build_report_text(result):
    lines = ["E-shop: " + result.get("eshop_label", "Neznamy stav")]
    count = result.get("store_count", 0)
    stores = result.get("stores", [])

    if count > 0:
        lines.append("Predajne (" + str(count) + "):")
        if stores:
            for s in stores:
                lines.append(
                    "- " + s["store"] + " | " + s["pickup_time"] + " | " + s["qty"]
                )
        else:
            lines.append("- Dostupne na " + str(count) + " predajniach (detail modalu sa nenacital)")
    else:
        lines.append("Predajne (0): nedostupne")

    return "\n".join(lines)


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
    clean_url = url.split("#")[0]
    headers = {
        "Title": title.encode("utf-8"),
        "Priority": "high",
        "Click": clean_url,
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
                    "status": "unknown",
                    "eshop_in_stock": False,
                    "eshop_label": "Chyba nacitania",
                    "store_count": 0,
                    "stores": [],
                })

            current_state[name] = result
            old_result = previous_state.get(name, {})
            report = build_report_text(result)
            print("=== " + name + " ===\n" + report)

            changed = json.dumps(result, sort_keys=True) != json.dumps(old_result, sort_keys=True)
            has_stock = result["status"] in ("eshop_in_stock", "eshop_and_stores", "stores_only")

            if changed and has_stock:
                send_ntfy(
                    title="PS5 O2: " + name,
                    message=report,
                    url=url,
                )

        browser.close()

    save_state(current_state)


if __name__ == "__main__":
    main()
