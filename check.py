import json
import os
import re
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
    buttons = [
        "button:has-text('Prijať všetko')",
        "button:has-text('Súhlasím')",
        "button:has-text('Povoliť všetko')",
        "button:has-text('Odmietnuť všetko')",
    ]
    for sel in buttons:
        try:
            loc = page.locator(sel).first
            if loc.is_visible(timeout=800):
                loc.click(timeout=1200)
                page.wait_for_timeout(300)
                return
        except Exception:
            pass


def parse_eshop_status(low_body):
    if "nedostupný v e-shope" in low_body or "v e-shope nedostupný" in low_body:
        return False, "nie"

    m_more = re.search(r"na\s+sklade\s+viac\s+ako\s+(\d+)\s*ks", low_body)
    if m_more:
        return True, "viac ako " + m_more.group(1) + " ks"

    m_pcs = re.search(r"na\s+sklade\s+(\d+)\s*ks", low_body)
    if m_pcs:
        return True, m_pcs.group(1) + " ks"

    if "na sklade na e-shope" in low_body or "na sklade" in low_body:
        return True, "ano"

    return False, "nie"


def open_stores_modal(page):
    patterns = [
        re.compile(r"dostupn[ýá]\s+v\s+\d+\s+predajniach", re.IGNORECASE),
        re.compile(r"dostupn[ýá]\s+v\s+1\s+predajni", re.IGNORECASE),
        re.compile(r"\bv\s+\d+\s+predajniach\b", re.IGNORECASE),
        re.compile(r"\bv\s+1\s+predajni\b", re.IGNORECASE),
    ]
    for pat in patterns:
        try:
            loc = page.get_by_text(pat).first
            if loc.is_visible(timeout=800):
                loc.scroll_into_view_if_needed(timeout=1500)
                loc.click(timeout=1800)
                page.wait_for_timeout(700)
                return True
        except Exception:
            pass

    for sel in ["button:has-text('predajň')", "a:has-text('predajň')", "button:has-text('Dostupnosť')"]:
        try:
            loc = page.locator(sel).first
            if loc.is_visible(timeout=800):
                loc.scroll_into_view_if_needed(timeout=1500)
                loc.click(timeout=1800)
                page.wait_for_timeout(700)
                return True
        except Exception:
            pass

    return False


def get_store_title(lines, idx):
    ignore_exact = {"dostupnosť tovaru", "osobný odber na predajni", "vyhľadať predajňu"}
    ignore_start = ("ihneď k odberu", "k odberu zajtra", "k odberu", "nedostupný")

    step = 1
    while step <= 3:
        pos = idx - step
        if pos < 0:
            break
        item = lines[pos]
        low_item = item.lower()
        if item.isdigit() or low_item in ignore_exact or low_item.startswith(ignore_start):
            step += 1
            continue
        if re.search(r"\b\d{3}\s?\d{2}\b", item) and pos - 1 >= 0:
            above = lines[pos - 1]
            if above and not above.lower().startswith(ignore_start):
                return above
        return item
    return ""


def read_modal_stores(page):
    found = []
    seen = set()
    try:
        modal = page.locator("[role='dialog'], [class*='modal'], [class*='drawer']").last
        if not modal.is_visible(timeout=1000):
            return found
        raw = modal.inner_text()
        lines = [clean_text(x) for x in raw.splitlines() if clean_text(x)]
        for idx, line in enumerate(lines):
            low_line = line.lower()
            has_pickup = ("ihneď k odberu" in low_line) or ("k odberu" in low_line)
            if has_pickup and "nedostupný" not in low_line:
                title = get_store_title(lines, idx)
                entry = (title + " - " + line) if title else line
                if entry not in seen:
                    seen.add(entry)
                    found.append(entry)
    except Exception:
        pass
    return found


def extract_stores(page, low_body):
    count = 0
    m_pl = re.search(r"dostupn[ýá]\s+v\s+(\d+)\s+predajniach", low_body)
    m_sg = re.search(r"dostupn[ýá]\s+v\s+1\s+predajni", low_body)
    if m_pl:
        count = int(m_pl.group(1))
    elif m_sg:
        count = 1

    if count == 0 and "predajni" not in low_body and "predajniach" not in low_body:
        return 0, []

    stores = []
    if open_stores_modal(page):
        stores = read_modal_stores(page)

    if not stores:
        m_txt = re.search(r"(dostupn[ýá]\s+v\s+(?:\d+\s+predajniach|1\s+predajni))", low_body)
        if m_txt and "0 predajniach" not in m_txt.group(1):
            stores.append(clean_text(m_txt.group(1)))

    final_count = len(stores) if stores else count
    return final_count, stores


def inspect_product(page, url):
    page.goto(url, wait_until="domcontentloaded", timeout=25000)
    page.wait_for_timeout(1200)
    dismiss_cookies(page)
    page.wait_for_timeout(400)

    low_body = clean_text(page.locator("body").inner_text()).lower()
    eshop_in_stock, eshop_detail = parse_eshop_status(low_body)
    store_count, stores = extract_stores(page, low_body)

    return {
        "eshop_in_stock": eshop_in_stock,
        "eshop_detail": eshop_detail,
        "store_count": store_count,
        "stores": stores,
    }


def format_state_block(st):
    eshop = st.get("eshop_detail") or ("ano" if st.get("eshop_in_stock") else "nie")
    cnt = st.get("store_count", 0)
    stores = st.get("stores") or []
    out = ["E-shop: " + eshop, "Predajne: " + str(cnt)]
    if stores:
        for s in stores:
            out.append("- " + s)
    else:
        out.append("- ziadne")
    return "\n".join(out)


def format_change_message(old_st, new_st):
    return "TERAZ:\n" + format_state_block(new_st) + "\n\nPREDTYM:\n" + format_state_block(old_st)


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
    safe_title = title.encode("ascii", errors="ignore").decode("ascii").strip() or "PS5 O2"
    headers = {
        "Title": safe_title,
        "Priority": "high",
        "Click": url,
    }
    req = urllib.request.Request(NTFY_URL, data=message.encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            resp.read()
        print("Odoslana ntfy notifikacia: " + safe_title)
    except urllib.error.URLError as e:
        print("Chyba ntfy: " + str(e))


def get_prev_current(entry):
    if not isinstance(entry, dict):
        return None
    if isinstance(entry.get("current"), dict):
        return entry["current"]
    return entry


def run_once(state_map):
    updated = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(locale="sk-SK", viewport={"width": 1280, "height": 900})
        page = context.new_page()

        for name, url in URLS.items():
            rec = state_map.get(name) if isinstance(state_map.get(name), dict) else {}
            prev_cur = get_prev_current(rec)
            prev_hist = rec.get("previous") if isinstance(rec.get("previous"), dict) else None

            try:
                new_cur = inspect_product(page, url)
            except Exception as e:
                print("[" + name + "] Chyba: " + str(e))
                new_cur = prev_cur or {
                    "eshop_in_stock": False,
                    "eshop_detail": "nie",
                    "store_count": 0,
                    "stores": [],
                }

            print("[" + name + "]\n" + format_state_block(new_cur))

            if prev_cur is not None and new_cur != prev_cur:
                send_ntfy(title="PS5 O2: " + name, message=format_change_message(prev_cur, new_cur), url=url)
                updated[name] = {"current": new_cur, "previous": prev_cur}
            else:
                updated[name] = {"current": new_cur, "previous": prev_hist}

        browser.close()
    return updated


def main():
    state = load_state()
    state = run_once(state)
    save_state(state)


if __name__ == "__main__":
    main()
