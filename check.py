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
                btn.first.click(timeout=1200)
                page.wait_for_timeout(300)
                return
        except Exception:
            pass


def parse_eshop_status(low_body):
    if "nedostupný v e-shope" in low_body or "v e-shope nedostupný" in low_body:
        return False, "nie"

    match_more_than = re.search(r"na\s+sklade\s+viac\s+ako\s+(\d+)\s*ks", low_body)
    if match_more_than:
        return True, "viac ako " + match_more_than.group(1) + " ks"

    match_exact_pcs = re.search(r"na\s+sklade\s+(\d+)\s*ks", low_body)
    if match_exact_pcs:
        return True, match_exact_pcs.group(1) + " ks"

    if "na sklade na e-shope" in low_body or "na sklade" in low_body:
        return True, "ano"

    return False, "nie"


def is_blue_or_clickable(locator):
    try:
        info = locator.evaluate(
            """(el) => {
                let cur = el;
                let clickable = false;
                let blue = false;
                for (let i = 0; i < 4 && cur; i++) {
                    const tag = (cur.tagName || '').toLowerCase();
                    const style = window.getComputedStyle(cur);
                    const role = (cur.getAttribute('role') || '').toLowerCase();
                    if (tag === 'a' || tag === 'button' || role === 'button' || cur.hasAttribute('onclick') || style.cursor === 'pointer') {
                        clickable = true;
                    }
                    const color = style.color || '';
                    const m = color.match(/rgba?\\(\\s*(\\d+)\\s*,\\s*(\\d+)\\s*,\\s*(\\d+)/i);
                    if (m) {
                        const r = parseInt(m[1], 10);
                        const g = parseInt(m[2], 10);
                        const b = parseInt(m[3], 10);
                        if (b > r + 40 && b > 110) {
                            blue = true;
                        }
                    }
                    cur = cur.parentElement;
                }
                return { clickable, blue };
            }"""
        )
        return bool(info.get("clickable") or info.get("blue"))
    except Exception:
        return False


def click_store_link(page):
    store_text_patterns = [
        re.compile(r"dostupn[ýá]\s+v\s+\d+\s+predajniach", re.IGNORECASE),
        re.compile(r"dostupn[ýá]\s+v\s+1\s+predajni", re.IGNORECASE),
        re.compile(r"\bv\s+\d+\s+predajniach\b", re.IGNORECASE),
        re.compile(r"\bv\s+1\s+predajni\b", re.IGNORECASE),
        re.compile(r"predajniach|predajni", re.IGNORECASE),
    ]

    for pat in store_text_patterns:
        try:
            loc = page.get_by_text(pat)
            cnt = min(loc.count(), 8)
            for idx in range(cnt):
                target = loc.nth(idx)
                if not target.is_visible():
                    continue
                if pat.pattern.startswith("predajniach") and not is_blue_or_clickable(target):
                    continue
                target.scroll_into_view_if_needed(timeout=1500)
                try:
                    target.click(timeout=1800)
                except Exception:
                    target.locator("xpath=ancestor::*[self::a or self::button or @role='button'][1]").click(timeout=1800)
                page.wait_for_timeout(700)
                return True
        except Exception:
            pass

    fallback_selectors = [
        "button:has-text('predajň')",
        "a:has-text('predajň')",
        "button:has-text('Dostupnosť')",
        "a:has-text('Dostupnosť')",
        "[data-testid*='store']",
        "[class*='store'] button",
        "[class*='predajn']",
    ]
    for sel in fallback_selectors:
        try:
            loc = page.locator(sel)
            if loc.count() > 0 and loc.first.is_visible():
                loc.first.scroll_into_view_if_needed(timeout=1500)
                loc.first.click(timeout=1800)
                page.wait_for_timeout(700)
                return True
        except Exception:
            pass

    return False


def extract_stores(page, low_body):
    available_stores = []

    summary_count = 0
    match_plural = re.search(r"dostupn[ýá]\s+v\s+(\d+)\s+predajniach", low_body)
    match_singular = re.search(r"dostupn[ýá]\s+v\s+1\s+predajni", low_body)
    if match_plural:
        summary_count = int(match_plural.group(1))
    elif match_singular:
        summary_count = 1

    if summary_count == 0 and "predajni" not in low_body and "predajniach" not in low_body:
        return 0, []

    opened_modal = click_store_link(page)

    if opened_modal:
        try:
            modal_loc = page.locator("[role='dialog'], [class*='modal'], [class*='drawer']").last
            if modal_loc.count() > 0 and modal_loc.is_visible():
                raw_modal_text = modal_loc.inner_text()
                lines = [clean_text(line) for line in raw_modal_text.splitlines() if clean_text(line)]

                status_keywords = ("ihneď k odberu", "k odberu zajtra", "k odberu", "nedostupný")
                seen = set()

                for idx, line in enumerate(lines):
                    low_line = line.lower()
                    if any(k in low_line for k in ("ihneď k odberu", "k odberu zajtra", "k odberu")) and "nedostupný" not in low_line:
                        store_name = ""
                        for back in range(1, 4):
                            if idx - back >= 0:
                                candidate = lines[idx - back]
                                low_cand = candidate.lower()
                                if low_cand in ("dostupnosť tovaru", "osobný odber na predajni", "vyhľadať predajňu"):
                                    continue
                                if any(low_cand.startswith(prefix) for prefix in status_keywords):
                                    continue
                                if re.fullmatch(r"\d+", candidate):
                                    continue
                                if re.search(r"\b\d{3}\s?\d{2}\b", candidate) and idx - back - 1 >= 0:
                                    prev_cand = clean_text(lines[idx - back - 1])
                                    if prev_cand and not any(prev_cand.lower().startswith(p) for p in status_keywords):
                                        store_name = prev_cand
                                        break
                                store_name = candidate
                                break

                        label = (store_name + " - " + line) if store_name else line
                        if label not in seen:
                            seen.add(label)
                            available_stores.append(label)

                close_btn = modal_loc.locator("button[aria-label*='close' i], button[aria-label*='zavrieť' i], button:has-text('×')").first
                if close_btn.count() > 0:
                    try:
                        close_btn.click(timeout=1000)
                    except Exception:
                        pass
        except Exception:
            pass

    if not available_stores:
        m_full = re.search(
            r"(dostupn[ýá]\s+v\s+(?:\d+\s+predajniach|1\s+predajni)(?:\s+[^.]{0,120})?)",
            low_body,
        )
        if m_full and "0 predajniach" not in m_full.group(1):
            available_stores.append(clean_text(m_full.group(1)))

    store_count = len(available_stores) if available_stores else summary_count
    return store_count, available_stores


def inspect_product(page, url):
    page.goto(url, wait_until="domcontentloaded", timeout=25000)
    page.wait_for_timeout(1200)
    dismiss_cookies(page)
    page.wait_for_timeout(500)

    body_text = clean_text(page.locator("body").inner_text())
    low_body = body_text.lower()

    eshop_in_stock, eshop_detail = parse_eshop_status(low_body)
    store_count, stores = extract_stores(page, low_body)

    return {
        "eshop_in_stock": eshop_in_stock,
        "eshop_detail": eshop_detail,
        "store_count": store_count,
        "stores": stores,
    }


def format_state_block(state_obj):
    eshop_detail = state_obj.get("eshop_detail") or (
        "ano" if state_obj.get("eshop_in_stock") else "nie"
    )
    count = state_obj.get("store_count", 0)
    stores = state_obj.get("stores") or []

    lines = [
        "E-shop: " + eshop_detail,
        "Predajne: " + str(count),
    ]
    if stores:
        for s in stores:
            lines.append("- " + s)
    else:
        lines.append("- ziadne")
    return "\n".join(lines)


def format_change_message(old_obj, new_obj):
    return (
        "TERAZ:\n" + format_state_block(new_obj) + "\n\n"
        + "PREDTYM:\n" + format_state_block(old_obj)
    )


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


def normalize_entry(raw_entry):
    if not isinstance(raw_entry, dict):
        return None
    if "current" in raw_entry and isinstance(raw_entry["current"], dict):
        return raw_entry["current"]
    return raw_entry


def run_once(state_map):
    updated_map = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            locale="sk-SK",
            viewport={"width": 1280, "height": 900},
        )
        page = context.new_page()

        for name, url in URLS.items():
            prev_record = state_map.get(name) if isinstance(state_map.get(name), dict) else {}
            prev_current = normalize_entry(prev_record)
            prev_history = prev_record.get("previous") if isinstance(prev_record.get("previous"), dict) else None

            try:
                new_current = inspect_product(page, url)
            except Exception as e:
                print("[" + name + "] Chyba: " + str(e))
                new_current = prev_current or {
                    "eshop_in_stock": False,
                    "eshop_detail": "nie",
                    "store_count": 0,
                    "stores": [],
                }

            print("[" + name + "]\n" + format_state_block(new_current))

            if prev_current is not None and new_current != prev_current:
                msg = format_change_message(prev_current, new_current)
                send_ntfy(
                    title="PS5 O2: " + name,
                    message=msg,
                    url=url,
                )
                updated_map[name] = {
                    "current": new_current,
                    "previous": prev_current,
                }
            else:
                updated_map[name] = {
                    "current": new_current,
                    "previous": prev_history,
                }

        browser.close()

    return updated_map


def main():
    state = load_state()
    rounds = 1
    sleep_seconds = 0

    for i in range(rounds):
        print("Kontrola " + str(i + 1) + "/" + str(rounds))
        state = run_once(state)
        if i < rounds - 1:
            time.sleep(sleep_seconds)

    save_state(state)


if __name__ == "__main__":
    main()
