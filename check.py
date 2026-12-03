import json
import os
import urllib.request
from bs4 import BeautifulSoup

NTFY_TOPIC = "slajm-ps5-o2-7391"
STATE_FILE = "state.json"

URLS = {
    "PS5 Slim + ovládače a stanica": "https://www.o2.sk/e-shop/produkt/sony-playstation-5-slim-plus-dualsense-white-plus-dobijacia-stanica",
    "PS5 Slim Digital": "https://www.o2.sk/e-shop/produkt/sony-playstation-5-digital-d-chassis-slim
    ",
}


def posli_notifikaciu(sprava: str, url: str):
  req = urllib.request.Request(
      f"https://ntfy.sh/{NTFY_TOPIC}",
      data=sprava.encode("utf-8"),
      headers={
          "Title": "O2 PS5 – Zmena dostupnosti",
          "Priority": "high",
          "Click": url,
      },
  )
  urllib.request.urlopen(req, timeout=15)


def nacitaj_stav() -> dict:
  if os.path.exists(STATE_FILE):
    with open(STATE_FILE, "r", encoding="utf-8") as f:
      return json.load(f)
  return {}


def uloz_stav(stav: dict):
  with open(STATE_FILE, "w", encoding="utf-8") as f:
    json.dump(stav, f, ensure_ascii=False, indent=2)


def ziskaj_udaje(url: str) -> dict:
  req = urllib.request.Request(
      url,
      headers={
          "User-Agent": (
              "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
          )
      },
  )
  html = urllib.request.urlopen(req, timeout=20).read().decode(
      "utf-8", errors="ignore"
  )
  text = " ".join(BeautifulSoup(html, "html.parser").get_text().split())
  lower = text.lower()

  if "vypredané" in lower or "nie je skladom" in lower:
    eshop = "nedostupne"
  elif "skladom" in lower or "do košíka" in lower or "objednať" in lower:
    eshop = "dostupne"
  else:
    eshop = "neznamy"

  # Sem prídu konkrétne názvy pobočiek, keď sa napoja na ich zdroj dát/API
  pobocky = []

  return {
      "eshop": eshop,
      "pobocky": sorted(set(pobocky)),
  }


def main():
  stary = nacitaj_stav()
  novy = {}

  for nazov, url in URLS.items():
    aktualny = ziskaj_udaje(url)
    novy[nazov] = aktualny

    predch = stary.get(nazov)
    if not predch:
      continue

    zmeny = []
    if aktualny["eshop"] != predch["eshop"]:
      zmeny.append(f"E-shop: {predch['eshop']} -> {aktualny['eshop']}")

    stare_p = set(predch.get("pobocky", []))
    nove_p = set(aktualny.get("pobocky", []))

    pribudli = sorted(nove_p - stare_p)
    zmizli = sorted(stare_p - nove_p)

    if pribudli:
      zmeny.append("Pribudli pobočky: " + ", ".join(pribudli))
    if zmizli:
      zmeny.append("Zmizli pobočky: " + ", ".join(zmizli))

    if zmeny:
      sprava = f"{nazov}\n" + "\n".join(zmeny) + f"\n{url}"
      posli_notifikaciu(sprava, url)

  uloz_stav(novy)


if __name__ == "__main__":
  main()
