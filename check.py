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
    js_code = (
        "(el) => {"
        "let cur = el;"
        "let clickable = false;"
        "let blue = false;"
        "for (let i = 0; i < 4 && cur; i++) {"
        "const tag = (cur.tagName || '').toLowerCase();"
        "const style = window.getComputedStyle(cur);"
        "const role = (cur.getAttribute('role') || '').toLowerCase();"
        "if (tag === 'a' || tag === 'button' || role === 'button' || cur.hasAttribute('onclick') || style.cursor === 'pointer') {"
        "clickable = true;"
        "}"
        "const color = style.color || '';"
        "const m = color.match(/rgba?\\(\\s*(\\d+)\\s*,\\s*(\\d+)\\s*,\\s*(\\d+)/i);"
        "if (m) {"
        "const r = parseInt(m[1], 10);"
        "const b = parseInt(m[3], 10);"
        "if (b > r + 40 && b > 110) {"
        "blue = true;"
        "}"
        "}"
        "cur = cur.parentElement;"
        "}"
        "return { clickable: clickable, blue: blue };"
        "}"
    )
    try:
        info = locator.evaluate(js_code)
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
                loc.first.scroll_into_view_if
