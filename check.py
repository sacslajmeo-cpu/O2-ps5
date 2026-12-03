import json
import os
import urllib.error
import urllib.request
from bs4 import BeautifulSoup

URLS = {
    "PS5 Slim": "https://www.o2.sk/e-shop/produkt/sony-playstation-5-d-chassis-slim",
    "PS5 Slim Digital": "https://www.o2.sk/e-shop/produkt/sony-playstation-5-digital-d-chassis-slim",
}

STATE_FILE = "state.json"
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "o2-ps5-monitor-sk")
NTFY_URL = "https://ntfy.sh/" + NTFY_TOPIC
TEST_NOTIFY = os.environ.get("TEST_NOTIFY", "").strip() == "1"

OUT_OF_STOCK_PHRASES = [
    "docasne nedostupn",
    "dočasne nedostupn",
    "nedostupn",
    "momentalne nedostupn",
    "momentálne nedostupn",
    "vypredan",
    "nie je skladom",
]

IN_STOCK_PHRASES = [
    "na sklade",
    "skladom",
    "ihned k odberu",
    "ihneď k odberu",
    "do 24 hodin",
    "do 24 hodín",
    "do 48 hodin",
    "do 48 hodín",
]


def fetch_page(url):
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "sk-SK,sk;q=0.9,en;q=0.8",
    }
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def detect_stock(html):
    soup = BeautifulSoup(html, "html.parser")
    text = " ".join(soup.get_text(" ", strip=True).lower().split())

    for phrase in OUT_OF_STOCK_PHRASES:
        if phrase in text:
            return "out_of_stock"

    for phrase in IN_STOCK_PHRASES:
        if phrase in text:
            return "in_stock"

    return "unknown"


def load_state():
    if not os.path.exists(STATE_FILE):
        return {}
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                return data
            return {}
    except Exception:
        return {}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)


def send_ntfy(title, message, url=None):
    headers = {
        "Title": title.encode("utf-8"),
        "Priority": "high",
    }
    if url:
        headers["Click"] = url

    req = urllib.request.Request(
        NTFY_URL,
        data
