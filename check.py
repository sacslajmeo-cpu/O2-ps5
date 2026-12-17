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
            cnt = loc.count()
            for idx in range(min(cnt, 10)):
                target = loc.nth(idx)
                if not target.is_visible():
                    continue
                if pat.pattern.startswith("predajniach") and not is_blue_or_clickable(target):
                    continue
                target.scroll_into_view_if_needed(timeout=2000)
                try:
                    target.click(timeout=2500)
                except Exception:
                    target.locator("xpath=ancestor::*[self::a or self::button or @role='button'][1]").click(timeout=2500)
                page.wait_for_timeout(1500)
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
                loc.first.scroll_into_view_if_needed(timeout=2000)
                loc.first.click(timeout=2500)
                page.wait_for_timeout(1500)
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
                        close_btn.click(timeout=1500)
                        page.wait_for_timeout(500)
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
    page.goto(url, wait_until="domcontentloaded", timeout=45000)
    page.wait_for_timeout(2500)
    dismiss_cookies(page)
    page.wait_for_timeout(1500)

    body_text = clean_text(page.locator("body").inner_text())
    low_body = body_text.lower()

    eshop_in_stock, eshop_detail = parse_eshop_status(low_body)
    store_count, stores = extract_stores(page, low_body)

    return {
        "eshop_in_stock": eshop_in_stock,
        "eshop_detail": eshop_detail,
        "store_count": store_count,
        "stores":
