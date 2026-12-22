"""Pack values: what opening a sealed Pokémon or Magic product is expected to return (owner's request, Dec 2026).

Reads pull_rates.json (kept by hand: each set's pack layout and published pull rates, with their sources) and the
price catalog, and writes pack_values.json for the website's /pack-value page (home.html). Run at the end of every
update_prices.py part (it only reads the catalog), or by hand: python pack_values.py

For each set in pull_rates.json it writes:
- the pull-rate slots as they are in pull_rates.json (the page does the maths, so its "leave out bulk" switch works),
- for each pick, the market prices of the set's English cards it can be (the page averages them),
- the set's 12 most valuable cards (the "chase cards"),
- the set's sealed products with their market price and how many booster packs are in them (PRODUCT_PACKS below,
  or a set's own "products" in pull_rates.json); products that aren't packs (decks, cases, displays) are left out,
- the promo cards a product is sold with (a set's "promos" in pull_rates.json: product name -> card ids, "all" of
  them or one at "random"); English booster boxes have no guaranteed hits, only these listed promos.
Magic sets ("game": "magic") have several booster kinds ("boosters": play, collector...) and their products say how
many of each they hold. Every Magic single is only in part 12 (R2, see update_prices.py's R2_FILES), so Magic sets
are worked out in part 12 and carried over as they were by the other parts.
Only market prices (rawMarket) are used, never the shop's own prices: this is a guide to the market, not our prices.
"""
import json
import re
from datetime import datetime, timezone

RATES_FILE = "pull_rates.json"
OUT_FILE = "pack_values.json"

ENGLISH_GAMES = (None, "Pokémon", "Pokemon")
MAGIC = "Magic: The Gathering"

# Booster packs in a sealed product, from its name (first match wins). A set's "products" in pull_rates.json
# (exact names, or patterns) go first; an era's ETB count differs, so it comes from the era ("etbPacks").
# Cases and displays are left out on purpose: their prices are thin and the per-box number already says it.
PRODUCT_PACKS = [
    (r"\b(case|display)\b", None),
    (r"\band booster bundle\b", None),  # two products in one (a store bundle): its own "products" line if wanted
    (r"\bhalf booster box\b", 18),
    (r"\bbooster box\b", 36),
    (r"\bpokemon center elite trainer box\b.*\[set of 2\]", "pcEtb*2"),
    (r"\belite trainer box(es)? \[set of 2\]", "etb*2"),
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


def card_number(e):
    digits = re.sub(r"\D", "", str(e.get("number") or ""))
    return int(digits) if digits else None


def as_list(value):
    return [] if value is None else value if isinstance(value, list) else [value]


def matches(e, pick):
    """Whether a card can be this pick: rarity, and optional name / number / foil filters (pull_rates.json)."""
    want = pick.get("rarity")
    want = want if isinstance(want, list) else [want]
    if want != [None] and e.get("rarity") not in want:
        return False
    name, number = (e.get("name") or "").lower(), str(e.get("number") or "").lower()
    if pick.get("nameHas") and pick["nameHas"].lower() not in name:
        return False
    if any(x.lower() in name for x in as_list(pick.get("nameNot"))):
        return False
    if pick.get("numberHas") and pick["numberHas"].lower() not in number:
        return False
    if any(x.lower() in number for x in as_list(pick.get("numberNot"))):
        return False
    if "foil" in pick and pick["foil"] != str(e.get("id") or "").endswith("-foil"):
        return False
    if pick.get("numbers"):
        n = card_number(e)
        if n is None or not any(lo <= n <= hi for lo, hi in pick["numbers"]):
            return False
    return True


def set_cards(source, names, magic):
    """A set's singles, once each. Pokémon: English only, and an old-style and a TCGplayer entry of the same
    printing count once (a pattern variant shares its number, so the name is part of the key)."""
    seen, cards = set(), []
    for card_id, e in source.items():
        if e.get("sealed") or e.get("setName") not in names:
            continue
        if magic:
            key = card_id
        else:
            if not english(e) or card_id.startswith(("jp-", "zh", "ko-")):
                continue
            key = (str(e.get("number") or "").lstrip("0"), e.get("name"), e.get("rarity"))
        if key in seen:
            continue
        seen.add(key)
        e = dict(e, id=card_id)
        cards.append(e)
    return cards


def build_set(s, catalog, magic_cards, eras):
    """One set's entry of pack_values.json, or None when its cards aren't here (Magic outside part 12)."""
    magic = s.get("game") == "magic"
    source = catalog
    if magic:
        if magic_cards is None:
            return None
        source = dict(magic_cards)
        source.update({k: v for k, v in catalog.items() if v.get("game") == MAGIC})
    # Magic bonus sheets (Stellar Sights, source material...) reuse the main set's collector numbers, so a Magic pick
    # reads only the main set unless it names its own ("set"); Pokémon sets filed under several names read them all
    names = [s["name"]] + ([] if magic else list(s.get("alsoNamed") or []))
    cards = set_cards(source, names, magic)
    priced = [e for e in cards if e.get("rawMarket") is not None]
    extra_sets = {}  # a pick's own set (Special Guests, a bonus sheet), read once
    # Pokémon sets have one kind of pack ("slots"); Magic ones several ("boosters": play, collector...)
    boosters = s.get("boosters") or [{"id": "pack", "name": "Booster pack", "cards": s.get("packCards"),
                                      "slots": s.get("slots") or []}]
    out_boosters, missing = [], []
    for b in boosters:
        slots = []
        for slot in b.get("slots") or []:
            picks = []
            for pick in slot.get("pick") or []:
                pool = priced
                if pick.get("set"):
                    want = pick["set"] if isinstance(pick["set"], list) else [pick["set"]]
                    key = tuple(want)
                    if key not in extra_sets:
                        extra_sets[key] = [e for e in set_cards(source, want, magic) if e.get("rawMarket") is not None]
                    pool = extra_sets[key]
                prices = sorted((round(float(e["rawMarket"]), 2) for e in pool if matches(e, pick)), reverse=True)
                if not prices:
                    missing.append(pick.get("label") or pick.get("rarity"))
                picks.append(dict(pick, prices=prices))
            slots.append(dict(slot, pick=picks))
        out_boosters.append({"id": b["id"], "name": b.get("name"), "cards": b.get("cards"), "slots": slots})
    # The set's most valuable cards, for the page's "top cards" row
    top = sorted(priced, key=lambda e: -e["rawMarket"])[:12]
    chase = [{"name": e.get("name"), "number": str(e.get("number") or ""), "rarity": e.get("rarity"),
              "market": round(float(e["rawMarket"]), 2), "image": e.get("image"), "url": e.get("tcgUrl")}
             for e in top]
    products = set_products(s, catalog, eras.get(s.get("era")) or {}, magic, {b["id"] for b in boosters})
    out = {k: s[k] for k in ("name", "code", "era", "released", "confidence", "sources", "notes") if k in s}
    out.update({"game": "magic" if magic else "pokemon", "boosters": out_boosters, "chase": chase,
                "products": products, "cardCount": len(cards), "pricedCount": len(priced)})
    if missing:
        out["missing"] = missing
    return out


def set_products(s, catalog, era, magic, booster_ids):
    """The set's sealed products with the boosters in them and the promo cards they're sold with."""
    names = [s["name"]] + list(s.get("alsoNamed") or []) + list(s.get("sealedAlso") or [])
    overrides = s.get("products") or {}
    promos = s.get("promos") or {}
    products = []
    for card_id, e in catalog.items():
        if not e.get("sealed") or e.get("setName") not in names:
            continue
        name = e.get("name") or ""
        if magic:
            if e.get("game") != MAGIC or re.search(r"\((japanese|[a-z]+ language)\)", name, re.I):
                continue
            inside = next((v for p, v in overrides.items() if re.search(p, name, re.I)), None)
        else:
            if not english(e):
                continue
            packs = product_packs(name, era, overrides)
            inside = {"pack": packs} if packs else None
        if not inside or not all(b in booster_ids for b in inside):
            continue  # nothing countable, or a booster kind this set's data leaves out
        product = {"name": name, "boosters": inside, "packs": sum(inside.values()), "market": e.get("rawMarket"),
                   "image": e.get("image"), "url": e.get("tcgUrl")}
        promo = promos.get(name)
        if promo:
            found = [catalog[i] for i in promo.get("cards") or [] if i in catalog]
            if found:
                product["promos"] = [{"name": c.get("name"), "number": str(c.get("number") or ""),
                                      "market": c.get("rawMarket"), "url": c.get("tcgUrl")} for c in found]
                product["promoHow"] = promo.get("how") or "all"
        products.append(product)
    products.sort(key=lambda p: (-p["packs"], p["name"]))
    return products


def build(catalog, rates, magic_cards=None, old_sets=None):
    """pack_values.json's data. Magic sets need every Magic single (part 12's R2 cards): without them, their
    entries from the last file (old_sets) are kept as they were."""
    eras = rates.get("eras") or {}
    old = {x.get("code"): x for x in old_sets or []}
    out_sets = []
    for s in rates.get("sets") or []:
        if not (s.get("slots") or s.get("boosters")):
            continue
        entry = build_set(s, catalog, magic_cards, eras)
        if entry is None:
            entry = old.get(s.get("code"))
        if entry:
            out_sets.append(entry)
    out_sets.sort(key=lambda x: x.get("released") or "", reverse=True)
    return {"updatedAt": datetime.now(timezone.utc).isoformat(), "sets": out_sets}


def write_pack_values(catalog, magic_cards=None):
    """Writes pack_values.json from the catalog (and, in part 12, every Magic single). Never stops a price run:
    a problem here only prints."""
    try:
        with open(RATES_FILE, encoding="utf-8") as f:
            rates = json.load(f)
        try:
            with open(OUT_FILE, encoding="utf-8") as f:
                old = json.load(f)
        except (OSError, ValueError):
            old = None
        data = build(catalog, rates, magic_cards, (old or {}).get("sets"))
        text = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
        if old:
            old["updatedAt"] = data["updatedAt"]
            if json.dumps(old, separators=(",", ":"), ensure_ascii=False) == text:
                return  # nothing changed but the time: leave the file as it is
        with open(OUT_FILE, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"Pack values: {len(data['sets'])} sets written to {OUT_FILE}.")
    except Exception as e:  # noqa: BLE001 - the price files matter more than this page
        print(f"Pack values not updated: {e}")


if __name__ == "__main__":
    # python pack_values.py [--magic]: --magic downloads every Magic single from R2 (as part 12 has them)
    import sys
    from update_prices import read_catalog, R2_FILES, R2_PUBLIC
    magic_cards = None
    if "--magic" in sys.argv:
        import urllib.request
        magic_cards = {}
        for name in R2_FILES[MAGIC]:
            with urllib.request.urlopen(urllib.request.Request(R2_PUBLIC + name, headers={"User-Agent": "curl/8"})) as r:
                magic_cards.update(json.load(r))
    write_pack_values(read_catalog(), magic_cards)
