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

OUT_PHRASES = [
    "docasne nedostupn",
    "dočasne nedostupn",
    "nedostupn",
    "momentalne nedostupn",
    "momentálne nedostupn",
    "vypredan",
    "nie je skladom",
]

IN_PHRASES = [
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
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36"
    headers = {"User-Agent": ua, "Accept-Language": "sk-SK,sk;q=0.9,en;q=0.8"}
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def detect_stock(html):
    soup = BeautifulSoup(html, "html.parser")
    raw_text = soup.get_text(" ", strip=True).lower()
    text = " ".join(raw_text.split())
    for phrase in OUT_PHRASES:
        if phrase in text:
            return "out_of_stock"
    for phrase in IN_PHRASES:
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
    headers = {"Title": title.encode("utf-8"), "Priority": "high"}
    if url:
        headers["Click"] = url
    payload = message.encode("utf-8")
    req = urllib.request.Request(NTFY_URL, data=payload, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            resp.read()
        print("Odoslana ntfy notifikacia: " + title)
    except urllib.error.URLError as e:
        print("Chyba ntfy: " + str(e))


def main():
    previous_state = load_state()
    current_state = {}
    for name, url in URLS.items():
        try:
            html = fetch_page(url)
            status = detect_stock(html)
        except Exception as e:
            print("[" + name + "] Chyba: " + str(e))
            status = previous_state.get(name, "unknown")
        current_state[name] = status
        old_status = previous_state.get(name)
        print("[" + name + "] Stav: " + status + " (predosly: " + str(old_status) + ")")
        should_notify = (status == "in_stock" and old_status != "in_stock") or TEST_NOTIFY
        if should_notify:
            send_ntfy("SKLADOM: " + name, name + " je na O2.sk skladom", url)
    save_state(current_state)


if __name__ == "__main__":
    main()
