"""Pack values: what opening a sealed Pokémon product is expected to return (owner's request, Dec 2026).

Reads pull_rates.json (kept by hand: each set's pack layout and published pull rates, with their sources) and the
price catalog, and writes pack_values.json for the website's /pack-value page (home.html). Run at the end of every
update_prices.py part (it only reads the catalog), or by hand: python pack_values.py

For each set in pull_rates.json it writes:
- the pull-rate slots as they are in pull_rates.json (the page does the maths, so its "leave out bulk" switch works),
- for each pick, the market prices of the set's English cards it can be (the page averages them),
- the set's 12 most valuable cards (the "chase cards"),
- the set's sealed products with their market price and how many booster packs are in them (PRODUCT_PACKS below,
  or a set's own "products" in pull_rates.json); products that aren't packs (decks, cases, displays) are left out.
Only market prices (rawMarket) are used, never the shop's own prices: this is a guide to the market, not our prices.
"""
import json
import re
from datetime import datetime, timezone

RATES_FILE = "pull_rates.json"
OUT_FILE = "pack_values.json"

ENGLISH_GAMES = (None, "Pokémon", "Pokemon")

# Booster packs in a sealed product, from its name (first match wins). A set's "products" in pull_rates.json
# (exact names, or patterns) go first; an era's ETB count differs, so it comes from the era ("etbPacks").
# Cases and displays are left out on purpose: their prices are thin and the per-box number already says it.
PRODUCT_PACKS = [
    (r"\b(case|display)\b", None),
    (r"\bhalf booster box\b", 18),
    (r"\bbooster box\b", 36),
    (r"\bpokemon center elite trainer box\b.*\[set of 2\]", "pcEtb*2"),
    (r"\belite trainer boxes? \[set of 2\]", "etb*2"),
    (r"\bpokemon center elite trainer box\b", "pcEtb"),
    (r"\belite trainer box\b", "etb"),
    (r"\bbooster bundle\b(?!.*\+)", 6),
    (r"\bsleeved booster pack bundle \[set of 8\]", 8),
    (r"\b(sleeved )?booster pack (art )?bundle \[set of 4\]", 4),
    (r"\bsleeved booster pack bundle \[set of 4\]", 4),
    (r"\b3 pack blisters?\b(?!.*\[set of)", 3),
    (r"\b3 pack blister \[set of 2\]", 6),
    (r"\b2-pack blister\b", 2),
    (r"\bpremium checklane blister\b(?!.*\[set of)", 2),
    (r"\bsingle pack blister\b(?!.*\[set of)", 1),
    (r"\bsingle pack blister \[set of 2\]", 2),
    (r"\bmini tin\b(?!.*\[set of)", 2),
    (r"\bbuild & battle box\b", 4),
    (r"\b(sleeved )?booster pack\b", 1),
    (r"\bsleeved booster\b", 1),
]


def product_packs(name, era, overrides):
    low = name.lower()
    for pattern, packs in list(overrides.items()):
        if pattern.lower() == low or re.search(pattern, name, re.I):
            return packs
    for pattern, packs in PRODUCT_PACKS:
        if re.search(pattern, low):
            if isinstance(packs, str):
                key, _, times = packs.partition("*")
                base = era.get(key)
                return base * int(times or 1) if base else None
            return packs
    return None


def english(entry):
    return entry.get("game") in ENGLISH_GAMES


def build(catalog, rates):
    eras = rates.get("eras") or {}
    out_sets = []
    for s in rates.get("sets") or []:
        if not s.get("slots"):
            continue
        names = [s["name"]] + list(s.get("alsoNamed") or [])
        era = eras.get(s.get("era")) or {}
        # The set's English cards, once each (an old-style and a TCGplayer entry of the same printing are rare,
        # but a pattern variant shares its number, so the name is part of the key)
        seen, cards = set(), []
        for card_id, e in catalog.items():
            if e.get("sealed") or not english(e) or e.get("setName") not in names:
                continue
            if card_id.startswith(("jp-", "zh", "ko-")):
                continue
            key = (str(e.get("number") or "").lstrip("0"), e.get("name"), e.get("rarity"))
            if key in seen:
                continue
            seen.add(key)
            cards.append(e)
        # Each pick's cards resolved here (rarity, and optional name / number filters), so the page gets only
        # their market prices: it does the averaging, so its "leave out bulk" switch works
        def matches(e, pick):
            want = pick.get("rarity")
            want = want if isinstance(want, list) else [want]
            if e.get("rarity") not in want:
                return False
            name, number = e.get("name") or "", str(e.get("number") or "")
            if pick.get("nameHas") and pick["nameHas"].lower() not in name.lower():
                return False
            if any(x.lower() in name.lower() for x in pick.get("nameNot") or []):
                return False
            if pick.get("numberHas") and pick["numberHas"].lower() not in number.lower():
                return False
            if any(x.lower() in number.lower() for x in pick.get("numberNot") or []):
                return False
            return True

        priced = [e for e in cards if e.get("rawMarket") is not None]
        slots, missing = [], []
        for slot in s["slots"]:
            picks = []
            for pick in slot.get("pick") or []:
                prices = sorted((round(float(e["rawMarket"]), 2) for e in priced if matches(e, pick)), reverse=True)
                if not prices:
                    missing.append(pick.get("rarity"))
                picks.append(dict(pick, prices=prices))
            slots.append(dict(slot, pick=picks))
        # The set's most valuable cards, for the page's "chase cards" row
        top = sorted(priced, key=lambda e: -e["rawMarket"])[:12]
        chase = [{"name": e.get("name"), "number": str(e.get("number") or ""), "rarity": e.get("rarity"),
                  "market": round(float(e["rawMarket"]), 2), "image": e.get("image"), "url": e.get("tcgUrl")}
                 for e in top]
        products = []
        overrides = s.get("products") or {}
        for card_id, e in catalog.items():
            if not e.get("sealed") or not english(e) or e.get("setName") not in names + list(s.get("sealedAlso") or []):
                continue
            packs = product_packs(e.get("name") or "", era, overrides)
            if not packs:
                continue
            products.append({"name": e["name"], "packs": packs, "market": e.get("rawMarket"),
                             "image": e.get("image"), "url": e.get("tcgUrl")})
        products.sort(key=lambda p: (-p["packs"], p["name"]))
        out = {k: s[k] for k in ("name", "code", "era", "released", "packCards", "confidence", "sources", "notes")
               if k in s}
        out.update({"slots": slots, "chase": chase, "products": products, "cardCount": len(cards),
                    "pricedCount": len(priced)})
        if missing:
            out["missing"] = missing
        out_sets.append(out)
    out_sets.sort(key=lambda x: x.get("released") or "", reverse=True)
    return {"updatedAt": datetime.now(timezone.utc).isoformat(), "sets": out_sets}


def write_pack_values(catalog):
    """Writes pack_values.json from the catalog. Never stops a price run: a problem here only prints."""
    try:
        with open(RATES_FILE, encoding="utf-8") as f:
            rates = json.load(f)
        data = build(catalog, rates)
        text = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
        try:
            with open(OUT_FILE, encoding="utf-8") as f:
                old = json.load(f)
            old["updatedAt"] = data["updatedAt"]
            if json.dumps(old, separators=(",", ":"), ensure_ascii=False) == text:
                return  # nothing changed but the time: leave the file as it is
        except (OSError, ValueError):
            pass
        with open(OUT_FILE, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"Pack values: {len(data['sets'])} sets written to {OUT_FILE}.")
    except Exception as e:  # noqa: BLE001 - the price files matter more than this page
        print(f"Pack values not updated: {e}")


if __name__ == "__main__":
    from update_prices import read_catalog
    write_pack_values(read_catalog())
