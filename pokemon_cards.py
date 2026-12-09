"""English Pokémon cards for update_prices.py, in the shape its steps were written for (the Pokémon TCG API's: id, name,
number, rarity, set, tcgplayer.prices, images, supertype / subtypes, regulationMark, artist, legalities, game text).

Sources (owner, Dec 2026: api.carddex.dev is no longer used):
  - TCGplayer's data (tcgcsv.com): the card list, numbers, rarities, prices, links and pictures (TCGplayer's CDN)
  - TCGdex (api.tcgdex.net, MIT-licensed card data): artists, regulation marks, Standard legality, card kinds and
    game text (the Standard reprints check), matched to TCGplayer's cards by set + number

IDs: card_ids.json keeps every card's ID by TCGplayer product, frozen from prices.json on the day carddex was dropped
(so "sv1-19", "sv3pt5-199-reverse", "base2-1-1st-edition-holo" stay exactly as printed on stickers), with each
set's ID, name and printed total. A card it doesn't have yet gets "<set id>-<number>" (the set's ID from card_ids.json,
or TCGdex's in the same style: "me07" -> "me7", "sv10.5w" -> "sv10pt5w") and is saved there, so it never changes.
"""
import json
import re
import time

import requests

TCGCSV_BASE = "https://tcgcsv.com/tcgplayer/3"
TCGCSV_HEADERS = {"User-Agent": "KantoMisplaySociety-PriceSync/1.0"}
TCGDEX_GRAPHQL = "https://api.tcgdex.net/v2/graphql"
IDS_FILE = "card_ids.json"

# TCGplayer's printing names -> the price keys the steps use
PRINTINGS = {"Normal": "normal", "Holofoil": "holofoil", "Reverse Holofoil": "reverseHolofoil",
             "1st Edition": "1stEdition", "1st Edition Holofoil": "1stEditionHolofoil",
             "1st Edition Normal": "1stEditionNormal", "Unlimited": "unlimited",
             "Unlimited Holofoil": "unlimitedHolofoil"}
# Not cards: online game codes, sealed products (no number)
SKIP_RARITIES = {"Code Card"}

# Set codes in front of TCGplayer's set names ("SV07: Stellar Crown", "SM - Team Up", "ME: Ascended Heroes")
GROUP_PREFIX = re.compile(r"^(SWSH\d*|SV\d*|SVE|ME\d*|MEE|SM\d*|XY\d*):\s*|^(XY|SM|BW|DP|HGSS)\s+-\s+")
# TCGplayer set names (after the prefix) that TCGdex names differently -> TCGdex set ID. The EX-era sets
# ("EX Sandstorm") and McDonald's years ("McDonald's Promos 2011") follow a pattern (tcgdex_names).
GROUP_TCGDEX = {
    "scarlet & violet base set": "sv01", "sword & shield base set": "swsh1", "sm base set": "sm1",
    "xy base set": "xy1", "black and white": "bw1", "diamond and pearl": "dp1", "expedition": "ecard1",
    "legendary collection": "lc", "wotc promo": "basep", "nintendo promos": "np", "black and white promos": "bwp",
    "diamond and pearl promos": "dpp", "xy promos": "xyp", "sm promos": "smp", "hgss promos": "hgssp",
    "sword & shield promo cards": "swshp", "sv black star promos": "svp", "scarlet & violet 151": "sv03.5",
    "celebrations: classic collection": "cel25cc", "shining fates: shiny vault": "swsh4.5sv",
    "hidden fates: shiny vault": "sma", "pokemon go": "swsh10.5", "best of promos": "bog",
    "legendary treasures: radiant collection": "rc", "generations: radiant collection": "g1",
    "30th celebration": "30th", "30th celebration classic collection": "30th-c", "ex ruby and sapphire": "ex1",
    "ex team magma vs team aqua": "ex4", "ex firered & leafgreen": "ex6", "base set (shadowless)": "base1",
    "pokemon rumble": "ru1", "southern islands": "si1", "mcdonald's 25th anniversary promos": "2021swsh",
    "crown zenith: galarian gallery": "swsh12.5gg", "mega evolution promo": "mep", "scarlet & violet promo cards": "svp",
    "mega evolution energies": "mee", "scarlet & violet energies": "sve", "rumble": "ru1",
    # Trainer Kits: TCGplayer lists both halves of a kit as one set
    "ex trainer kit 1: latias & latios": ["tk-ex-latia", "tk-ex-latio"], "ex trainer kit 2: plusle & minun": ["tk-ex-p", "tk-ex-m"],
    "dp trainer kit: manaphy & lucario": ["tk-dp-m", "tk-dp-l"], "hgss trainer kit: gyarados & raichu": ["tk-hs-g", "tk-hs-r"],
    "bw trainer kit: excadrill & zoroark": ["tk-bw-e", "tk-bw-z"], "xy trainer kit: sylveon & noivern": ["tk-xy-sy", "tk-xy-n"],
    "xy trainer kit: bisharp & wigglytuff": ["tk-xy-b", "tk-xy-w"], "xy trainer kit: latias & latios": ["tk-xy-latia", "tk-xy-latio"],
    "xy trainer kit: pikachu libre & suicune": ["tk-xy-p", "tk-xy-su"], "sm trainer kit: lycanroc & alolan raichu": ["tk-sm-l", "tk-sm-r"],
}


def norm(text):
    text = str(text or "").lower().replace("é", "e").replace("’", "'").replace("&", " and ")
    return re.sub(r"[^a-z0-9']+", " ", text).strip()


def num_key(number):
    """"019/198" -> "19", "TG01/TG30" -> "TG1", "SV107" -> "SV107", "15A" -> "15A": one form for both sources."""
    n = str(number or "").split("/")[0].strip().upper()
    return re.sub(r"(^|[A-Z])0+(\d)", r"\1\2", n)


def plain_number(number):
    """The number as the card IDs and the Pokémon TCG API wrote it: "019/198" -> "19", "TG01/TG30" -> "TG01"."""
    n = str(number or "").split("/")[0].strip()
    return n.lstrip("0") or "0" if n.isdigit() else n


def id_style(tcgdex_set_id):
    """TCGdex's set ID in the Pokémon TCG API's style: "sv03.5" -> "sv3pt5", "me07" -> "me7"."""
    s = re.sub(r"^([a-z]+)0+(\d)", r"\1\2", tcgdex_set_id.lower())
    return s.replace(".", "pt")


def group_set_name(group_name):
    return GROUP_PREFIX.sub("", group_name).strip()


def get_extended(product, field):
    for item in product.get("extendedData", []):
        if item.get("name") == field:
            return item.get("value")
    return None


def tcgdex_names(set_id, name):
    names = [name]
    if re.match(r"^ex\d+$", set_id):
        names.append("EX " + name)
    m = re.match(r"^(\d{4})\w+$", set_id)
    if m and name.startswith("McDonald's Collection"):
        names.append("McDonald's Promos " + m.group(1))
    return [norm(n) for n in names]


def display_name(product_name):
    """"Spidops ex - 019/198" -> "Spidops ex" """
    return re.sub(r"\s+-\s+[A-Za-z]*\d+[A-Za-z]?(/[A-Za-z]*\d+)?$", "", str(product_name or "")).strip()


def same_card(tcgdex_name, product_name):
    """TCGdex's card and TCGplayer's product are the same card: TCGplayer's name starts with TCGdex's, more or less
    ("Charizard ex - 199/165", "Professor's Research [Professor Sada]", "Pikachu (Poke Ball Pattern)")."""
    a, b = norm(tcgdex_name).replace("'", ""), norm(product_name).replace("'", "")
    a, b = a.replace(" ", ""), b.replace(" ", "")
    return bool(a) and (b.startswith(a) or a.startswith(b[:max(4, len(b) // 2)]) or a in b)


def kind_from_card_type(card_type):
    """supertype / subtypes from TCGplayer's "Card Type", for cards TCGdex doesn't have ("Supporter", "Trainer -
    Item", "Special Energy", "Fire"...)."""
    t = re.sub(r"^trainer\s*-\s*", "", (card_type or "").strip(), flags=re.I).replace("é", "e").lower()
    if not t or t == "none":
        return {}
    if t in ("item", "supporter", "stadium", "tool", "pokemon tool", "technical machine", "trainer"):
        sub = {"tool": "Tool", "pokemon tool": "Tool"}.get(t, t.title())
        return {"supertype": "Trainer", "subtypes": [TRAINER_SUBTYPES.get(sub, sub)] if t != "trainer" else []}
    if "energy" in t:
        return {"supertype": "Energy", "subtypes": ["Basic" if t == "energy" or t.startswith("basic") else "Special"]}
    return {"supertype": "Pokémon", "subtypes": []}


TRAINER_SUBTYPES = {"Item": "Item", "Supporter": "Supporter", "Stadium": "Stadium", "Tool": "Pokémon Tool",
                    "Technical Machine": "Technical Machine", "Rocket's Secret Machine": "Rocket's Secret Machine"}


class PokemonCards:
    """Every English Pokémon card the price steps ask for. TCGplayer sets ("groups") are read when a step first needs
    them and kept for the run; TCGdex is read once (a few seconds: no rate limit to wait out)."""

    def __init__(self, get_json, delay, cache_dir=None):
        self.get_json = get_json
        self.delay = delay
        self.cache_dir = cache_dir  # testing only: read tcgcsv / TCGdex answers saved there instead
        with open(IDS_FILE, encoding="utf-8") as f:
            self.ids = json.load(f)
        self.ids_changed = False
        self.taken = set(self.ids["cards"].values())  # IDs of a TCGplayer product: never given to another
        self.existing = {}  # reserve()
        self._groups = None
        self._group_cards = {}
        self._tcgdex = None
        self._tcgdex_text = None

    # ---------- sources ----------

    def _tcgcsv(self, path):
        if self.cache_dir:
            name = "groups3.json" if path == "groups" else "tcgcsv/" + path.replace("/", "_") + ".json"
            with open(f"{self.cache_dir}/{name}", encoding="utf-8") as f:
                return json.load(f)
        return self.get_json(f"{TCGCSV_BASE}/{path}", headers=TCGCSV_HEADERS)

    def _graphql(self, query):
        if self.cache_dir:
            raise RuntimeError("no TCGdex in test mode")
        error = None
        for attempt in range(5):
            try:
                resp = requests.post(TCGDEX_GRAPHQL, json={"query": query}, timeout=180)
                if resp.status_code == 200:
                    body = resp.json()
                    # A card TCGdex can't fully answer for (an attack with no name...) comes back with an error and
                    # the rest of the page intact: the page is used
                    if body.get("data"):
                        return body["data"]
                    error = str(body.get("errors"))[:200]
                else:
                    error = f"HTTP {resp.status_code}"
            except (requests.RequestException, ValueError) as e:
                error = str(e)
            time.sleep(10 * (attempt + 1))
        raise RuntimeError(f"Could not read TCGdex: {error}")

    def _tcgdex_cards(self, fields):
        cards = []
        for category in ("Pokemon", "Trainer", "Energy"):
            for page in range(1, 100):
                q = ('{ cards(filters: { category: "%s" }, pagination: { page: %d, itemsPerPage: 1000 }) { %s } }'
                     % (category, page, fields))
                batch = self._graphql(q).get("cards") or []
                cards.extend(c for c in batch if c)
                if len(batch) < 1000:
                    break
        return cards

    def tcgdex(self):
        """TCGdex's sets and cards: {"sets": {set id: set}, "cards": {(set key, number key): card}}"""
        if self._tcgdex is None:
            if self.cache_dir:
                with open(f"{self.cache_dir}/tcgdex_sets.json", encoding="utf-8") as f:
                    sets = json.load(f)["data"]["sets"]
                with open(f"{self.cache_dir}/tcgdex_cards.json", encoding="utf-8") as f:
                    cards = json.load(f)
            else:
                sets = self._graphql("{ sets { id name releaseDate serie { name } cardCount { official } } }")["sets"]
                cards = self._tcgdex_cards("id localId name category illustrator regulationMark legal { standard } "
                                           "trainerType energyType stage suffix hp types set { id } variants { "
                                           "firstEdition holo normal reverse }")
            sets = {s["id"]: s for s in sets if (s.get("serie") or {}).get("name") != "Pokémon TCG Pocket"}
            by_name = {}
            for s in sets.values():
                for n in tcgdex_names(s["id"], s["name"]):
                    by_name.setdefault(n, s["id"])
            by_number, by_set = {}, {}
            for c in cards:
                set_id = (c.get("set") or {}).get("id")
                if set_id in sets:
                    by_number[(set_id, num_key(c.get("localId")))] = c
                    by_set.setdefault(set_id, []).append(c)
            # A broken answer is not trusted: the run stops and last night's prices.json stays
            if len(by_number) < 15000:
                raise RuntimeError(f"TCGdex sent only {len(by_number)} cards")
            self._tcgdex = {"sets": sets, "by_name": by_name, "cards": by_number, "by_set": by_set}
        return self._tcgdex

    def tcgdex_text(self):
        """Every TCGdex card's game text (the Standard reprints check), by TCGdex card ID."""
        if self._tcgdex_text is None:
            cards = self._tcgdex_cards("id name category hp types stage suffix trainerType energyType effect retreat "
                                       "abilities { type name effect } attacks { cost name damage effect } "
                                       "weaknesses { type value } resistances { type value } legal { standard } "
                                       "set { id } localId")
            self._tcgdex_text = {c["id"]: c for c in cards}
        return self._tcgdex_text

    def groups(self):
        """TCGplayer's English Pokémon sets, each with "setId" (ours), "tcgdexIds" (TCGdex's sets for it, often
        none: Battle Academy, Prize Packs...) and "tcgdexId" (the first)."""
        if self._groups is None:
            groups = self._tcgcsv("groups").get("results", [])
            if not self.cache_dir:
                time.sleep(self.delay)
            dex = self.tcgdex()
            aliases = {norm(k): v for k, v in GROUP_TCGDEX.items()}
            for g in groups:
                name = norm(group_set_name(g["name"]))
                gid = str(g["groupId"])
                found = aliases[name] if name in aliases else dex["by_name"].get(name)
                g["tcgdexIds"] = [i for i in (found if isinstance(found, list) else [found]) if i in dex["sets"]]
                tcgdex_id = g["tcgdexIds"][0] if g["tcgdexIds"] else None
                g["tcgdexId"] = tcgdex_id
                known = self.ids["groups"].get(gid)
                g["setId"] = known or (id_style(tcgdex_id) if tcgdex_id else None)
            self._groups = {str(g["groupId"]): g for g in groups}
        return self._groups

    # ---------- cards ----------

    def _set_info(self, group):
        """The set as the steps see it: our ID, name and printed total, TCGdex's series and date."""
        dex = self.tcgdex()
        tset = dex["sets"].get(group["tcgdexId"]) or {}
        saved = self.ids["sets"].get(group["setId"] or "", {})
        return {
            "id": group["setId"] or "",
            "name": saved.get("name") or tset.get("name") or group_set_name(group["name"]),
            "printedTotal": saved.get("printedTotal") or (tset.get("cardCount") or {}).get("official") or 0,
            "series": (tset.get("serie") or {}).get("name", ""),
            "releaseDate": (tset.get("releaseDate") or (group.get("publishedOn") or "")[:10]).replace("-", "/"),
        }

    def reserve(self, catalog):
        """prices.json as it is: a new card never takes an ID that's already there for another card. It keeps one
        that's there for its own TCGplayer product, and fills in an entry with no product of the same name (a few
        old ones)."""
        for card_id, entry in catalog.items():
            match = re.search(r"/product/(\d+)", entry.get("tcgUrl") or "")
            self.existing[card_id] = ("product", match.group(1)) if match else ("name", norm(entry.get("name")))

    def _new_id(self, set_id, number, pid, name):
        card_id = f"{set_id}-{plain_number(number)}" if set_id else f"tcgp-{pid}"
        there = self.existing.get(card_id)
        if card_id in self.taken or (there and there not in (("product", pid), ("name", norm(name)))):
            card_id = f"{card_id}-{pid}"
        self.taken.add(card_id)
        return card_id

    def _deck(self, group, product):
        """A trainer-kit group's deck for a product ("Hau (#19) (Alolan Raichu Half-Deck)" -> tk-sm-r): the TCGdex
        set whose name's "(...)" is in the product's name."""
        dex = self.tcgdex()
        name = norm(product.get("name"))
        for set_id in group["tcgdexIds"]:
            m = re.search(r"\(([^)]+)\)", dex["sets"][set_id].get("name") or "")
            if m and norm(m.group(1)) in name:
                return set_id
        return None

    def group_cards(self, group_id):
        """Every single card TCGplayer lists in a set: one per card number (its plain printing; stamped and
        pattern variants are the variants step's), plus any product that already has an ID."""
        group_id = str(group_id)
        if group_id in self._group_cards:
            return self._group_cards[group_id]
        group = self.groups()[group_id]
        products = self._tcgcsv(f"{group_id}/products").get("results", [])
        price_rows = self._tcgcsv(f"{group_id}/prices").get("results", [])
        if not self.cache_dir:
            time.sleep(self.delay)
        prices = {}
        for row in price_rows:
            key = PRINTINGS.get(row.get("subTypeName"))
            if key:
                prices.setdefault(row["productId"], {})[key] = {"market": row.get("marketPrice")}

        # A trainer-kit group holds several decks, numbered from 1 each: there a card is its number and name
        mixed = len(group["tcgdexIds"]) > 1
        by_number = {}
        for p in products:
            number = get_extended(p, "Number")
            rarity = (get_extended(p, "Rarity") or "").strip()
            if not number or rarity in SKIP_RARITIES:
                continue
            slot = (num_key(number), norm(display_name(p["name"])) if mixed else "")
            by_number.setdefault(slot, []).append(p)

        set_info = self._set_info(group)
        dex = self.tcgdex()
        cards = []
        for (key, _), group_products in by_number.items():
            known = [p for p in group_products if str(p["productId"]) in self.ids["cards"]]
            if not known:
                # The plain printing: the fewest "(...)" / "[...]" labels ("(Poke Ball Pattern)", "(Stamped)"...),
                # the first one TCGplayer listed
                group_products.sort(key=lambda p: (p["name"].count("(") + p["name"].count("["), p["productId"]))
                known = group_products[:1]
            for p in known:
                own_group, own_info = group, set_info
                deck = self._deck(group, p) if mixed else None
                if deck:
                    own_group = dict(group, tcgdexIds=[deck], tcgdexId=deck, setId=id_style(deck))
                    own_info = self._set_info(own_group)
                tcard = self._tcgdex_card(own_group, key, p)
                pid = str(p["productId"])
                card_id = self.ids["cards"].get(pid) or self._new_id(
                    own_group["setId"], get_extended(p, "Number"), pid,
                    (tcard or {}).get("name") or display_name(p.get("name")))
                cards.append(self._card(p, card_id, own_info, prices.get(p["productId"], {}), tcard))
        self._group_cards[group_id] = cards
        return cards

    def _tcgdex_card(self, group, key, product):
        """TCGdex's card for a TCGplayer product: same set and number, and the same name. Failing that, the only
        card of that name in the set (the 30th Classic Collection keeps each reprint's old number on TCGplayer)."""
        dex = self.tcgdex()
        for set_id in group["tcgdexIds"]:
            c = dex["cards"].get((set_id, key))
            if c and same_card(c.get("name"), product.get("name")):
                return c
        named = [c for set_id in group["tcgdexIds"] for c in dex["by_set"].get(set_id, [])
                 if same_card(c.get("name"), product.get("name"))]
        exact = [c for c in named if norm(c.get("name")) == norm(display_name(product.get("name")))]
        named = exact or named
        return named[0] if len(named) == 1 else None

    def _card(self, product, card_id, set_info, prices, tcard):
        number = get_extended(product, "Number")
        own_set = self.ids["setInfo"].get(str(product["productId"]))
        if own_set:  # a card whose set isn't its TCGplayer set's ("EX trainer Kit (Latias)")
            set_info = dict(set_info, name=own_set[0], printedTotal=own_set[1])
        card = {
            "id": card_id,
            "name": (tcard or {}).get("name") or display_name(product.get("name")),
            "number": plain_number(number),
            "rarity": (get_extended(product, "Rarity") or "").strip() or None,
            "set": set_info,
            "tcgplayer": {"url": f"https://www.tcgplayer.com/product/{product['productId']}", "prices": prices},
            "images": {"small": product.get("imageUrl", "")},
            "productId": str(product["productId"]),
            "tcgdexId": (tcard or {}).get("id"),
            "cardType": get_extended(product, "Card Type"),
        }
        if tcard:
            category = tcard.get("category")
            if category == "Pokemon":
                card["supertype"] = "Pokémon"
                card["subtypes"] = [s for s in (tcard.get("stage"), tcard.get("suffix")) if s]
            elif category == "Trainer":
                card["supertype"] = "Trainer"
                card["subtypes"] = [TRAINER_SUBTYPES.get(tcard.get("trainerType"), tcard.get("trainerType") or "")]
            elif category == "Energy":
                card["supertype"] = "Energy"
                card["subtypes"] = ["Special" if tcard.get("energyType") == "Special" else "Basic"]
            if tcard.get("regulationMark"):
                card["regulationMark"] = tcard["regulationMark"]
            if tcard.get("illustrator"):
                card["artist"] = tcard["illustrator"]
            legal = (tcard.get("legal") or {}).get("standard")
            card["legalities"] = {"standard": "Legal"} if legal else {}
        else:
            card.update(kind_from_card_type(card["cardType"]))
        return card

    # ---------- what the steps ask for ----------

    def sets(self):
        """Our sets (one per TCGplayer set that has an ID), as the Pokémon TCG API's /sets listed them."""
        out = {}
        for g in self.groups().values():
            if g["setId"] and g["setId"] not in out:
                out[g["setId"]] = self._set_info(g)
        return list(out.values())

    def set_groups(self, set_id):
        return [gid for gid, g in self.groups().items() if g["setId"] == set_id]

    def cards_in_set(self, set_id):
        return [c for gid in self.set_groups(set_id) for c in self.group_cards(gid) if c["set"]["id"] == set_id]

    def cards_by_id(self, card_ids):
        wanted = {i.lower() for i in card_ids}
        set_ids = {i.rsplit("-", 1)[0] for i in wanted}
        return [c for s in set_ids for c in self.cards_in_set(s) if c["id"].lower() in wanted]

    def cards_in_series(self, series_names):
        out = []
        for gid, g in self.groups().items():
            tset = self.tcgdex()["sets"].get(g["tcgdexId"]) or {}
            if (tset.get("serie") or {}).get("name") in series_names:
                out.extend(self.group_cards(gid))
        return out

    def _groups_with(self, tcgdex_test):
        """TCGplayer sets holding a TCGdex card that passes tcgdex_test."""
        dex = self.tcgdex()
        sets = {set_id for (set_id, _), c in dex["cards"].items() if tcgdex_test(c)}
        return [gid for gid, g in self.groups().items() if sets.intersection(g["tcgdexIds"])]

    def cards_by_artist(self, artist):
        want = artist.lower()
        return [c for gid in self._groups_with(lambda c: (c.get("illustrator") or "").lower() == want)
                for c in self.group_cards(gid) if (c.get("artist") or "").lower() == want]

    def standard_legal(self):
        return [c for gid in self._groups_with(lambda c: (c.get("legal") or {}).get("standard"))
                for c in self.group_cards(gid) if c.get("legalities", {}).get("standard") == "Legal"]

    def cards_named(self, names, legal=None):
        """The cards with one of these names (exact), in every set TCGdex lists one in."""
        wanted = set(names)
        cards = [c for gid in self._groups_with(lambda c: c.get("name") in wanted)
                 for c in self.group_cards(gid) if c.get("name") in wanted]
        if legal is not None:
            cards = [c for c in cards if (c.get("legalities", {}).get("standard") == "Legal") == legal]
        return cards

    def with_text(self, card):
        """The card with its game text from TCGdex (in the Pokémon TCG API's field names), or None if TCGdex has none."""
        t = self.tcgdex_text().get(card.get("tcgdexId") or "")
        if not t:
            return None
        out = dict(card)
        out["hp"] = t.get("hp")
        out["types"] = t.get("types") or []
        effect = t.get("effect")
        out["rules"] = [effect] if effect else []
        out["abilities"] = [{"type": a.get("type"), "name": a.get("name"), "text": a.get("effect")}
                            for a in t.get("abilities") or [] if a]
        out["attacks"] = [{"cost": a.get("cost") or [], "name": a.get("name"), "damage": a.get("damage"),
                           "text": a.get("effect")} for a in t.get("attacks") or [] if a]
        out["weaknesses"] = [w for w in t.get("weaknesses") or [] if w]
        out["resistances"] = [w for w in t.get("resistances") or [] if w]
        out["retreatCost"] = [None] * (t.get("retreat") or 0)
        return out

    def remember(self, card):
        """A card going into prices.json keeps its ID from now on (card_ids.json)."""
        pid = card.get("productId")
        if pid and pid not in self.ids["cards"]:
            self.ids["cards"][pid] = card["id"]
            self.ids_changed = True

    def save_ids(self):
        if self.ids_changed:
            with open(IDS_FILE, "w", encoding="utf-8") as f:
                json.dump(self.ids, f, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
            self.ids_changed = False
