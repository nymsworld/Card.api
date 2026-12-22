import os
import re
import sys
import csv
import glob
import hashlib
from datetime import datetime, timezone
import time
import json
import math
import statistics
import zlib
import requests

from pokemon_cards import PokemonCards

PAGE_SIZE = 250
REQUEST_DELAY = 1.5  # seconds between requests, to stay under the API's rate limit
MAX_RETRIES = 6
RETRY_STATUSES = (429, 500, 502, 503, 504)

# English Pokémon cards (the rarity, single, whole-set, holo, overnumbered and artist steps, and Standard legality)
# come from pokemon_cards.py: TCGplayer's data (tcgcsv.com) for the cards, prices and pictures, TCGdex for artists,
# regulation marks, legality and kinds. Their IDs are kept in card_ids.json, so they never change (owner, Dec 2026:
# api.carddex.dev is no longer used).

# Rarities stocked in full (Scarlet & Violet + Mega Evolution only)
RARITY_QUERIES = ["Double Rare", "ACE SPEC Rare"]

# Individual cards stocked by request (a reverse holo entry is added when one exists)
SINGLE_CARD_IDS = [
    "sv7-57",       # Slowpoke 057/142 (Stellar Crown)
    "sv5-114",      # Metang 114/162 (Temporal Forces)
    "sv9-120",      # Dunsparce 120/159 (Journey Together)
    "sv5-161",      # Mist Energy 161/162 (Temporal Forces)
    "rsv10pt5-84",  # Hilda 084/086 (White Flare)
    "sv5-129",      # Dudunsparce 129/162 (Temporal Forces)
]

# Sets where every holofoil and reverse holo card is stocked
ALL_HOLO_SETS = ["sv3pt5"]  # Scarlet & Violet 151

# Sets where every card is stocked
ALL_CARD_SETS = ["me55c"]  # 30th Classic Collection

# Sets that get the condition picker on the price page (overnumbered cards always do)
CONDITION_PRICING_SETS = ["me55c"]  # 30th Classic Collection

# Every set in these eras is scanned for overnumbered (secret) cards
OVERNUMBERED_SERIES = ["Scarlet & Violet", "Mega Evolution"]
# Promos are numbered past their printed total by design, and Classic Collection
# reprints keep their original numbers (e.g. Magikarp 203 in a 30-card set)
OVERNUMBERED_SKIP_SETS = ["svp", "me55c"]

# Black Star Promo sets pulled straight from TCGplayer's data via tcgcsv.com (their own svp- / mep- IDs)
TCGCSV_BASE = "https://tcgcsv.com/tcgplayer/3"
# tcgcsv.com blocks requests that don't name the app sending them
TCGCSV_HEADERS = {"User-Agent": "KantoMisplaySociety-PriceSync/1.0"}
PROMO_GROUPS = [
    {"groupId": 22872, "prefix": "svp", "setName": "SV Black Star Promos"},
    {"groupId": 24451, "prefix": "mep", "setName": "ME Black Star Promos"},
]
PRICE_VARIANT_ORDER = ["Holofoil", "Normal", "Reverse Holofoil"]

# Sword & Shield era, straight from TCGplayer's data (tcgcsv.com): every Pokémon V / VMAX / VSTAR /
# V-UNION card and every overnumbered (secret) card in the era's sets, every card in the gallery
# subsets (Trainer Gallery, Galarian Gallery, Shiny Vault), and every card in the Sword & Shield
# Black Star Promos and Prize Pack Series. IDs are tcg-<TCGplayer product ID>, the same as stocked
# cards, so stickers already printed for stocked cards keep working. Entries carry "group", so
# part 5's rebuild of stocked cards leaves them alone (and doesn't list them twice).
SWSH_ERA_GROUP = re.compile(r"^(SWSH\d+:|SWSH: Crown Zenith|Pokemon GO$|Champion's Path$|Shining Fates|Celebrations$)")
SWSH_EXTRA_GROUPS = re.compile(r"^(SWSH: Sword & Shield Promo Cards|Prize Pack Series Cards)$")
SWSH_GALLERY = re.compile(r"(Trainer Gallery|Galarian Gallery|Shiny Vault)$")
V_FAMILY = re.compile(r"\b(V|VMAX|VSTAR|V-UNION)\b")

# Every Pokémon jumbo (oversized) card, from TCGplayer's "Jumbo Cards" group
JUMBO_GROUP = "Jumbo Cards"
# Scarlet & Violet / Mega Evolution commons, uncommons and rares worth more than CHEAP_MIN_PRICE,
# each printing on its own (a $2 reverse holo of a 20¢ common is added, its regular printing isn't).
# Once added a card stays and keeps its price updated, even if it dips below, so stickers printed
# for it keep working. Promo sets are covered above; Classic Collection reprints by ALL_CARD_SETS.
SV_ME_GROUP = re.compile(r"^(SV\d+|SV|ME\d+|ME):\s")
SV_ME_SKIP_GROUPS = re.compile(r"Promo|Classic Collection")
CHEAP_RARITIES = {"Common", "Uncommon", "Rare"}
CHEAP_MIN_PRICE = 0.50

# Variants that TCGplayer lists as their own products, from every English Pokémon group (part 6):
#   - stamped cards ("Reshiram ex (White Flare Stamped)", "[W Stamped]"...): all of them, any price.
#     Box and collection stamps are in TCGplayer's "Miscellaneous Cards & Products", not their set
#   - Battle Academy cards (deck-stamped) and ball / Energy Symbol pattern variants ("(Poke Ball
#     Pattern)", "(Dusk Ball)"...): those over CHEAP_MIN_PRICE, kept once added like the commons
# Printings already listed another way (e.g. the SV / ME commons step) are skipped.
STAMPED = re.compile(r"Stamp", re.IGNORECASE)
BALL_PATTERN = re.compile(r"\((Poke Ball|Poké Ball|Master Ball|Dusk Ball|Love Ball|Friend Ball|Quick Ball|Great Ball|Ultra Ball|Energy Symbol)( Pattern)?\)", re.IGNORECASE)
BATTLE_ACADEMY = re.compile(r"^Battle Academy")

# Sealed products (part 7): every booster box, ETB, blister, tin, collection, case... that TCGplayer lists for
# Pokémon, any era, English and Japanese (sealed = a product with no card number and no rarity), except in the
# WHOLE_GROUPS sets (part 8 adds those with their cards). Magic's are part 9 (SEALED_GAMES). IDs are
# tcg-<product ID>, like stocked cards (Japanese ones too: part 5 rebuilds every jp- entry). No condition
# picker; with no TCGplayer market price the price is null, so the page shows "Ask staff" (a staff price from
# the app is used then, see "marketAt").
SEALED_MISC_GROUP = "Miscellaneous Cards & Products"
SEALED_RARITY = "Sealed Product"
# part -> [(TCGCSV category, game)] whose sealed products that part adds
SEALED_GAMES = {"7": [(3, "Pokemon"), (85, "Pokemon Japan")], "9": [(1, "Magic")],
                "11": [(68, "One Piece Card Game"), (71, "Lorcana TCG")]}
# Groups whose "sealed" products aren't: the Japanese Quick Starter Gift Sets list their single cards without
# numbers, and Magic's apparel is clothing
SEALED_SKIP_GROUPS = re.compile(r"^(Quick Starter Gift Set|Magic: The Gathering Apparel)")
# Set codes in front of TCGplayer's English Pokémon set names, left off: "SV07: Stellar Crown", "SM - Team Up"
SEALED_SET_PREFIX = re.compile(r"^(SWSH\d*|SV\d*|SVE|ME\d*|MEE|SM\d*|XY\d*):\s*|^(XY|SM|BW|DP|HGSS)\s+-\s+")

# Every card in TCGplayer's "Miscellaneous Cards & Products" group (part 8), any era: box and event promos,
# exclusives, metal cards... except Code Cards (codes for the online game). Each printing TCGplayer prices gets
# an entry (reverse holos -reverse, like everywhere else). Without a market price the price is null, so the
# page shows "Ask staff", like sealed products. Cards already listed another way (stamped cards, stock) are left
# to it.
MISC_SKIP_RARITIES = {"Code Card"}
# Whole sets added the same way in part 8, cards and sealed products alike (owner's request): every McDonald's
# promo set, the Burger King promos, the Trick or Trade BOOster Bundles, POP Series 1-9, Rumble and the WoTC
# promos. A card TCGplayer prices both holo and non-holo (McDonald's 25th Anniversary, POP) gets two entries:
# holo on the plain ID, non-holo -non-holo.
WHOLE_GROUPS = re.compile(r"^(McDonald's (Promos \d{4}|25th Anniversary Promos)|Burger King Promos|Trick or Trade BOOster Bundle( \d{4})?"
                          r"|POP Series \d+|Rumble|WoTC Promo)$")

# Every card in every Pokémon set TCGplayer lists (part 10, owner's request), English and Japanese, main sets,
# decks, starter sets and event promos alike (a new set joins the night TCGplayer lists it): each printing TCGplayer
# prices (regular / holo, reverse holo, 1st Edition) as tcg-<product ID> entries, group "set-all". Printings listed
# another way (stocked, Double Rares, artists' cards...) are left to that step; a set-all entry that another step
# has since listed is dropped. Every entry has a price and the card's details; pictures stay links (saving them on a
# phone is Settings → Offline data → "Save card pictures", optional). The sets part 3 (Jumbo) and part 8
# (Miscellaneous, WHOLE_GROUPS) already list whole are skipped. A product TCGplayer has no market price for at all
# is "Ask staff". (Until Nov 2026 only sets with a card already in the database were added, plus a list of others;
# that left ~320 Japanese sets out, Advent of Arceus among them.)
WHOLE_SET_CATEGORIES = [(3, "Pokemon"), (85, "Pokemon Japan")]
WHOLE_SET_GROUP = "set-all"
# Every card and sealed product of the One Piece Card Game and Disney Lorcana (part 11, owner's request, Nov 2026),
# the same way (fetch_whole_sets), in their own files (GAME_FILES), group "game-all". Their foils are separate
# entries: One Piece's "Foil" tcg-<id>-foil, Lorcana's "Cold Foil" tcg-<id>-cold-foil (printing_kind "foil", like
# Magic's); Lorcana's "Holofoil" (Enchanted cards, only made that way) is the plain card.
OTHER_GAME_CATEGORIES = [(68, "One Piece Card Game"), (71, "Lorcana TCG")]
OTHER_GAME_GROUP = "game-all"
# Every Magic: The Gathering and Yu-Gi-Oh! single (part 12, owner's request, Nov 2026), the same way
# (fetch_whole_sets), group "r2-all": Magic's Foil is tcg-<id>-foil, Yu-Gi-Oh!'s 1st Edition tcg-<id>-1st-edition.
# Too big for git (measured Nov 26, 2026: Magic 170,956 entries, 68 MB; Yu-Gi-Oh! 59,682, 25 MB; rewritten every
# night), so they're NOT in prices_magic.json / prices_yugioh.json: part 12 writes them to R2_DIR (not committed)
# and publish_r2.py uploads them to Cloudflare R2 (the public kms-card-data bucket, R2_PUBLIC): R2_FILES (Magic in
# two files, each under ~50 MB, by shard_of) and their own small card files (R2_DIR/cards/<n>.json, same shard_of)
# for the price page's scan lookup. prices_version.json's "files" lists them ({ cards, changedAt, sha256, r2: true },
# carried over by the other parts). The rest of this script never sees them: price_history.json, the card files in
# git, the stock list and condition prices are as before. Products on the stock list are left to part 5 (their
# entries stay in prices_magic.json / prices_yugioh.json, which keep the stocked and sealed cards, so older app
# builds keep working). The price page (R2_GAME_FILES in index.html) and the shop app (price-cache.js) read R2_FILES:
# keep the lists the same. Runs only with R2_ENABLED=1 (the workflow sets it when the R2 secrets are there).
R2_GAME_CATEGORIES = [(1, "Magic"), (2, "YuGiOh")]
R2_GAME_GROUP = "r2-all"
R2_DIR = "r2"
R2_PUBLIC = "https://data.kantomisplay.cc/"
R2_FILES = {"Magic: The Gathering": ["prices_magic_all_1.json", "prices_magic_all_2.json"],
            "Yu-Gi-Oh!": ["prices_yugioh_all_1.json"]}

# Every English card by these illustrators, in every printing TCGplayer prices (regular, holo,
# reverse holo, 1st Edition, Unlimited...), from TCGdex's artist (illustrator) field. Names must be
# spelled as printed on the cards; each run logs how many cards each name found.
ARTISTS = ["Mitsuhiro Arita", "Ken Sugimori", "Shinji Kanda", "Yuka Morii", "Kagemaru Himeno", "Tomokazu Komiya"]
# TCGplayer's printing names (as price keys): the first one a card has is its main entry (plain ID); reverse holos
# get -reverse like everywhere else; the rest get a suffix and a label, e.g. base1-4-1st-edition-holofoil
PRINTING_ORDER = ["holofoil", "normal", "unlimitedHolofoil", "unlimited", "1stEditionHolofoil", "1stEditionNormal", "1stEdition"]
PRINTING_LABELS = {
    "holofoil": "Holo", "normal": "Non-Holo", "unlimitedHolofoil": "Unlimited Holo", "unlimited": "Unlimited",
    "1stEditionHolofoil": "1st Edition Holo", "1stEditionNormal": "1st Edition", "1stEdition": "1st Edition",
}

# Cards the shop stocks, from a TCGplayer inventory export (only the product columns are
# kept: no quantities or prices). Every card listed gets condition pricing (NM-DMG), and
# cards not already in the database are added from TCGplayer's data. To update the list,
# replace this file with a new export trimmed to the same columns.
STOCK_FILE = "stock_cards.csv"
# Card games the stock list can include: TCGplayer product line -> TCGCSV category ID
TCGCSV_CATEGORIES = {"Pokemon": 3, "Pokemon Japan": 85, "Magic": 1, "YuGiOh": 2,
                     "One Piece Card Game": 68, "Lorcana TCG": 71}
# Japanese Pokémon (TCGCSV category 85): every main Scarlet & Violet and Mega Evolution
# expansion (set codes like "SV7: ...", "SV2a: ...", "m1L: ...", "M6a: ..."), Double Rare and
# above, plus every card in the SV-P / M-P promo sets. IDs look like jp-<TCGplayer product ID>.
JAPAN_CATEGORY = 85
JAPAN_SET_CODE = re.compile(r"^(SV\d+[A-Za-z]?|[Mm]\d+[A-Za-z]?):\s")
JAPAN_PROMO_SETS = {"SV-P Promotional Cards", "M-P Promotional Cards"}
JAPAN_SKIP_RARITIES = {"", "Common", "Uncommon", "Rare", "None", "Code Card"}
# Chinese and Korean cards (owner's request; part 5): TCGplayer sells neither, so they have no price ("Ask staff",
# priced by staff in the shop app). TCGdex's card lists (api.tcgdex.net) for the languages in ASIAN_IMPORT, plus
# the cards staff add by hand in the app (ADDED_CARDS_FILE: { cards: [{ lang, set, number, name, setName, total,
# addedAt, by, removed }] }). Their sets use the Japanese set codes and numbers, so a card with a Japanese twin on
# TCGplayer takes its English name, rarity and picture (the local name is kept as localName). IDs look like
# zhtw-SV8-132, ko-SV4K-001, zhcn-CSV8C-001. If TCGdex can't be reached, last run's imported cards are kept.
ASIAN_LANGUAGES = {"zh-tw": ("zhtw", "Pokémon (Traditional Chinese)", "Traditional Chinese"),
                   "zh-cn": ("zhcn", "Pokémon (Simplified Chinese)", "Simplified Chinese"),
                   "ko": ("ko", "Pokémon (Korean)", "Korean")}
ASIAN_IMPORT = ["zh-tw", "ko"]  # TCGdex's Simplified Chinese sets are empty or copies of the Traditional ones
ASIAN_GROUP = "asia"
TCGDEX_BASE = "https://api.tcgdex.net/v2"
ADDED_CARDS_FILE = "added_cards.json"
# Other spellings of those product lines seen in TCGplayer exports
PRODUCT_LINE_ALIASES = {
    "Pokémon": "Pokemon",
    "Magic: The Gathering": "Magic",
    "MTG": "Magic",
    "Yu-Gi-Oh!": "YuGiOh",
    "Yu-Gi-Oh": "YuGiOh",
    "YuGiOh!": "YuGiOh",
    "One Piece": "One Piece Card Game",
    "Disney Lorcana": "Lorcana TCG",
    "Lorcana": "Lorcana TCG",
}
# Shown on the price page and in the app
GAME_NAMES = {"Pokemon": "Pokémon", "Pokemon Japan": "Pokémon (Japanese)", "Magic": "Magic: The Gathering", "YuGiOh": "Yu-Gi-Oh!",
              "One Piece Card Game": "One Piece Card Game", "Lorcana TCG": "Disney Lorcana"}

# Bulk bin tags: fixed prices, no market lookup. Their QR stickers open the price page
# like any card, and the app's Sales tab can add them in quantity.
BULK_TAGS = [
    {"id": "bulk-100", "price": 1.00},
    {"id": "bulk-050", "price": 0.50},
    {"id": "bulk-025", "price": 0.25},
    {"id": "bulk-010", "price": 0.10},
]

# Rolling daily market prices, so the app can flag big price moves. Each run records
# today's price for every card; only the last week is kept (8 daily prices, so today
# can be compared with exactly 7 days ago).
HISTORY_FILE = "price_history.json"
VERSION_FILE = "prices_version.json"  # when the price files last changed: { updatedAt, part, cards, total, files }
# The card database is one file per card game: Pokémon (English and Japanese, and the bulk tags) stays in
# prices.json, other games go in their own file by the entry's "game" (empty, {}, until a game is stocked).
# The price page (GAME_FILES in index.html) and the shop app (GAME_FILES in price-cache.js) load and merge
# them, so a new file here needs adding there too. Shards and price history cover every game.
CATALOG_FILE = "prices.json"
GAME_FILES = {"Magic: The Gathering": "prices_magic.json", "Yu-Gi-Oh!": "prices_yugioh.json",
              "One Piece Card Game": "prices_onepiece.json", "Disney Lorcana": "prices_lorcana.json"}
# prices.json split into small files for the customer price page (see write_card_shards)
SHARD_DIR = "cards"
SHARD_COUNT = 128
# Every card on any shop's shelf (shop_stock*.json), for the website's stock list (see write_stock_catalog)
STOCK_CATALOG_FILE = "stock_catalog.json"
HISTORY_DAYS = 8

# TCGplayer market prices by condition (LP / MP / HP / DMG) from JustTCG's API, for
# condition-priced cards: every one on a shop's shelf (shop_stock_<shop>.json) at any price first
# (owner's request: a fixed percent of Near Mint was often wrong), then by price the stock list's
# (stock_cards.csv) and every one over CONDITION_MARKET_MIN
# (the price page's CONDITION_GUESS_MAX, above which a card with no data shows "Ask staff"; at or
# below it the page falls back to a percent). Written to condition_market.json (only this script
# writes it; staff prices from the app are in condition_prices.json and win over these). Runs in part 5
# or all, as often and for as many TCGplayer products as the JustTCG plan allows (JUSTTCG_PLANS).
# Needs the JUSTTCG_API_KEY repo secret; without it this step is skipped.
CONDITION_MARKET_FILE = "condition_market.json"
CONDITION_MARKET_MIN = 50

# JustTCG's plans (justtcg.com/pricing, Dec 2026), picked with the repo variable JUSTTCG_PLAN (owner's request: moving
# to a paid plan is one step; the API key stays the same on an upgrade, JustTCG's terms §9.4). Each run stays well
# inside the plan's limits:
#   free:    100 requests/day, 1,000/month, 10/minute, 20 cards a request. Once a week (6.5 days, so the nightly
#            part 5 on day 7 always catches it), at most 1,600 products: 80 requests a week (~350 a month).
#            Personal, non-commercial use only (terms §6).
#   starter: $19/month. 1,000/day, 10,000/month, 50/minute, 100 cards a request. Every night (20 hours), at most
#            8,000 products: 80 requests a night (~2,400 a month). Commercial use allowed (terms §7.1).
JUSTTCG_PLANS = {
    "free": {"batch": 20, "delay": 6.5, "max_products": 1600, "every_hours": 6.5 * 24},
    "starter": {"batch": 100, "delay": 1.3, "max_products": 8000, "every_hours": 20},
}
JUSTTCG_PLAN = os.environ.get("JUSTTCG_PLAN", "").strip().lower() or "free"
if JUSTTCG_PLAN not in JUSTTCG_PLANS:
    print(f"JUSTTCG_PLAN '{JUSTTCG_PLAN}' isn't a known plan: using free")
    JUSTTCG_PLAN = "free"
CONDITION_MARKET_MAX_PRODUCTS = JUSTTCG_PLANS[JUSTTCG_PLAN]["max_products"]
CONDITION_MARKET_EVERY_HOURS = JUSTTCG_PLANS[JUSTTCG_PLAN]["every_hours"]

# JustTCG's prices kept private (owner's request, Dec 2026, A2b): its terms (§7.2) allow showing them to the people
# using the website and app, but not publishing them as a dataset. With the repo variable JUSTTCG_PRIVATE=1,
# condition_market.json lives in a private Cloudflare R2 bucket (secrets R2_PRIVATE_BUCKET, R2_PRIVATE_ACCESS_KEY_ID,
# R2_PRIVATE_SECRET_ACCESS_KEY, with R2_ACCOUNT_ID; an R2 token for that bucket only), never in git, and the public
# card files (cards/<n>.json, stock_catalog.json) carry none of its prices: the website asks the staff site for the
# card it shows (kms-app's functions/api/site/condition) and the shop app for all of them (functions/api/condition),
# both reading that bucket. Without the switch, a run that has those secrets also saves a copy there, so the bucket
# is ready before the switch is turned on.
JUSTTCG_PRIVATE = os.environ.get("JUSTTCG_PRIVATE", "").strip() == "1"
PRIVATE_MARKET_KEY = "condition_market.json"

# Learned condition shares (owner's request, Dec 2026): for cards with no TCGplayer price for a condition, what cards
# like them sell for in it, as a share of Near Mint, learned from the cards that do have one, instead of the flat
# CONDITIONS percents. A small public table (condition_ratios.json: groups, never per-card prices), the derived
# "aggregate valuations" JustTCG's terms (§7.1) allow on a paid plan only: written only with JUSTTCG_PLAN=starter, and
# deleted when the plan isn't paid (the right to use JustTCG data ends with the subscription, §7.2), so the page goes
# back to the flat percents. Groups: Near Mint price band x era (a regulation mark = 'modern', else 'older') x rarity
# group; a group needs CONDITION_RATIO_MIN cards for a condition. The page's conditionShare (index.html) walks
# CONDITION_RATIO_LOOKUP from the finest group to the coarsest: keep band / era / rarity / lookup the same there.
# KMS Collection learns its own table the same way (kms-collection-data's scripts/cond-ratios.mjs), from free-plan data
# only, and stops learning once this repo's plan is paid.
CONDITION_RATIOS_FILE = "condition_ratios.json"
CONDITION_RATIO_BANDS = [5, 20, 50, 200]
CONDITION_RATIO_MIN = 12
CONDITION_RATIO_LOOKUP = [[1, 1, 1], [1, 1, 0], [1, 0, 1], [1, 0, 0], [0, 0, 0]]
# Bumped when the card choice or matching changes, so the next part 5 / all run fetches again at once
# instead of keeping a week of prices picked the old way (2: stocked cards at any price, 1st Edition matched).
CONDITION_MARKET_VERSION = 2

# Every single card over this market price gets the condition picker (owner's request), any game, except
# regular Double Rare ex cards (their stickers carry no condition; double_rare_ex). Once on it stays on, also
# if the price drops (mark_priced keeps the last run's flag), so printed condition stickers keep working.
CONDITION_PICKER_MIN = 2
JUSTTCG_URL = "https://api.justtcg.com/v1/cards"
JUSTTCG_BATCH = JUSTTCG_PLANS[JUSTTCG_PLAN]["batch"]
JUSTTCG_DELAY = JUSTTCG_PLANS[JUSTTCG_PLAN]["delay"]  # seconds between requests (the plan's per-minute limit)
JUSTTCG_CONDITIONS = {"Lightly Played": "LP", "Moderately Played": "MP", "Heavily Played": "HP", "Damaged": "DMG"}
CONDITION_ORDER = ["LP", "MP", "HP", "DMG"]  # best to worst, after Near Mint
# Inconclusive condition prices are left out, so the price page shows "Ask staff" for them:
#   - stale: TCGplayer's last report for that condition is older than CONDITION_STALE_DAYS
#   - out of order: more than CONDITION_ORDER_SLACK above a better condition (or Near Mint).
#     Within the slack it's market noise, and the price is capped at the better condition's.
# The raw prices are kept in the file ("raw"), and these rules re-applied on every part 5 / all
# run, so changing a rule never needs a new JustTCG fetch.
CONDITION_STALE_DAYS = 30
CONDITION_ORDER_SLACK = 0.10

# The daily update runs in 4 parts, 30 minutes apart, so no single run sends
# enough requests to get rate limited. Each part only replaces its own cards.
PARTS = {
    "1": "Double Rares, ACE SPECs, single cards, 30th Classic Collection and promos",
    "2": "151 holos and reverse holos, overnumbered cards from the first half of Scarlet & Violet, and every card by the artists in ARTISTS",
    "3": "Overnumbered cards from the second half of Scarlet & Violet, jumbo cards, and SV / ME commons, uncommons and rares over $0.50",
    "4": "Overnumbered cards from Mega Evolution, then the Sword & Shield era: V cards, secrets, galleries, promos and Prize Packs",
    "5": "Japanese Pokémon cards, then stocked cards from stock_cards.csv (Pokémon, Magic, Yu-Gi-Oh, One Piece, Lorcana) that aren't in the database yet",
    "6": "Stamped cards, Battle Academy cards and ball / Energy pattern variants from every TCGplayer Pokémon set",
    "7": "Every Pokémon sealed product on TCGplayer, English and Japanese",
    "8": "Every card in TCGplayer's Miscellaneous Cards & Products group (not Code Cards), and every card and sealed product in the McDonald's, Burger King, Trick or Trade, POP Series, Rumble and WoTC promo sets",
    "9": "Every Magic: The Gathering sealed product on TCGplayer",
    "10": "Every card in every Pokémon set (English and Japanese)",
    "11": "Every One Piece Card Game and Disney Lorcana card and sealed product",
    "12": "Every Magic: The Gathering and Yu-Gi-Oh! single, published to Cloudflare R2 (not git)",
}

_cards = None


def cards():
    """The English Pokémon cards (pokemon_cards.py), read as the steps ask for them."""
    global _cards
    if _cards is None:
        _cards = PokemonCards(get_json, REQUEST_DELAY, os.environ.get("CARD_SOURCE_CACHE"))
        _cards.reserve(read_catalog())  # new cards never take an ID prices.json already has
    return _cards


# Cards whose market price is under this show it as is, to the cent, with no rounding or $1.00 floor (owner's
# request). Must match MARKET_PRICE_UNDER in index.html (and UNDER in the shop app's lib/price-rules.js).
MARKET_PRICE_UNDER = 0.50


def calculate_store_price(raw_market_price):
    if raw_market_price is None:
        return 1.00
    try:
        val = float(raw_market_price)
    except (ValueError, TypeError):
        return 1.00

    if val < MARKET_PRICE_UNDER:
        return round(val, 2)

    dollar_part = math.floor(val)
    cents_part = val - dollar_part
    rounded_price = (dollar_part + 1) if cents_part >= 0.30 else dollar_part
    return max(1.00, float(rounded_price))


def get_json(url, headers=None):
    """GETs a URL, waiting and retrying when the server says to slow down.
    Raises if it still fails, so a partial prices.json is never saved."""
    error = None
    for attempt in range(MAX_RETRIES):
        retry_after = None
        try:
            resp = requests.get(url, headers=headers, timeout=30)
            if resp.status_code == 200:
                return resp.json()
            error = f"HTTP {resp.status_code}"
            if resp.status_code not in RETRY_STATUSES:
                break
            retry_after = resp.headers.get("Retry-After")
        except requests.RequestException as e:
            error = str(e)

        wait = int(retry_after) if retry_after and retry_after.isdigit() else min(60, 5 * 2 ** attempt)
        print(f"  {error}, retrying in {wait}s...")
        time.sleep(wait)

    raise RuntimeError(f"Could not fetch {url}: {error}")


def market_price(card, variants):
    prices = card.get("tcgplayer", {}).get("prices", {})
    for variant in variants:
        if variant in prices and prices[variant].get("market") is not None:
            return prices[variant]["market"]
    return None


def has_variant(card, variant):
    return variant in card.get("tcgplayer", {}).get("prices", {})


# Card kinds (an entry's "kind", Pokémon cards only; the stock lists' "Card type" filter): from TCGdex's
# category / trainer and energy type (as supertype / subtypes) or TCGplayer's "Card Type" ("Trainer - Supporter", "Fire", "Special Multi Energy")
TRAINER_KINDS = {"item": "Item", "supporter": "Supporter", "stadium": "Stadium", "pokemon tool": "Pokémon Tool",
                 "pokémon tool": "Pokémon Tool", "technical machine": "Pokémon Tool"}


def api_kind(card):
    supertype = (card.get("supertype") or "").lower()
    subtypes = [s.lower() for s in card.get("subtypes") or []]
    if supertype.startswith("pok"):
        return "Pokémon"
    if supertype == "energy":
        return "Special Energy" if "special" in subtypes else "Basic Energy"
    if supertype == "trainer":
        return next((TRAINER_KINDS[s] for s in subtypes if s in TRAINER_KINDS), "Trainer")
    return None


def tcgplayer_kind(card_type):
    t = (card_type or "").strip().lower()
    if not t or t == "none":
        return None
    if t.startswith("trainer"):
        return TRAINER_KINDS.get(t.partition("-")[2].strip(), "Trainer")
    if "energy" in t:
        return "Basic Energy" if t == "energy" or t.startswith("basic") else "Special Energy"
    return "Pokémon"  # the Pokémon's type: Fire, Water, Colorless...


_listed = None  # (product ID, printing kind) -> its ID in prices.json at the start of the run


def listed_elsewhere(card_id, card, kind):
    """True when a card that's new to prices.json is already listed under another ID (a tcg- entry from the stock
    list, a whole set, the variants...): that ID stays the only one, so its stickers keep working and the other
    steps don't drop it as "listed another way"."""
    global _listed
    if _listed is None:
        previous = read_catalog()
        _listed = {"ids": set(previous), "products": {}}
        for k, v in previous.items():
            key = entry_product_key(k, v)
            if key:
                _listed["products"].setdefault(key, k)
    if card_id in _listed["ids"]:
        return False
    match = re.search(r"/product/(\d+)", card.get("tcgplayer", {}).get("url", ""))
    other = match and _listed["products"].get((match.group(1), kind))
    return bool(other) and other != card_id


def add_card(catalog, card, raw_market, card_id=None, reverse=False, kind=None):
    """Adds a card's entry; False (and nothing added) when it's new and already listed under another ID."""
    card_id = card_id or card.get("id")
    kind = kind or ("reverse" if reverse else "1st" if "-1st-edition" in card_id else "base")
    if listed_elsewhere(card_id, card, kind):
        return False
    name = card.get("name")
    rarity = card.get("rarity") or "Single"
    if reverse:
        name += " (Reverse Holo)"
        rarity += " Reverse Holo"

    entry = {
        "id": card_id,
        "name": name,
        "setName": card.get("set", {}).get("name", "Scarlet & Violet"),
        "number": card.get("number", "???"),
        "printedTotal": card.get("set", {}).get("printedTotal", ""),
        "rarity": rarity,
        "price": calculate_store_price(raw_market),
        "rawMarket": raw_market,
        "image": card.get("images", {}).get("small", ""),
        "tcgUrl": card.get("tcgplayer", {}).get("url", "https://www.tcgplayer.com")
    }
    cards().remember(card)  # its ID stays the same from now on (card_ids.json)
    kind = api_kind(card) or tcgplayer_kind(card.get("cardType"))
    if kind:
        entry["kind"] = kind
    if card.get("regulationMark"):
        entry["mark"] = card["regulationMark"]
    # The price page shows a condition picker for these cards
    if is_overnumbered(card):
        entry["overnumbered"] = True
    if entry.get("overnumbered") or card.get("set", {}).get("id") in CONDITION_PRICING_SETS:
        entry["conditionPricing"] = True
    catalog[card_id] = entry
    return True


def add_reverse_holo(catalog, card):
    if has_variant(card, "reverseHolofoil"):
        add_card(catalog, card, market_price(card, ["reverseHolofoil"]),
                 card_id=f"{card['id']}-reverse", reverse=True)


def is_overnumbered(card):
    if card.get("set", {}).get("id") in OVERNUMBERED_SKIP_SETS:
        return False
    number = str(card.get("number", ""))
    if number and not re.search(r"\d", number):
        return True  # letter-numbered secrets, e.g. the 30th Celebration RGB Mews
    match = re.match(r"\d+", number)
    printed_total = card.get("set", {}).get("printedTotal") or 0
    return bool(match) and printed_total > 0 and int(match.group()) > printed_total


def fetch_rarity(catalog, rarity):
    print(f"Fetching live prices for all {rarity} cards...")
    count = 0
    for card in cards().cards_in_series(OVERNUMBERED_SERIES):
        if card.get("rarity") != rarity:
            continue
        add_card(catalog, card, market_price(card, ["holofoil", "normal", "reverseHolofoil"]))
        count += 1
    print(f"Synced {count} {rarity} cards")


def fetch_singles(catalog):
    print("Fetching live prices for individual cards...")
    singles = cards().cards_by_id(SINGLE_CARD_IDS)
    for card in singles:
        add_card(catalog, card, market_price(card, ["holofoil", "normal", "reverseHolofoil"]))
        add_reverse_holo(catalog, card)

    found = set(card["id"] for card in singles)
    missing = [card_id for card_id in SINGLE_CARD_IDS if card_id not in found]
    print(f"Synced {len(singles)} individual cards" + (f" (not found: {', '.join(missing)})" if missing else ""))


def fetch_all_holos(catalog, set_id):
    print(f"Fetching live prices for every holo and reverse holo in {set_id}...")
    holos = reverses = 0
    for card in cards().cards_in_set(set_id):
        if has_variant(card, "holofoil"):
            add_card(catalog, card, market_price(card, ["holofoil"]))
            holos += 1
        if has_variant(card, "reverseHolofoil"):
            add_reverse_holo(catalog, card)
            reverses += 1
    print(f"Synced {holos} holofoils and {reverses} reverse holos from {set_id}")


def fetch_all_cards(catalog, set_id):
    print(f"Fetching live prices for every card in {set_id}...")
    set_cards = cards().cards_in_set(set_id)
    for card in set_cards:
        add_card(catalog, card, market_price(card, ["holofoil", "normal", "reverseHolofoil"]))
    print(f"Synced {len(set_cards)} cards from {set_id}")


def overnumbered_sets(part):
    """Splits the overnumbered sets between parts 2, 3 and 4 (or returns all of them)."""
    sets = [s for s in cards().sets()]
    sets = [s for s in sets if s.get("series") in OVERNUMBERED_SERIES and s.get("id") not in OVERNUMBERED_SKIP_SETS]
    sets.sort(key=lambda s: s.get("releaseDate", ""))

    sv_sets = [s for s in sets if s.get("series") == "Scarlet & Violet"]
    other_sets = [s for s in sets if s.get("series") != "Scarlet & Violet"]
    half = (len(sv_sets) + 1) // 2
    return {"2": sv_sets[:half], "3": sv_sets[half:], "4": other_sets}.get(part, sets)


def fetch_overnumbered(catalog, part):
    print("Fetching live prices for overnumbered cards...")
    for card_set in overnumbered_sets(part):
        count = 0
        for card in cards().cards_in_set(card_set["id"]):
            if is_overnumbered(card):
                add_card(catalog, card, market_price(card, ["holofoil", "normal", "reverseHolofoil"]))
                count += 1
        print(f"  {card_set.get('name')}: {count} overnumbered cards")


def get_extended(product, field):
    for item in product.get("extendedData", []):
        if item.get("name") == field:
            return item.get("value")
    return None


def slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def variant_label(product_name):
    # "Pikachu - 027 (Pokemon Center Exclusive)" -> "Pokemon Center Exclusive"
    parts = re.findall(r"\(([^)]*)\)|\[([^\]]*)\]", product_name)
    return " ".join(a or b for a, b in parts)


def display_name(product_name):
    # "Meganium - 001 [Staff]" -> "Meganium [Staff]"
    return re.sub(r"\s+-\s+\d+[A-Za-z]?\b", "", product_name).strip()


def fetch_promo_group(catalog, group):
    print(f"Fetching live prices for {group['setName']}...")
    products = get_json(f"{TCGCSV_BASE}/{group['groupId']}/products", headers=TCGCSV_HEADERS).get("results", [])
    price_rows = get_json(f"{TCGCSV_BASE}/{group['groupId']}/prices", headers=TCGCSV_HEADERS).get("results", [])

    prices_by_product = {}
    for row in price_rows:
        prices_by_product.setdefault(row["productId"], {})[row.get("subTypeName")] = row.get("marketPrice")

    # Group products by card number so the plain version gets the simple ID
    # (svp-161) and stamped / staff / exclusive versions get a suffix
    by_number = {}
    for product in products:
        number = get_extended(product, "Number")
        if not number:
            continue
        # A few promos are listed as "134/142"; the promo number is the first part
        number = number.split("/")[0].strip()
        by_number.setdefault(number, []).append(product)

    added = 0
    for number, group_products in by_number.items():
        def plainness(p):
            name = p.get("name", "")
            return ("[" in name) * 2 + ("(" in name), p["productId"]

        group_products.sort(key=plainness)
        base_id = f"{group['prefix']}-{number.lstrip('0') or '0'}"

        for i, product in enumerate(group_products):
            card_id = base_id
            if i > 0:
                card_id = f"{base_id}-{slugify(variant_label(product['name'])) or product['productId']}"
                if card_id in catalog:
                    card_id = f"{base_id}-{product['productId']}"

            variants = prices_by_product.get(product["productId"], {})
            raw_market = None
            for variant in PRICE_VARIANT_ORDER:
                if variants.get(variant) is not None:
                    raw_market = variants[variant]
                    break
            if raw_market is None:
                raw_market = next((v for v in variants.values() if v is not None), None)

            catalog[card_id] = {
                "id": card_id,
                "name": display_name(product.get("name", "")),
                "setName": group["setName"],
                "number": number,
                "printedTotal": "",
                "rarity": "Promo",
                "price": calculate_store_price(raw_market),
                "rawMarket": raw_market,
                "image": product.get("imageUrl", ""),
                "tcgUrl": product.get("url", "https://www.tcgplayer.com")
            }
            if tcgplayer_kind(get_extended(product, "Card Type")):
                catalog[card_id]["kind"] = tcgplayer_kind(get_extended(product, "Card Type"))
            added += 1

    print(f"Synced {added} cards from {group['setName']}")
    time.sleep(0.5)


def fetch_swsh_era(catalog):
    """Sword & Shield era cards (see SWSH_ERA_GROUP, SWSH_GALLERY, SWSH_EXTRA_GROUPS), as tcg-<product ID> entries."""
    groups = get_json(f"{TCGCSV_BASE}/groups", headers=TCGCSV_HEADERS).get("results", [])
    time.sleep(REQUEST_DELAY)
    wanted = [g for g in groups if SWSH_ERA_GROUP.match(g["name"]) or SWSH_EXTRA_GROUPS.match(g["name"])]
    print(f"Fetching live prices for Sword & Shield era cards from {len(wanted)} sets...")
    total = 0
    for g in wanted:
        # Galleries, promos and Prize Packs: every card; the main sets: V cards and secrets
        whole = bool(SWSH_GALLERY.search(g["name"]) or SWSH_EXTRA_GROUPS.match(g["name"]))
        products = get_json(f"{TCGCSV_BASE}/{g['groupId']}/products", headers=TCGCSV_HEADERS).get("results", [])
        time.sleep(REQUEST_DELAY)
        prices = {}
        for p in get_json(f"{TCGCSV_BASE}/{g['groupId']}/prices", headers=TCGCSV_HEADERS).get("results", []):
            prices.setdefault(p["productId"], {})[p.get("subTypeName")] = p.get("marketPrice")
        time.sleep(REQUEST_DELAY)
        # Drop only the set code: "SWSH07: Evolving Skies" -> "Evolving Skies", "SWSH: Crown Zenith: Galarian
        # Gallery" -> "Crown Zenith: Galarian Gallery", "Shining Fates: Shiny Vault" stays as it is
        set_name = re.sub(r"^SWSH\d*:\s*", "", g["name"])
        added = 0
        for product in products:
            data = {e.get("name"): e.get("value") for e in product.get("extendedData", [])}
            number = (data.get("Number") or "").strip()
            if not number:
                continue  # sealed products and other non-cards
            name = re.sub(r"\s+-\s+\S*\d\S*$", "", product["name"]).strip()
            card_number, _, printed_total = number.partition("/")
            card_number, printed_total = card_number.strip(), printed_total.strip()
            overnumbered = (card_number.isdigit() and printed_total.isdigit()
                            and int(card_number) > int(printed_total))
            if not (whole or overnumbered or V_FAMILY.search(name)):
                continue
            raw_market = pick_price(prices.get(product["productId"], {}), "Holofoil")
            card_id = f"tcg-{product['productId']}"
            entry = {
                "id": card_id,
                "name": name,
                "setName": set_name,
                "number": card_number,
                "printedTotal": printed_total,
                "rarity": (data.get("Rarity") or "").strip() or ("Promo" if "Promo" in g["name"] else "Single"),
                "price": calculate_store_price(raw_market),
                "rawMarket": raw_market,
                "image": product.get("imageUrl", ""),
                "tcgUrl": product.get("url") or f"https://www.tcgplayer.com/product/{product['productId']}",
                "game": GAME_NAMES["Pokemon"],
                "group": "swsh",
            }
            if tcgplayer_kind(data.get("Card Type")):
                entry["kind"] = tcgplayer_kind(data.get("Card Type"))
            # Like the Scarlet & Violet secrets: overnumbered and gallery cards get the condition picker
            if overnumbered and "Prize Pack" not in g["name"] and "Promo" not in g["name"]:
                entry["overnumbered"] = True
            if entry.get("overnumbered") or SWSH_GALLERY.search(g["name"]):
                entry["conditionPricing"] = True
            catalog[card_id] = entry
            added += 1
        print(f"  {set_name}: {added} cards")
        total += added
    print(f"Synced {total} Sword & Shield era cards")


def tcgcsv_group(group_id):
    """(products, {productId: {printing: market price}}) for a TCGplayer Pokémon group."""
    products = get_json(f"{TCGCSV_BASE}/{group_id}/products", headers=TCGCSV_HEADERS).get("results", [])
    time.sleep(REQUEST_DELAY)
    prices = {}
    for p in get_json(f"{TCGCSV_BASE}/{group_id}/prices", headers=TCGCSV_HEADERS).get("results", []):
        prices.setdefault(p["productId"], {})[p.get("subTypeName")] = p.get("marketPrice")
    time.sleep(REQUEST_DELAY)
    return products, prices


def tcgcsv_entry(product, card_id, set_name, raw_market, group, reverse=False, game="Pokemon"):
    """A prices.json entry for a TCGplayer product (tcg- IDs, like stocked cards)."""
    data = {e.get("name"): e.get("value") for e in product.get("extendedData", [])}
    number, _, printed_total = (data.get("Number") or "").partition("/")
    # "Charizard EX - XY17 (XY Black Star Promos)" -> "Charizard EX (XY Black Star Promos)"
    name = re.sub(r"\s+-\s+\S*\d\S*", "", product["name"]).strip()
    entry = {
        "id": card_id,
        "name": name + (" (Reverse Holo)" if reverse else ""),
        "setName": set_name,
        "number": number.strip(),
        "printedTotal": printed_total.strip(),
        "rarity": ((data.get("Rarity") or "Single").strip() + (" Reverse Holo" if reverse else "")),
        "price": calculate_store_price(raw_market),
        "rawMarket": raw_market,
        "image": product.get("imageUrl", ""),
        "tcgUrl": product.get("url") or f"https://www.tcgplayer.com/product/{product['productId']}",
        "game": GAME_NAMES[game],
        "group": group,
    }
    kind = tcgplayer_kind(data.get("Card Type")) if game.startswith("Pokemon") else None
    if kind:
        entry["kind"] = kind
    return entry


def fetch_jumbo(catalog, groups):
    """Every card in TCGplayer's Jumbo Cards group."""
    group = next((g for g in groups if g["name"] == JUMBO_GROUP), None)
    if not group:
        print("  No Jumbo Cards group on TCGplayer: skipped")
        return
    products, prices = tcgcsv_group(group["groupId"])
    for product in products:
        raw_market = pick_price(prices.get(product["productId"], {}), "Holofoil")
        card_id = f"tcg-{product['productId']}"
        catalog[card_id] = tcgcsv_entry(product, card_id, "Jumbo Cards", raw_market, "jumbo")
    print(f"Synced {len(products)} jumbo cards")


def fetch_sv_me_commons(catalog, groups, existing):
    """Scarlet & Violet / Mega Evolution commons, uncommons and rares over CHEAP_MIN_PRICE (see above).
    existing: prices.json as it is now, to keep cards added before and skip printings already listed."""
    covered = {}
    for card_id, entry in existing.items():
        key = entry_product_key(card_id, entry)
        if key and not is_stock_entry(card_id, entry):
            covered[key] = entry.get("group")
    wanted = [g for g in groups if SV_ME_GROUP.match(g["name"]) and not SV_ME_SKIP_GROUPS.search(g["name"])]
    print(f"Fetching commons, uncommons and rares over ${CHEAP_MIN_PRICE:.2f} from {len(wanted)} Scarlet & Violet / Mega Evolution sets...")
    added = 0
    for g in wanted:
        products, prices = tcgcsv_group(g["groupId"])
        set_name = re.sub(r"^(SV\d*|ME\d*):\s*", "", g["name"])
        for product in products:
            data = {e.get("name"): e.get("value") for e in product.get("extendedData", [])}
            if (data.get("Rarity") or "").strip() not in CHEAP_RARITIES:
                continue
            variants = prices.get(product["productId"], {})
            pid = str(product["productId"])
            printings = [("base", f"tcg-{pid}", variants.get("Holofoil") if variants.get("Holofoil") is not None else variants.get("Normal")),
                         ("reverse", f"tcg-{pid}-reverse", variants.get("Reverse Holofoil"))]
            for kind, card_id, raw_market in printings:
                if raw_market is None:
                    continue
                owner = covered.get((pid, kind), "none")
                if owner not in ("none", "svme-cheap"):
                    continue  # already listed another way (e.g. the 151 holos, single cards)
                if raw_market <= CHEAP_MIN_PRICE and owner != "svme-cheap":
                    continue
                catalog[card_id] = tcgcsv_entry(product, card_id, set_name, raw_market, "svme-cheap", reverse=kind == "reverse")
                added += 1
    print(f"Synced {added} commons, uncommons and rares")


def fetch_variants(catalog, groups, existing):
    """Stamped cards, Battle Academy cards and ball / Energy pattern variants (see STAMPED above), as
    tcg- entries. existing: prices.json as it is now (kept cards, and printings listed another way)."""
    covered = {}
    for card_id, entry in existing.items():
        key = entry_product_key(card_id, entry)
        if key and not is_stock_entry(card_id, entry):
            covered[key] = entry.get("group")
    print(f"Looking for stamped cards and pattern variants in {len(groups)} sets...")
    counts = {"stamped": 0, "pattern": 0, "battle academy": 0}
    for g in groups:
        products = get_json(f"{TCGCSV_BASE}/{g['groupId']}/products", headers=TCGCSV_HEADERS).get("results", [])
        time.sleep(0.5)
        candidates = []
        for product in products:
            data = {e.get("name"): e.get("value") for e in product.get("extendedData", [])}
            if not data.get("Number"):
                continue  # sealed products, boxes, code cards
            name = product.get("name", "")
            if BATTLE_ACADEMY.match(g["name"]):
                kind = "battle academy"
            elif STAMPED.search(name) and not re.search(r"^(Unfair|Reset) Stamp\b", name):  # trainer cards named "... Stamp"
                kind = "stamped"
            elif BALL_PATTERN.search(name):
                kind = "pattern"
            else:
                continue
            owner = covered.get((str(product["productId"]), "base"), "none")
            if owner not in ("none", "variants"):
                continue  # already listed another way
            candidates.append((product, kind, owner))
        if not candidates:
            continue
        prices = {}
        for p in get_json(f"{TCGCSV_BASE}/{g['groupId']}/prices", headers=TCGCSV_HEADERS).get("results", []):
            prices.setdefault(p["productId"], {})[p.get("subTypeName")] = p.get("marketPrice")
        time.sleep(0.5)
        set_name = re.sub(r"^(SV\d*|ME\d*|SWSH\d*|SM\d*|XY\d*):\s*", "", g["name"])
        for product, kind, owner in candidates:
            raw_market = pick_price(prices.get(product["productId"], {}), "Holofoil")
            if kind != "stamped" and owner != "variants" and (raw_market or 0) <= CHEAP_MIN_PRICE:
                continue
            card_id = f"tcg-{product['productId']}"
            catalog[card_id] = tcgcsv_entry(product, card_id, set_name, raw_market, "variants")
            counts[kind] += 1
    print(f"Synced {counts['stamped']} stamped cards, {counts['pattern']} pattern variants and {counts['battle academy']} Battle Academy cards")


def is_sealed(product):
    data = {e.get("name") for e in product.get("extendedData", [])}
    return not data & {"Number", "Rarity"}


def fetch_sealed(catalog, part, previous):
    """Sealed products of the games in SEALED_GAMES[part]. previous: prices.json as it is now, for each product's
    "marketAt": when TCGplayer's market price last changed. A staff price set after that wins over TCGplayer's
    (the owner's rule for condition prices: a staff price holds until TCGplayer has newer data)."""
    now = datetime.now(timezone.utc).isoformat()
    for category, game in SEALED_GAMES[part]:
        base = f"https://tcgcsv.com/tcgplayer/{category}"
        groups = get_json(f"{base}/groups", headers=TCGCSV_HEADERS).get("results", [])
        time.sleep(REQUEST_DELAY)
        # The WHOLE_GROUPS sets are part 8's
        wanted = [g for g in groups if not SEALED_SKIP_GROUPS.match(g["name"]) and not (game == "Pokemon" and WHOLE_GROUPS.match(g["name"]))]
        print(f"Looking for {GAME_NAMES[game]} sealed products in {len(wanted)} sets...")
        added = priced = 0
        for g in wanted:
            products = get_json(f"{base}/{g['groupId']}/products", headers=TCGCSV_HEADERS).get("results", [])
            time.sleep(0.5)
            products = [p for p in products if is_sealed(p)]
            if not products:
                continue
            prices = {}
            for p in get_json(f"{base}/{g['groupId']}/prices", headers=TCGCSV_HEADERS).get("results", []):
                prices.setdefault(p["productId"], {})[p.get("subTypeName")] = p.get("marketPrice")
            time.sleep(0.5)
            # Without the set code, like the cards: "SV07: Stellar Crown" -> "Stellar Crown" (Japanese: like fetch_japanese)
            set_name = {"Pokemon": SEALED_SET_PREFIX.sub("", g["name"]), "Pokemon Japan": g["name"].split(": ", 1)[-1]}.get(game, g["name"])
            for product in products:
                raw_market = pick_price(prices.get(product["productId"], {}), "Normal")
                catalog[f"tcg-{product['productId']}"] = sealed_entry(product, set_name, raw_market, previous, now, game)
                added += 1
                priced += raw_market is not None
        print(f"Synced {added} {GAME_NAMES[game]} sealed products ({added - priced} without a TCGplayer market price: Ask staff)")


def sealed_entry(product, set_name, raw_market, previous, now, game="Pokemon"):
    """A prices.json entry for a sealed product. previous: prices.json as it is now (keeps "marketAt" while the
    market price stays the same). game: a GAME_NAMES key."""
    card_id = f"tcg-{product['productId']}"
    before = previous.get(card_id) or {}
    same = before.get("group") == "sealed" and before.get("rawMarket") == raw_market
    return {
        "id": card_id,
        "name": re.sub(r"\s+", " ", product["name"]).strip(),
        "setName": set_name,
        "number": "",
        "printedTotal": "",
        "rarity": SEALED_RARITY,
        "price": calculate_store_price(raw_market) if raw_market is not None else None,
        "rawMarket": raw_market,
        "marketAt": (before.get("marketAt") if same else None) or now,
        "image": product.get("imageUrl", ""),
        "tcgUrl": product.get("url") or f"https://www.tcgplayer.com/product/{product['productId']}",
        "game": GAME_NAMES[game],
        "group": "sealed",
        "sealed": True,
    }


def fetch_whole_groups(catalog, groups, existing):
    """Every card in Miscellaneous Cards & Products (see MISC_SKIP_RARITIES; its sealed products are part 7's),
    and every card and sealed product in WHOLE_GROUPS. existing: prices.json as it is now, to leave printings
    listed another way to their own step."""
    now = datetime.now(timezone.utc).isoformat()
    covered = {}
    for card_id, entry in existing.items():
        key = entry_product_key(card_id, entry)
        if key:
            covered[key] = "stock" if is_stock_entry(card_id, entry) else entry.get("group")
    others = regular_entries(existing, "misc")
    wanted =[g for g in groups if g["name"] == SEALED_MISC_GROUP or WHOLE_GROUPS.match(g["name"])]
    print(f"Fetching every card in {len(wanted)} whole sets (Miscellaneous Cards & Products, see WHOLE_GROUPS)...")
    total = unpriced = 0
    for g in wanted:
        misc = g["name"] == SEALED_MISC_GROUP
        products, prices = tcgcsv_group(g["groupId"])
        added = 0
        for product in products:
            variants = prices.get(product["productId"], {})
            if is_sealed(product):
                if not misc:
                    catalog[f"tcg-{product['productId']}"] = sealed_entry(product, g["name"], pick_price(variants, "Normal"), existing, now)
                    added += 1
                continue
            data = {e.get("name"): e.get("value") for e in product.get("extendedData", [])}
            if (data.get("Rarity") or "").strip() in MISC_SKIP_RARITIES or re.search(r"\bCode Card\b", product["name"]):
                continue
            pid = str(product["productId"])
            base = {k: v for k, v in variants.items() if "Reverse" not in (k or "")}
            # (kind for matching other steps' entries, ID, market price, label added to the name)
            printings = [("base", f"tcg-{pid}", pick_price(base, "Holofoil") if base else None, "")]
            if variants.get("Holofoil") is not None and variants.get("Normal") is not None:
                printings = [("base", f"tcg-{pid}", variants["Holofoil"], " (Holo)"),
                             ("base", f"tcg-{pid}-non-holo", variants["Normal"], " (Non-Holo)")]
            if variants.get("Reverse Holofoil") is not None:
                if base:
                    printings.append(("reverse", f"tcg-{pid}-reverse", variants["Reverse Holofoil"], ""))
                else:
                    printings = [("base", f"tcg-{pid}", variants["Reverse Holofoil"], "")]  # only sold as a reverse holo
            if covered.get((pid, "base"), "misc") != "misc":
                partner = holo_partner(pid, variants, others.get(pid, []))
                if partner:
                    printings.append(partner)
            for kind, card_id, raw_market, label in printings:
                if covered.get((pid, kind), "misc") != "misc":
                    continue  # already listed another way
                entry = tcgcsv_entry(product, card_id, g["name"], raw_market, "misc", reverse=kind == "reverse")
                entry["name"] += label
                if kind == "partner":
                    entry["holoPartner"] = True
                if raw_market is None:
                    entry["price"] = None  # Ask staff
                    unpriced += 1
                catalog[card_id] = entry
                added += 1
        print(f"  {g['name']}: {added}")
        total += added
    print(f"Synced {total} cards and sealed products from whole sets ({unpriced} cards without a TCGplayer market price: Ask staff)")


def fetch_whole_sets(catalog, existing, categories=WHOLE_SET_CATEGORIES, group=WHOLE_SET_GROUP, skip_products=()):
    """Every card in every Pokémon set (see WHOLE_SET_CATEGORIES), or (part 11) every One Piece and Lorcana card
    (OTHER_GAME_CATEGORIES, group OTHER_GAME_GROUP), or (part 12) every Magic and Yu-Gi-Oh! single (R2_GAME_CATEGORIES).
    existing: prices.json as it is now, without the old entries of that group (rebuilt here).
    skip_products: TCGplayer product IDs (strings) left to another step (part 12: the stock list's, part 5's)."""
    covered = set()
    for card_id, entry in existing.items():
        key = entry_product_key(card_id, entry)
        if key:
            covered.add(key)
    others = regular_entries(existing, group)
    total = unpriced = 0
    for category, game in categories:
        base = f"https://tcgcsv.com/tcgplayer/{category}"
        groups = get_json(f"{base}/groups", headers=TCGCSV_HEADERS).get("results", [])
        time.sleep(REQUEST_DELAY)
        groups = [g for g in groups if g["name"] not in (SEALED_MISC_GROUP, JUMBO_GROUP) and not WHOLE_GROUPS.match(g["name"])]
        print(f"Looking for {GAME_NAMES[game]} sets: every card ({len(groups)} sets)...")
        sets = 0
        for g in groups:
            products = get_json(f"{base}/{g['groupId']}/products", headers=TCGCSV_HEADERS).get("results", [])
            time.sleep(0.5)
            cards = [p for p in products if not is_sealed(p) and not re.search(r"Code Card", p["name"])]
            if not cards:
                continue
            sets += 1
            prices = {}
            for p in get_json(f"{base}/{g['groupId']}/prices", headers=TCGCSV_HEADERS).get("results", []):
                prices.setdefault(p["productId"], {})[p.get("subTypeName")] = p.get("marketPrice")
            time.sleep(0.5)
            set_name = {"Pokemon": SEALED_SET_PREFIX.sub("", g["name"]),
                        "Pokemon Japan": g["name"].split(": ", 1)[-1]}.get(game, g["name"])
            added = 0
            for product in cards:
                data = {e.get("name"): e.get("value") for e in product.get("extendedData", [])}
                if (data.get("Rarity") or "").strip() == "Code Card":
                    continue
                pid = str(product["productId"])
                if pid in skip_products:
                    continue
                variants = {k: v for k, v in prices.get(product["productId"], {}).items() if v is not None}
                # (kind for matching other steps' entries, ID, market price, label added to the name)
                printings = []
                regular = {k: v for k, v in variants.items() if printing_kind(k) == "base"}
                if regular.get("Holofoil") is not None and regular.get("Normal") is not None:
                    printings += [("base", f"tcg-{pid}", regular["Holofoil"], " (Holo)"),
                                  ("base", f"tcg-{pid}-non-holo", regular["Normal"], " (Non-Holo)")]
                elif regular:
                    printings.append(("base", f"tcg-{pid}", pick_price(regular, "Holofoil"), ""))
                for name, value in variants.items():
                    if printing_kind(name) == "1st":
                        printings.append(("1st", f"tcg-{pid}-{slugify(name)}", value, " (1st Edition)"))
                for name, value in variants.items():
                    if printing_kind(name) == "foil":  # One Piece Foil, Lorcana Cold Foil (labelled when there's a non-foil)
                        printings.append(("foil", f"tcg-{pid}-{slugify(name)}", value, f" ({name})" if regular else ""))
                if variants.get("Reverse Holofoil") is not None:
                    if printings:
                        printings.append(("reverse", f"tcg-{pid}-reverse", variants["Reverse Holofoil"], ""))
                    else:
                        printings.append(("base", f"tcg-{pid}", variants["Reverse Holofoil"], ""))  # only sold as a reverse holo
                if not printings:
                    printings = [("base", f"tcg-{pid}", None, "")]  # no TCGplayer market price: Ask staff
                if (pid, "base") in covered:
                    partner = holo_partner(pid, regular, others.get(pid, []))
                    if partner:
                        printings.append(partner)
                for kind, card_id, raw_market, label in printings:
                    if (pid, kind) in covered:
                        continue  # already listed another way
                    entry = tcgcsv_entry(product, card_id, set_name, raw_market, group,
                                         reverse=kind == "reverse", game=game)
                    entry["name"] += label
                    if kind == "partner":
                        entry["holoPartner"] = True
                    if raw_market is None:
                        entry["price"] = None
                        unpriced += 1
                    catalog[card_id] = entry
                    added += 1
            total += added
        print(f"  {sets} {GAME_NAMES[game]} sets")
    print(f"Synced {total} cards from whole sets ({unpriced} without a TCGplayer market price: Ask staff)")


def fetch_artists(catalog, existing):
    """Every card by the illustrators in ARTISTS, one entry per priced printing.
    existing: prices.json as it is now; printings already there as stocked cards are left to them,
    so stickers printed with their tcg- IDs keep working."""
    stocked = {entry_product_key(k, v) for k, v in existing.items() if is_stock_entry(k, v)} - {None}
    print("Fetching live prices for cards by " + ", ".join(ARTISTS) + "...")
    for artist in ARTISTS:
        artist_cards = cards().cards_by_artist(artist)
        if not artist_cards:
            print(f"  WARNING: no cards found for {artist} (check the spelling on the cards)")
            continue
        entries = 0
        for card in artist_cards:
            prices = card.get("tcgplayer", {}).get("prices", {})
            main = next((p for p in PRINTING_ORDER if p in prices), None)
            match = re.search(r"/product/(\d+)", card.get("tcgplayer", {}).get("url", ""))
            pid = match.group(1) if match else None
            for printing in [p for p in PRINTING_ORDER if p in prices] + (["reverseHolofoil"] if "reverseHolofoil" in prices else []) or [None]:
                reverse = printing == "reverseHolofoil"
                if pid and (pid, printing_kind(printing)) in stocked:
                    continue  # a stocked card with its own sticker ID
                raw_market = market_price(card, [printing]) if printing else None
                if printing and raw_market is None and printing != main:
                    continue  # printings with no price yet; the main one is listed anyway
                if reverse:
                    card_id = f"{card['id']}-reverse"
                elif printing in (main, None):
                    card_id = card["id"]
                else:
                    card_id = f"{card['id']}-{slugify(PRINTING_LABELS[printing])}"
                if not add_card(catalog, card, raw_market, card_id=card_id, reverse=reverse,
                                kind=printing_kind(printing)):
                    continue
                if printing and not reverse and printing != main:
                    catalog[card_id]["name"] += f" ({PRINTING_LABELS[printing]})"
                if printing_kind(printing) == "1st" and "-1st-edition" not in card_id:
                    catalog[card_id]["firstEdition"] = True  # a card only priced as 1st Edition keeps its plain ID
                catalog[card_id]["artist"] = card.get("artist") or artist
                entries += 1
        print(f"  {artist}: {len(artist_cards)} cards, {entries} printings")


def is_stock_entry(card_id, entry):
    """A card that's in prices.json only because it's on the stock list (rebuilt by part 5)."""
    return card_id.startswith("tcg-") and not entry.get("group")


def load_stock():
    try:
        with open(STOCK_FILE, encoding="utf-8-sig", newline="") as f:
            return [row for row in csv.DictReader(f) if row.get("Product ID")]
    except OSError:
        return []


def fetch_japanese(catalog):
    """Japanese Scarlet & Violet / Mega Evolution cards, Double Rare and up, plus SV-P / M-P promos."""
    base = f"https://tcgcsv.com/tcgplayer/{JAPAN_CATEGORY}"
    groups = get_json(f"{base}/groups", headers=TCGCSV_HEADERS).get("results", [])
    time.sleep(REQUEST_DELAY)
    wanted = [g for g in groups if JAPAN_SET_CODE.match(g["name"]) or g["name"] in JAPAN_PROMO_SETS]
    print(f"Fetching live prices for Japanese cards from {len(wanted)} sets...")
    added = 0
    for g in wanted:
        promo = g["name"] in JAPAN_PROMO_SETS
        products = get_json(f"{base}/{g['groupId']}/products", headers=TCGCSV_HEADERS).get("results", [])
        time.sleep(REQUEST_DELAY)
        prices = {}
        for p in get_json(f"{base}/{g['groupId']}/prices", headers=TCGCSV_HEADERS).get("results", []):
            prices.setdefault(p["productId"], {})[p.get("subTypeName")] = p.get("marketPrice")
        time.sleep(REQUEST_DELAY)
        set_name = g["name"].split(": ", 1)[-1] if not promo else g["name"].replace(" Promotional Cards", " Promos")
        for product in products:
            data = {e.get("name"): e.get("value") for e in product.get("extendedData", [])}
            rarity = (data.get("Rarity") or "").strip()
            number = (data.get("Number") or "").strip()
            if not number or (not promo and rarity in JAPAN_SKIP_RARITIES):
                continue  # sealed products, code cards and lower rarities
            raw_market = pick_price(prices.get(product["productId"], {}), "Holofoil")
            card_number, _, total = number.partition("/")
            card_id = f"jp-{product['productId']}"
            catalog[card_id] = {
                "id": card_id,
                "name": re.sub(r"\s+-\s+\S*\d\S*$", "", product["name"]).strip(),
                "setName": set_name,
                "number": card_number.strip(),
                "printedTotal": total.strip(),
                "rarity": rarity or "Promo",
                "price": calculate_store_price(raw_market),
                "rawMarket": raw_market,
                "image": product.get("imageUrl", ""),
                "tcgUrl": product.get("url") or f"https://www.tcgplayer.com/product/{product['productId']}",
                "conditionPricing": True,
                "game": GAME_NAMES["Pokemon Japan"],
            }
            if tcgplayer_kind(data.get("Card Type")):
                catalog[card_id]["kind"] = tcgplayer_kind(data.get("Card Type"))
            added += 1
    print(f"Synced {added} Japanese cards")


def twin_code(lang, set_code):
    """The Japanese set code a Chinese / Korean set matches (Simplified Chinese codes end in C: CSV8C -> CSV8)."""
    return (re.sub(r"C$", "", set_code) if lang == "zh-cn" else set_code).upper()


def japanese_twins(codes):
    """{ (SET CODE, number without leading zeros): (English name, rarity, picture, set name) } for the Japanese
    cards on TCGplayer in the sets with these codes (upper case), by the code in the group's name
    ("SV8: Super Electric Breaker" -> SV8), for ASIAN_LANGUAGES. Codes shared by several groups (the starter
    sets' "sA: ...") are left out: their numbers clash."""
    base = f"https://tcgcsv.com/tcgplayer/{JAPAN_CATEGORY}"
    groups = get_json(f"{base}/groups", headers=TCGCSV_HEADERS).get("results", [])
    time.sleep(REQUEST_DELAY)
    by_code = {}
    for g in groups:
        code, sep, name = g["name"].partition(": ")
        if sep and " " not in code:
            by_code.setdefault(code.upper(), []).append((g, name))
    twins = {}
    for code, found in by_code.items():
        if len(found) != 1 or code not in codes:
            continue
        g, set_name = found[0]
        products = get_json(f"{base}/{g['groupId']}/products", headers=TCGCSV_HEADERS).get("results", [])
        time.sleep(0.5)
        for product in products:
            data = {e.get("name"): e.get("value") for e in product.get("extendedData", [])}
            number = (data.get("Number") or "").partition("/")[0].strip().lstrip("0")
            if not number:
                continue
            key = (code, number)
            name = re.sub(r"\s+-\s+\S*\d\S*$", "", product["name"]).strip()
            # Several products with one number (a stamped copy...): the plainest name
            if key not in twins or len(name) < len(twins[key][0]):
                rarity = (data.get("Rarity") or "").strip()
                twins[key] = (name, "" if rarity == "None" else rarity, product.get("imageUrl", ""), set_name)
    return twins


def asian_entry(lang, set_code, number, local_name, set_name, total, image, twins):
    """A prices.json entry for a Chinese or Korean card (see ASIAN_LANGUAGES); no price: "Ask staff"."""
    prefix, game, _ = ASIAN_LANGUAGES[lang]
    number = str(number).strip()
    card_id = re.sub(r"[^A-Za-z0-9.-]+", "-", f"{prefix}-{set_code}-{number}")
    twin = twins.get((twin_code(lang, set_code), number.lstrip("0")))
    entry = {
        "id": card_id,
        "name": twin[0] if twin else local_name,
        "setName": twin[3] if twin else set_name,
        "number": number,
        "printedTotal": str(total or ""),
        "rarity": twin[1] if twin else "",
        "price": None,
        "rawMarket": None,
        "image": (twin[2] if twin else "") or image,
        "game": game,
        "group": ASIAN_GROUP,
        "setCode": set_code,
        "localName": local_name,
        "localSetName": set_name,
    }
    return card_id, entry


def fetch_asian(catalog, previous):
    """Chinese and Korean cards (see ASIAN_LANGUAGES): TCGdex's lists, then the cards added in the app.
    previous: prices.json as it was, to keep last run's imported cards if TCGdex fails."""
    # (lang, set code, number, local name, set name, total, picture, added by) for each card
    cards = []
    kept = {}
    for lang in ASIAN_IMPORT:
        try:
            found = []
            for s in get_json(f"{TCGDEX_BASE}/{lang}/sets"):
                detail = get_json(f"{TCGDEX_BASE}/{lang}/sets/{requests.utils.quote(s['id'], safe='')}")
                time.sleep(0.3)
                total = (detail.get("cardCount") or {}).get("official") or ""
                for c in detail.get("cards") or []:
                    found.append((lang, detail["id"], c["localId"], c.get("name", ""), detail.get("name", ""), total,
                                  f"{c['image']}/low.webp" if c.get("image") else "", None))
            cards += found
        except Exception as e:  # TCGdex down: keep what the last run had
            prefix = ASIAN_LANGUAGES[lang][0] + "-"
            old = {k: v for k, v in previous.items() if v.get("group") == ASIAN_GROUP and k.startswith(prefix)
                   and not v.get("addedBy")}
            kept.update(old)
            print(f"  TCGdex {lang} failed ({e}); kept {len(old)} cards from the last run")
    if os.path.exists(ADDED_CARDS_FILE):
        with open(ADDED_CARDS_FILE, encoding="utf-8") as f:
            for c in json.load(f).get("cards", []):
                if c.get("removed") or c.get("lang") not in ASIAN_LANGUAGES or not c.get("set") or not c.get("number"):
                    continue
                cards.append((c["lang"], c["set"].strip(), c["number"], (c.get("name") or "").strip(),
                              (c.get("setName") or "").strip(), c.get("total", ""), "", c.get("by") or "staff"))
    twins = japanese_twins({twin_code(c[0], c[1]) for c in cards})
    catalog.update(kept)
    imported = added = 0
    for lang, set_code, number, local_name, set_name, total, image, added_by in cards:
        card_id, entry = asian_entry(lang, set_code, number, local_name, set_name, total, image, twins)
        if added_by:
            if card_id in catalog:
                continue  # TCGdex has it now
            if local_name:
                entry["name"] = local_name  # what staff typed wins over the twin's
            entry["addedBy"] = added_by
            added += 1
        else:
            imported += 1
        catalog[card_id] = entry
    print(f"Synced {imported} Chinese / Korean cards from TCGdex and {added} added in the app (no price: Ask staff)")


def product_line(row):
    """The row's card game as a TCGCSV_CATEGORIES key, e.g. 'Magic: The Gathering' -> 'Magic'."""
    line = (row.get("Product Line") or "Pokemon").strip()
    return PRODUCT_LINE_ALIASES.get(line, line)


def printing_kind(printing):
    """'reverse', '1st', 'foil' or 'base' for a printing name, TCGplayer's ("1st Edition Holofoil") or the card
    API's ("1stEditionHolofoil"). 1st Edition and Unlimited share one TCGplayer product but are priced
    (and sold) separately, so they're different entries, and so are Magic's and One Piece's Normal and Foil
    (tcg-<id> / tcg-<id>-foil) and Lorcana's Normal and Cold Foil (tcg-<id>-cold-foil); other printings count as
    the base card. The shop app's KMSInventory.printingKind matches."""
    p = (printing or "").strip().lower()
    if "reverse" in p:
        return "reverse"
    if "1st" in p:
        return "1st"
    return "foil" if p in ("foil", "cold foil") else "base"


def entry_product_key(card_id, entry):
    """(TCGplayer product ID, 'base' / 'reverse' / '1st' / 'foil') for a prices.json entry, from its ID's suffix
    (-reverse; -1st-edition... for 1st Edition entries added from the stock list or the artists' cards; -foil for
    Magic foils), or firstEdition on an artist's card whose only priced printing is 1st Edition (it keeps its plain ID)."""
    match = re.search(r"/product/(\d+)", entry.get("tcgUrl", ""))
    if not match:
        return None
    if card_id.endswith("-reverse"):
        return match.group(1), "reverse"
    if "-1st-edition" in card_id or entry.get("firstEdition"):
        return match.group(1), "1st"
    if entry.get("holoPartner"):
        return match.group(1), "partner"  # holo_partner's: never stands in for another step's card
    return match.group(1), "foil" if card_id.endswith("-foil") else "base"


def holo_partner(pid, variants, others):
    """A card TCGplayer prices both holo and non-holo that another step lists once (owner's request: both versions,
    e.g. Prize Pack cards, McDonald's 25th Anniversary): the version that step left out, as (kind, ID, market price,
    label), else None. others: that step's regular entries for the product. Which version it has is told by its name
    ("(Holo)" / "(Non-Holo)") or else by its price (the closer of the two). The entry made from it is marked
    holoPartner (kind "partner" in entry_product_key), so other steps don't take it for their own card."""
    if variants.get("Holofoil") is None or variants.get("Normal") is None or len(others) != 1:
        return None
    name, raw = others[0].get("name") or "", others[0].get("rawMarket")
    if "(Non-Holo)" in name:
        has_holo = False
    elif "(Holo)" in name:
        has_holo = True
    elif raw is not None:
        has_holo = abs(raw - variants["Holofoil"]) <= abs(raw - variants["Normal"])
    else:
        return None
    if has_holo:
        return ("partner", f"tcg-{pid}-non-holo", variants["Normal"], " (Non-Holo)")
    return ("partner", f"tcg-{pid}-holo", variants["Holofoil"], " (Holo)")


def regular_entries(existing, skip_group):
    """Other steps' regular (not reverse / 1st Edition / sealed) entries by TCGplayer product ID, for holo_partner.
    Entries of skip_group (the calling step's own) and holo_partner's own are left out."""
    by_pid = {}
    for card_id, entry in existing.items():
        key = entry_product_key(card_id, entry)
        if key and key[1] == "base" and not entry.get("sealed") and entry.get("group") != skip_group:
            by_pid.setdefault(key[0], []).append(entry)
    return by_pid


def pick_price(variants, printing):
    """Market price for the stocked printing, e.g. 'Holofoil' -> 'Unlimited Holofoil' for vintage cards."""
    if variants.get(printing) is not None:
        return variants[printing]
    wanted = (printing or "").lower()
    close = [name for name in variants if wanted and wanted in name.lower() and variants[name] is not None]
    if close:
        # Prefer the regular printing over 1st Edition unless 1st Edition was asked for
        close.sort(key=lambda name: ("1st" in name.lower()) != ("1st" in wanted))
        return variants[close[0]]
    for name in ["Holofoil", "Normal", "Unlimited Holofoil", "Unlimited", "Reverse Holofoil", "Foil", "1st Edition", "Limited"]:
        if variants.get(name) is not None:
            return variants[name]
    return next((v for v in variants.values() if v is not None), None)


def fetch_stock(catalog, stock, existing):
    """Adds stocked cards that no existing entry covers, priced from TCGplayer's data."""
    covered = set()
    for card_id, entry in existing.items():
        key = entry_product_key(card_id, entry)
        if key:
            covered.add(key)
    todo = [row for row in stock if (row["Product ID"], printing_kind(row["Printing"])) not in covered]
    print(f"Fetching live prices for {len(todo)} stocked cards not already in the database...")
    if not todo:
        return

    # Only look up the games that are actually stocked
    groups = {}
    group_ids = {}
    needed = {product_line(row) for row in todo}
    for line, category in TCGCSV_CATEGORIES.items():
        if line not in needed:
            continue
        for g in get_json(f"https://tcgcsv.com/tcgplayer/{category}/groups", headers=TCGCSV_HEADERS).get("results", []):
            groups[(line, g["name"])] = (category, g["groupId"], g["name"])
            group_ids[(line, str(g["groupId"]))] = (category, g["groupId"], g["name"])
        time.sleep(REQUEST_DELAY)
    for line in needed - set(TCGCSV_CATEGORIES):
        print(f"  Skipping {line} cards: not a supported card game")

    def find_group(line, set_name, group_id=""):
        # Rows from a TCGCSV file (the shop app's Add Cards) carry the set's group ID instead of its name
        if group_id:
            return group_ids.get((line, group_id))
        if (line, set_name) in groups:
            return groups[(line, set_name)]
        # e.g. "Power Keepers" is listed as "EX Power Keepers"
        matches = [g for (l, name), g in groups.items() if l == line and name.endswith(" " + set_name)]
        return matches[0] if len(matches) == 1 else None

    by_group = {}
    for row in todo:
        line = product_line(row)
        if line not in TCGCSV_CATEGORIES:
            continue
        group = find_group(line, row["Set Name"], (row.get("Group ID") or "").strip())
        if not group:
            print(f"  Skipped {row['Product Name']}: no TCGplayer {line} set named {row['Set Name'] or row.get('Group ID')}")
            continue
        by_group.setdefault((group, line), []).append(row)

    added = 0
    for ((category, group_id, group_name), line), rows in by_group.items():
        prices = {}
        for p in get_json(f"https://tcgcsv.com/tcgplayer/{category}/{group_id}/prices", headers=TCGCSV_HEADERS).get("results", []):
            prices.setdefault(str(p["productId"]), {})[p.get("subTypeName")] = p.get("marketPrice")
        time.sleep(REQUEST_DELAY)
        kinds = {}  # Pokémon cards' kind (Supporter, Item...) from TCGplayer's product details
        if line.startswith("Pokemon"):
            for product in get_json(f"https://tcgcsv.com/tcgplayer/{category}/{group_id}/products", headers=TCGCSV_HEADERS).get("results", []):
                kinds[str(product["productId"])] = tcgplayer_kind(get_extended(product, "Card Type"))
            time.sleep(REQUEST_DELAY)

        for row in rows:
            pid = row["Product ID"]
            printing = row["Printing"] or ""
            kind = printing_kind(printing)
            if kind == "reverse":
                suffix, label = "-reverse", " (Reverse Holo)"
            elif printing in ("Holofoil", "Normal", ""):
                suffix, label = "", ""
            else:
                suffix = "-" + slugify(printing)
                if "1st" in printing:
                    label = " (1st Edition)"
                elif "foil" in printing.lower():
                    label = " (Foil)"
                else:
                    label = ""
            number, _, total = (row.get("Number") or "").partition("/")
            raw_market = pick_price(prices.get(pid, {}), printing)
            card_id = f"tcg-{pid}{suffix}"
            catalog[card_id] = {
                "id": card_id,
                "name": re.sub(r"\s+-\s+\S*\d\S*$", "", row["Product Name"]).strip() + label,
                # Pokémon set names start with a set code ("SV07: Stellar Crown"); other games keep the full name
                "setName": group_name.split(": ", 1)[-1] if line.startswith("Pokemon") else group_name,
                "number": number.strip() or "???",
                "printedTotal": total.strip(),
                "rarity": row.get("Rarity") or "Single",
                "price": calculate_store_price(raw_market),
                "rawMarket": raw_market,
                "image": row.get("Photo URL") or "",
                "tcgUrl": f"https://www.tcgplayer.com/product/{pid}",
                "conditionPricing": True,
                "game": GAME_NAMES.get(line, line),
            }
            if kinds.get(pid):
                catalog[card_id]["kind"] = kinds[pid]
            added += 1
    print(f"Synced {added} stocked cards from {len(by_group)} sets")


def mark_stocked(catalog, stock):
    """Every stocked card gets the condition picker, whichever part added it. Matched loosely (reverse holo or
    not): a stocked 1st Edition also turns it on for the Unlimited printing and the other way round, as it
    always has, so no card the shop sells loses its condition prices."""
    def loose(key):
        return key and (key[0], "reverse" if key[1] == "reverse" else "base")
    stocked = {loose((row["Product ID"], printing_kind(row["Printing"]))) for row in stock}
    marked = 0
    for card_id, entry in catalog.items():
        if entry.get("sealed") or entry.get("price") is None:
            continue  # sealed products have no conditions; nor do cards without a price yet (Ask staff)
        if loose(entry_product_key(card_id, entry)) in stocked and not entry.get("conditionPricing"):
            entry["conditionPricing"] = True
            marked += 1
    if marked:
        print(f"Turned on condition pricing for {marked} stocked cards")


def double_rare_ex(entry):
    """A regular modern ex card: Double Rare "... ex" (lowercase ex), not overnumbered, promo, Prize Pack or
    stamped. Must match skipAlert in the shop app's lib/price-history.js (doubleRareEx in index.html)."""
    name = entry.get("name") or ""
    if not re.search(r"\bex\b", name) or entry.get("overnumbered"):
        return False
    if re.search(r"promo|prize pack|miscellaneous", entry.get("setName") or "", re.I) or re.search(r"stamp", name, re.I):
        return False
    return bool(re.match(r"^double rare( reverse holo)?$", str(entry.get("rarity") or "").strip(), re.I))


def mark_priced(catalog, previous):
    """Every single card over CONDITION_PICKER_MIN gets the condition picker (not regular Double Rare ex), and a
    card that had it in the last run keeps it (entries are rebuilt each run, so the flag is carried over)."""
    marked = kept = 0
    for card_id, entry in catalog.items():
        if entry.get("conditionPricing") or entry.get("sealed") or entry.get("bulk") or entry.get("price") is None:
            continue
        if (previous.get(card_id) or {}).get("conditionPricing"):
            entry["conditionPricing"] = True
            kept += 1
        elif (entry.get("rawMarket") or 0) > CONDITION_PICKER_MIN and not double_rare_ex(entry):
            entry["conditionPricing"] = True
            marked += 1
    print(f"Condition pricing: turned on for {marked} cards over ${CONDITION_PICKER_MIN}, kept on {kept} from the last run")


def mark_standard(catalog, previous):
    """Card kind, regulation mark and Standard format legality (the stock lists' filters, owner's request).
    Every run asks TCGdex for the cards legal in Standard now, so a rotation needs no change here. An
    English Pokémon entry is "std" when it's one of those printings (by TCGplayer product, the API's ID or set +
    number), when its regulation mark is one those cards have, or when it's a Basic Energy (always legal).
    Japanese and other languages' cards are never marked (Standard is played with English cards here).
    kind / mark are carried over from the last run for entries rebuilt without them."""
    for card_id, entry in catalog.items():
        old = previous.get(card_id) or {}
        for field in ("kind", "mark"):
            if field not in entry and old.get(field):
                entry[field] = old[field]
    try:
        legal = cards().standard_legal()
    except RuntimeError as e:
        kept = 0
        for card_id, entry in catalog.items():
            if (previous.get(card_id) or {}).get("std"):
                entry["std"] = True
                kept += 1
        print(f"Standard legality: couldn't load the legal cards ({e}); kept {kept} from the last run")
        return
    reprints = standard_reprints(legal)
    by_product, by_id, by_number, marks = {}, {}, {}, set()
    for card in legal + reprints:
        if card.get("regulationMark") and api_kind(card) != "Basic Energy":  # Basic Energy of any mark is legal
            marks.add(card["regulationMark"])
        match = re.search(r"/product/(\d+)", card.get("tcgplayer", {}).get("url", ""))
        if match:
            by_product[match.group(1)] = card
        by_id[card["id"].lower()] = card
        by_number[(card.get("set", {}).get("name", "").lower(), str(card.get("number", "")).lstrip("0").lower())] = card
    count = 0
    for card_id, entry in catalog.items():
        entry.pop("std", None)
        if entry.get("game") not in (None, GAME_NAMES["Pokemon"]) or entry.get("sealed") or entry.get("bulk"):
            continue
        match = re.search(r"/product/(\d+)", entry.get("tcgUrl", ""))
        card = by_product.get(match.group(1)) if match else None
        base = card_id.lower()
        while not card and base:  # svp-161-staff -> svp-161, sv8-12-reverse -> sv8-12
            card = by_id.get(base)
            base = base.rpartition("-")[0]
        card = card or by_number.get(((entry.get("setName") or "").lower(), str(entry.get("number") or "").lstrip("0").lower()))
        if card:
            if not entry.get("mark") and card.get("regulationMark"):
                entry["mark"] = card["regulationMark"]
            if not entry.get("kind") and api_kind(card):
                entry["kind"] = api_kind(card)
        if card or entry.get("mark") in marks or entry.get("kind") == "Basic Energy":
            entry["std"] = True
            count += 1
    print(f"Standard legality: {len(legal)} legal printings (TCGdex) and {len(reprints)} older printings "
          f"of reprinted cards (marks {', '.join(sorted(marks))}); {count} entries marked Standard legal")


# Older printings of reprinted cards (owner's request): Boss's Orders from Paldea Evolved is legal while the
# Mega Evolution reprint is. A printing counts only when the card is functionally the same as a legal one:
# same name, and the same text everywhere it matters (owner's rule: same attack names aren't enough), compared
# after evening out wording-free differences (case, spacing, accents, curly quotes). For Pokémon that's
# stage / ex-type, HP, type, Abilities, attacks (cost, damage, text), rules, weakness, resistance and retreat;
# for Trainers and Energy their rules text. So Sword & Shield's Boss's Orders ("Switch 1 of your opponent's
# Benched Pokémon with their Active Pokémon.") doesn't count: its wording differs from the legal one's.
# The list is worked out only when the Standard-legal sets change (a new set comes out, or a rotation; owner's
# rule), and kept in standard_reprints.json in between. New promos in a promo set already listed don't count.
# Both sides' text is TCGdex's.
REPRINTS_FILE = "standard_reprints.json"


def card_text_key(card):
    def norm(value):
        text = str(value or "").lower().replace("é", "e").replace("’", "'").replace("‘", "'")
        text = text.replace("“", '"').replace("”", '"').replace("—", "-").replace("–", "-")
        return re.sub(r"\s+", " ", text).strip().rstrip(".")
    key = [norm(card.get("name")), norm(card.get("supertype"))]
    key.append(sorted(norm(s) for s in card.get("subtypes") or []))
    key.append([norm(r) for r in card.get("rules") or []])
    if (card.get("supertype") or "").lower().startswith("pok"):
        key.append(norm(card.get("hp")))
        key.append(sorted(norm(t) for t in card.get("types") or []))
        key.append([[norm(a.get("type")), norm(a.get("name")), norm(a.get("text"))] for a in card.get("abilities") or []])
        key.append([[[norm(c) for c in a.get("cost") or []], norm(a.get("name")), norm(a.get("damage")),
                     norm(a.get("text"))] for a in card.get("attacks") or []])
        key.append(sorted([norm(w.get("type")), norm(w.get("value"))] for w in card.get("weaknesses") or []))
        key.append(sorted([norm(w.get("type")), norm(w.get("value"))] for w in card.get("resistances") or []))
        key.append(len(card.get("retreatCost") or []))
    return json.dumps(key, ensure_ascii=False)


def standard_reprints(legal):
    """The older, not-legal printings that are functionally the same as a Standard-legal card."""
    legal_sets = sorted({c.get("set", {}).get("id", "") for c in legal})
    try:
        with open(REPRINTS_FILE, encoding="utf-8") as f:
            saved = json.load(f)
        if saved.get("legalSets") == legal_sets:
            print(f"Standard reprints: {len(saved['cards'])} from {REPRINTS_FILE}")
            return saved["cards"]
    except (OSError, ValueError, KeyError):
        saved = None
    try:
        legal_text = [t for t in (cards().with_text(c) for c in legal) if t]
        keys = {card_text_key(c) for c in legal_text}
        names = sorted({c["name"] for c in legal_text if api_kind(c) != "Basic Energy"})
        # A Trainer or Energy TCGdex has no text for (Shining Legends' Switch) can't be compared: it stays a
        # reprint if the last check found it one
        before = {c.get("id") for c in (saved or {}).get("cards", [])}
        found, checked = [], 0
        for older in cards().cards_named(names, legal=False):
            card = cards().with_text(older)
            if card:
                checked += 1
                no_text = not (card.get("supertype") or "").lower().startswith("pok") and not card.get("rules")
                if card_text_key(card) in keys or (no_text and card.get("id") in before):
                    found.append({k: card[k] for k in ("id", "name", "number", "set", "tcgplayer", "supertype",
                                                      "subtypes") if k in card})
    except RuntimeError as e:
        kept = (saved or {}).get("cards", [])
        print(f"Standard reprints: couldn't check ({e}); kept {len(kept)} from the last run")
        return kept
    with open(REPRINTS_FILE, "w", encoding="utf-8") as f:
        json.dump({"updatedAt": datetime.now(timezone.utc).isoformat(), "legalSets": legal_sets, "cards": found},
                  f, separators=(",", ":"))
    print(f"Standard reprints: {len(found)} of {checked} older printings with a legal card's name are the same card")
    return found


def add_bulk_tags(catalog):
    for tag in BULK_TAGS:
        label = f"${tag['price']:.2f}"
        catalog[tag["id"]] = {
            "id": tag["id"],
            "name": f"{label} Bulk Card",
            "setName": "Bulk Bin",
            "number": "",
            "printedTotal": "",
            "rarity": "Bulk",
            "price": tag["price"],  # fixed price: no $1 store minimum
            "rawMarket": None,
            "image": "",
            "tcgUrl": "",
            "bulk": True,
        }


def update_history(catalog):
    """Records today's market price for every card in price_history.json:
    { "dates": [...], "prices": { cardId: [price per date, null if unknown] } }"""
    try:
        with open(HISTORY_FILE, encoding="utf-8") as f:
            history = json.load(f)
    except (OSError, ValueError):
        history = {"dates": [], "prices": {}}

    dates = history.get("dates", [])
    prices = history.get("prices", {})
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if not dates or dates[-1] != today:
        dates.append(today)
    count = len(dates)

    for card_id, entry in catalog.items():
        series = prices.get(card_id, [])
        series = series + [None] * (count - len(series))
        if entry.get("rawMarket") is not None:
            series[-1] = round(float(entry["rawMarket"]), 2)
        prices[card_id] = series

    # Keep the last HISTORY_DAYS days, and only cards that still exist
    keep = max(0, count - HISTORY_DAYS)
    history = {
        "dates": dates[keep:],
        "prices": {k: v[keep:] for k, v in prices.items() if k in catalog and any(p is not None for p in v[keep:])},
    }
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(history, f, separators=(",", ":"))
    print(f"Price history: {len(history['dates'])} day(s) for {len(history['prices'])} cards")


def pick_condition_prices(card, entry, card_id):
    """{ 'LP': 41.5, ... } from a JustTCG card for a prices.json entry: the printing that
    matches (reverse holo or not, 1st Edition or not) with the Near Mint price closest to ours, in the
    card's language (Japanese for jp- cards, else English; JustTCG labels English listings "English").
    1st Edition and Unlimited are one TCGplayer product with very different prices: a 1st Edition card
    with no Near Mint listing used to get the Unlimited printing's prices (Shining Celebi 1st Edition,
    $1,801, priced LP $359), so a 1st Edition card only takes 1st Edition printings, and other cards
    skip them (unless the product has nothing else)."""
    want_reverse = card_id.endswith("-reverse")
    want_first = "-1st-edition" in card_id or bool(entry.get("firstEdition"))
    want_foil = card_id.endswith("-foil")  # Magic / One Piece Foil, Lorcana Cold Foil: never the Normal's prices
    want_language = "japanese" if card_id.startswith("jp-") else "english"
    printings = {}
    for v in card.get("variants", []):
        if (v.get("language") or "english").lower() != want_language:
            continue
        if ("reverse" in (v.get("printing") or "").lower()) != want_reverse:
            continue
        if (printing_kind(v.get("printing")) == "foil") != want_foil:
            continue
        printings.setdefault(v.get("printing"), []).append(v)
    first = {p: vs for p, vs in printings.items() if "1st edition" in (p or "").lower()}
    if want_first:
        printings = first
    elif len(first) < len(printings):
        printings = {p: vs for p, vs in printings.items() if p not in first}
    best, best_gap = None, None
    for variants in printings.values():
        nm = next((v.get("price") for v in variants if v.get("condition") == "Near Mint" and v.get("price") is not None), None)
        gap = abs(nm - entry["rawMarket"]) if nm is not None else float("inf")
        if best is None or gap < best_gap:
            best, best_gap = variants, gap
    prices = {}
    for v in best or []:
        code = JUSTTCG_CONDITIONS.get(v.get("condition"))
        if code and v.get("price") is not None:
            prices[code] = {"price": round(float(v["price"]), 2), "updated": v.get("lastUpdated")}
    return prices


def clean_condition_prices(raw, near_mint, counts):
    """Usable prices ({ 'LP': 41.5, ... }) from one card's raw prices ({ 'LP': {price, updated} }),
    leaving out inconclusive ones (see CONDITION_STALE_DAYS / CONDITION_ORDER_SLACK). counts
    collects how many were 'capped', 'stale' and 'outOfOrder'."""
    now = time.time()
    clean = {}
    better = near_mint
    for code in CONDITION_ORDER:
        item = raw.get(code)
        if not item or item.get("price") is None:
            continue
        price = item["price"]
        updated = item.get("updated")
        if updated and now - updated > CONDITION_STALE_DAYS * 86400:
            counts["stale"] += 1
            continue
        if better is not None and price > better:
            if price > better * (1 + CONDITION_ORDER_SLACK):
                counts["outOfOrder"] += 1
                continue
            counts["capped"] += 1
            price = better
        clean[code] = round(price, 2)
        better = price
    return clean


def write_condition_prices(data, catalog):
    """Re-applies the inconclusive-price rules to data["raw"] and saves the file."""
    counts = {"capped": 0, "stale": 0, "outOfOrder": 0}
    prices = {}
    for card_id, raw in data.get("raw", {}).items():
        entry = catalog.get(card_id)
        if not entry:
            continue
        clean = clean_condition_prices(raw, entry.get("rawMarket"), counts)
        if clean:
            prices[card_id] = clean
    data["prices"] = prices
    data["cleaned"] = counts
    # Which plan fetched them: KMS Collection's data build stops learning from this file once it's a paid plan's
    data["plan"] = JUSTTCG_PLAN
    with open(CONDITION_MARKET_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    save_private_market()
    print(f"Condition prices: {len(prices)} cards usable ({counts['capped']} capped at a better condition, "
          f"{counts['outOfOrder']} out of order and {counts['stale']} stale left for staff)")
    write_condition_ratios(prices, catalog, data.get("fetchedAt"))


def condition_ratio_parts(entry):
    """(band, era, rarity group) of a card for the learned shares. Must match conditionShare in index.html."""
    nm = entry.get("rawMarket")
    band = sum(1 for b in CONDITION_RATIO_BANDS if nm >= b)
    era = "modern" if entry.get("mark") else "older"
    r = re.sub(r"\s*reverse holo$", "", str(entry.get("rarity") or "").lower()).strip()
    if "promo" in r:
        rarity = "promo"
    elif not r or r in ("common", "uncommon", "c", "u", "land", "token", "short print"):
        rarity = "common"
    elif r in ("rare", "holo rare", "rare holo", "r", "super rare"):
        rarity = "rare"
    else:
        rarity = "high"
    return [str(band), era, rarity]


def condition_ratio_keys(parts):
    return ["|".join(p if use[i] else "*" for i, p in enumerate(parts)) for use in CONDITION_RATIO_LOOKUP]


def condition_ratio_samples(prices, catalog):
    """[(card id, NM price, parts, { code: share })] for every card with a NM market price and condition prices."""
    out = []
    for card_id, cond in prices.items():
        entry = catalog.get(card_id) or {}
        nm = entry.get("rawMarket")
        if entry.get("sealed") or not isinstance(nm, (int, float)) or nm <= 0:
            continue
        shares = {}
        for code in JUSTTCG_CONDITIONS.values():
            v = cond.get(code)
            # Far above NM is a stale or mismatched entry, near zero a typo
            if isinstance(v, (int, float)) and v > 0 and 0.01 <= v / nm <= 1.25:
                shares[code] = min(1.0, v / nm)
        if shares:
            out.append((card_id, nm, condition_ratio_parts(entry), shares))
    return out


def robust_median(values):
    """The median after dropping values outside 1.5 IQR of the quartiles (with 8 or more)."""
    x = sorted(values)
    if len(x) >= 8:
        def q(p):
            i = (len(x) - 1) * p
            lo = int(i)
            return x[lo] + (x[min(lo + 1, len(x) - 1)] - x[lo]) * (i - lo)
        q1, q3 = q(0.25), q(0.75)
        kept = [v for v in x if q1 - 1.5 * (q3 - q1) <= v <= q3 + 1.5 * (q3 - q1)]
        x = kept or x
    return statistics.median(x)


def learn_condition_ratios(samples):
    groups = {}
    for _, _, parts, shares in samples:
        for key in condition_ratio_keys(parts):
            g = groups.setdefault(key, {})
            for code, share in shares.items():
                g.setdefault(code, []).append(share)
    table = {}
    for key in sorted(groups):
        row = {code: [round(robust_median(v), 3), len(v)] for code, v in groups[key].items()
               if len(v) >= CONDITION_RATIO_MIN}
        if row:
            table[key] = row
    return table


def condition_ratio_lookup(table, parts, code):
    for key in condition_ratio_keys(parts):
        if code in table.get(key, {}):
            return table[key][code][0]
    return None


def write_condition_ratios(prices, catalog, fetched_at):
    """condition_ratios.json on a paid plan; removed otherwise (see CONDITION_RATIOS_FILE). Prints how far the learned
    shares and the flat percents are off on a fifth of the cards held out (median and mean, as a share of the price)."""
    if JUSTTCG_PLAN == "free":
        if os.path.exists(CONDITION_RATIOS_FILE):
            os.remove(CONDITION_RATIOS_FILE)
            print("Condition shares: removed (JustTCG's free plan doesn't allow derived prices)")
        return
    samples = condition_ratio_samples(prices, catalog)
    flat = {"LP": 0.85, "MP": 0.70, "HP": 0.50, "DMG": 0.30}  # the page's CONDITIONS percents
    held = lambda card_id: zlib.crc32(card_id.encode("utf-8")) % 5 == 0
    train = learn_condition_ratios([s for s in samples if not held(s[0])])
    check = {}
    for code in flat:
        learned_err, flat_err = [], []
        for card_id, nm, parts, shares in samples:
            if not held(card_id) or code not in shares:
                continue
            real = shares[code] * nm
            share = condition_ratio_lookup(train, parts, code)
            learned_err.append(abs(nm * (share if share is not None else flat[code]) - real) / real)
            flat_err.append(abs(nm * flat[code] - real) / real)
        if learned_err:
            check[code] = {"cards": len(learned_err),
                           "learned": round(statistics.median(learned_err) * 100, 1),
                           "flat": round(statistics.median(flat_err) * 100, 1)}
    # A condition whose learned shares don't beat its flat percent on the held-out cards keeps the flat percent
    table = {}
    for key, row in learn_condition_ratios(samples).items():
        row = {code: v for code, v in row.items() if code in check and check[code]["learned"] < check[code]["flat"]}
        if row:
            table[key] = row
    out = {"builtAt": datetime.now(timezone.utc).isoformat(), "fetchedAt": fetched_at, "samples": len(samples),
           "min": CONDITION_RATIO_MIN, "bands": CONDITION_RATIO_BANDS, "lookup": CONDITION_RATIO_LOOKUP,
           "table": table, "check": check}
    with open(CONDITION_RATIOS_FILE, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
    print(f"Condition shares: {len(out['table'])} groups from {len(samples)} cards; median miss learned vs flat: " +
          ", ".join(f"{k} {v['learned']}% vs {v['flat']}%" for k, v in check.items()))


def private_market_store():
    """(boto3 client, bucket) for the private copy of condition_market.json (JUSTTCG_PRIVATE), or None without the
    R2_PRIVATE_* secrets or boto3."""
    names = ("R2_ACCOUNT_ID", "R2_PRIVATE_ACCESS_KEY_ID", "R2_PRIVATE_SECRET_ACCESS_KEY", "R2_PRIVATE_BUCKET")
    if not all(os.environ.get(name) for name in names):
        return None
    try:
        import boto3
        from botocore.config import Config
    except ImportError:
        print("Condition prices: boto3 isn't installed, so the private copy can't be read or saved")
        return None
    s3 = boto3.client(
        "s3",
        endpoint_url=f"https://{os.environ['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com",
        aws_access_key_id=os.environ["R2_PRIVATE_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["R2_PRIVATE_SECRET_ACCESS_KEY"],
        region_name="auto",
        # R2 doesn't take the checksums newer boto3 adds to every upload by default (as in publish_r2.py)
        config=Config(retries={"max_attempts": 5, "mode": "standard"},
                      request_checksum_calculation="when_required", response_checksum_validation="when_required"),
    )
    return s3, os.environ["R2_PRIVATE_BUCKET"]


def load_private_market():
    """JUSTTCG_PRIVATE: puts the private copy in place of the local condition_market.json. True when it can be used
    (also when the bucket has none yet and the local file, the last public one, is kept); False when it couldn't be
    read, so the JustTCG step is skipped: a failed read never costs a new fetch or overwrites the saved prices."""
    store = private_market_store()
    if not store:
        print("Condition prices: JUSTTCG_PRIVATE is on but the R2_PRIVATE_* secrets (or boto3) aren't there: skipped")
        return False
    s3, bucket = store
    try:
        s3.download_file(bucket, PRIVATE_MARKET_KEY, CONDITION_MARKET_FILE)
        print("Condition prices: read the private copy")
        return True
    except Exception as e:
        code = str(getattr(e, "response", {}).get("Error", {}).get("Code", ""))
        if code in ("404", "NoSuchKey", "NotFound"):
            print("Condition prices: no private copy yet: starting from " +
                  ("the local file" if os.path.exists(CONDITION_MARKET_FILE) else "nothing"))
            return True
        print(f"Condition prices: couldn't read the private copy ({type(e).__name__}: {str(e)[:200]}): skipped")
        return False


def save_private_market():
    """Saves condition_market.json to the private bucket when its secrets are there (with JUSTTCG_PRIVATE, the only
    copy kept; without it, a copy so the bucket is ready before the switch is turned on). Never stops the run."""
    store = private_market_store()
    if not store:
        return
    s3, bucket = store
    try:
        s3.upload_file(CONDITION_MARKET_FILE, bucket, PRIVATE_MARKET_KEY,
                       ExtraArgs={"ContentType": "application/json", "CacheControl": "private, no-store"})
        print(f"Condition prices: saved the private copy ({bucket})")
    except Exception as e:
        print(f"Condition prices: couldn't save the private copy ({type(e).__name__}: {str(e)[:200]})"
              + (": the next part 5 run fetches again" if JUSTTCG_PRIVATE else ""))


def update_condition_market(catalog, stock=()):
    """Refreshes condition_market.json from JustTCG. Never stops the price update: on any
    problem the old file is kept. Cards in a shop's stock come first at any price, then the most expensive
    of the stock list's cards (matched loosely, as in mark_stocked) and those over CONDITION_MARKET_MIN:
    since every card over CONDITION_PICKER_MIN has conditions, far more than CONDITION_MARKET_MAX_PRODUCTS
    are over it."""
    def loose(key):
        return key and (key[0], "reverse" if key[1] == "reverse" else "base")
    stocked = {loose((row["Product ID"], printing_kind(row["Printing"]))) for row in stock}
    key = os.environ.get("JUSTTCG_API_KEY")
    if not key:
        print("Condition prices: no JUSTTCG_API_KEY, skipped")
        return
    if JUSTTCG_PRIVATE and not load_private_market():
        return
    print(f"Condition prices: JustTCG {JUSTTCG_PLAN} plan; {'private' if JUSTTCG_PRIVATE else 'public'} file")
    try:
        with open(CONDITION_MARKET_FILE, encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        old = {"prices": {}}
    if "raw" not in old:
        # Files from before "raw" was kept: their prices were the raw ones (no report dates)
        old["raw"] = {card_id: {code: {"price": p} for code, p in found.items()}
                      for card_id, found in old.get("prices", {}).items()}
    # an empty result doesn't count; nor does a file picked the old way (CONDITION_MARKET_VERSION)
    if old.get("fetchedAt") and old.get("raw") and old.get("version", 1) >= CONDITION_MARKET_VERSION:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(old["fetchedAt"])
        if age.total_seconds() < CONDITION_MARKET_EVERY_HOURS * 3600:
            print(f"Condition prices: fetched {age.total_seconds() / 3600:.1f} hours ago, not fetching; re-checking saved prices")
            write_condition_prices(old, catalog)
            return

    # Cards on a shop's shelf now (the app's shop_stock_<shop>.json files) come first at any price (KMS's and GG's
    # ahead of vendor shops', so a vendor listing every card can't push theirs out), then stock-list and expensive
    # cards by price, so the most expensive keep their data
    on_shelf = set()
    own_shelf = set()
    for path in glob.glob("shop_stock*.json"):
        ids = shop_stock_cards(path)
        on_shelf.update(ids)
        if os.path.basename(path) in OWN_SHOP_STOCK_FILES:
            own_shelf.update(ids)
    wanted = {}  # TCGplayer product ID -> [(card ID, entry)]
    candidates = []
    for card_id, entry in catalog.items():
        if not (entry.get("conditionPricing") or entry.get("overnumbered")) or entry.get("sealed"):
            continue
        market = entry.get("rawMarket") or 0
        product = entry_product_key(card_id, entry)
        if not product or market <= 0:
            continue
        shelf = card_id in on_shelf
        if shelf or market > CONDITION_MARKET_MIN or loose(product) in stocked:
            candidates.append((card_id not in own_shelf, not shelf, -market, card_id, entry, product[0]))
    candidates.sort(key=lambda c: c[:4])
    cards = []
    for _, _, _, card_id, entry, pid in candidates:
        if pid not in wanted and len(wanted) >= CONDITION_MARKET_MAX_PRODUCTS:
            continue
        wanted.setdefault(pid, []).append((card_id, entry))
        cards.append(card_id)
    shelf_cards = sum(1 for card_id in cards if card_id in on_shelf)

    ids = list(wanted)
    print(f"Condition prices: looking up {len(cards)} cards ({shelf_cards} in a shop's stock, the rest by price; "
          f"{len(ids)} TCGplayer products)...")
    prices = {}
    # What came back, saved in the file so problems can be seen without the Actions log
    stats = {"cards": len(cards), "products": len(ids), "requests": 0, "returned": 0, "matched": 0, "sample": None}
    problem = None
    try:
        for start in range(0, len(ids), JUSTTCG_BATCH):
            batch = ids[start:start + JUSTTCG_BATCH]
            resp = requests.post(JUSTTCG_URL, json=[{"tcgplayerId": pid} for pid in batch],
                                 headers={"x-api-key": key}, timeout=60)
            stats["requests"] += 1
            if resp.status_code != 200:
                raise RuntimeError(f"JustTCG HTTP {resp.status_code}: {resp.text[:300]}")
            body = resp.json()
            data = body.get("data") or []
            stats["returned"] += len(data)
            if stats["sample"] is None:
                first = data[0] if data else {}
                stats["sample"] = {
                    "responseKeys": sorted(body.keys()),
                    "error": body.get("error") or body.get("errors") or body.get("message"),
                    "cardKeys": sorted(first.keys()),
                    "tcgplayerId": first.get("tcgplayerId"),
                    "asked": batch[:3],
                    "variants": [{k: v.get(k) for k in ("printing", "condition", "price", "language", "priceStatus")}
                                 for v in (first.get("variants") or [])[:8]],
                }
            for card in data:
                for card_id, entry in wanted.get(str(card.get("tcgplayerId")), []):
                    found = pick_condition_prices(card, entry, card_id)
                    if found:
                        prices[card_id] = found
            remaining = (body.get("_metadata") or {}).get("apiRequestsRemaining")
            stats["requestsRemaining"] = remaining
            if remaining is not None and remaining < 5:
                print(f"  JustTCG has {remaining} requests left this period, stopping early")
                break
            time.sleep(JUSTTCG_DELAY)
    except (requests.RequestException, RuntimeError, ValueError) as e:
        problem = str(e)
    stats["matched"] = len(prices)
    print(f"Condition prices: {json.dumps(stats)}")

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if problem or not prices:
        # Keep the old prices and fetch time, so the next run tries again
        old.update({"lastAttempt": now, "lastProblem": problem or "no prices matched", "lastStats": stats})
        print(f"Condition prices: kept the old prices ({problem or 'no prices matched'})")
        write_condition_prices(old, catalog)
        return

    write_condition_prices({
        "fetchedAt": now,
        "version": CONDITION_MARKET_VERSION,
        "source": "JustTCG: TCGplayer market price by condition",
        "lastStats": stats,
        "raw": prices,
    }, catalog)


# KMS's and GG's own stock lists (every other shop_stock_*.json is a vendor shop's)
OWN_SHOP_STOCK_FILES = ("shop_stock.json", "shop_stock_kms.json", "shop_stock_gg.json")


def shop_stock_cards(path):
    """The card IDs in a shop's stock list (shop_stock*.json, written by the shop app). Vendor shops save their own
    file, so a broken or hostile one (bad JSON, the wrong shape, brackets nested thousands deep) is skipped with a
    note naming it, never allowed to stop the price update for every shop."""
    try:
        with open(path, encoding="utf-8") as f:
            cards = json.load(f).get("cards")
        if cards is None:
            return set()
        if not isinstance(cards, dict):
            raise ValueError("'cards' isn't a list of card IDs")
        return {str(card_id) for card_id in cards}
    except Exception as e:  # also RecursionError and TypeError, which aren't ValueErrors
        print(f"Skipped {path} (a shop's stock list that can't be read): {type(e).__name__}: {str(e)[:200]}")
        return set()


def normalize_id(card_id):
    """Same as the price page's normalizeId: case and leading zeros don't matter (MEP-023 = mep-23)."""
    return re.sub(r"-0+(?=\d)", "-", str(card_id).strip().lower())


def shard_of(card_id):
    """Which cards/<n>.json a card is in. Must match shardOf in index.html."""
    h = 0
    for ch in normalize_id(card_id):
        h = (h * 31 + ord(ch)) & 0xFFFFFFFF
    return h % SHARD_COUNT


def write_card_shards(catalog):
    """The price page's fast path: prices.json split into SHARD_COUNT small files (cards/<n>.json), so a
    customer's scan downloads one ~30 KB file instead of every card. TCGplayer condition prices
    (condition_market.json) are included; staff condition prices change any time, so the page still
    reads condition_prices.json (small) live. With JUSTTCG_PRIVATE they're left out (the page asks the staff site)."""
    market = {}
    if not JUSTTCG_PRIVATE:
        try:
            with open(CONDITION_MARKET_FILE, encoding="utf-8") as f:
                market = json.load(f)
        except (OSError, ValueError):
            market = {}
    market_prices = market.get("prices") or {}
    shards = [{} for _ in range(SHARD_COUNT)]
    for card_id, entry in catalog.items():
        if card_id in market_prices:
            entry = dict(entry, conditionMarket=market_prices[card_id], conditionMarketAt=market.get("fetchedAt"))
        shards[shard_of(card_id)][card_id] = entry
    os.makedirs(SHARD_DIR, exist_ok=True)
    for n, cards in enumerate(shards):
        with open(os.path.join(SHARD_DIR, f"{n}.json"), "w", encoding="utf-8") as f:
            json.dump(cards, f, separators=(",", ":"))
    print(f"Wrote {SHARD_COUNT} card files to {SHARD_DIR}/ (largest {max(len(s) for s in shards)} cards)")
    write_stock_catalog(catalog, market)


def write_stock_catalog(catalog, market):
    """The website's stock list (index.html's fetchStockCards) needs only the cards the shops have in stock,
    not all of prices.json (35+ MB, seconds to download and read on a phone). This writes the entries of every
    card in any shop_stock*.json, the same as in the card files. Cards stocked after this run are read from
    their card file by the page."""
    wanted = set()
    for path in glob.glob("shop_stock*.json"):
        wanted.update(normalize_id(card_id) for card_id in shop_stock_cards(path))
    market_prices = market.get("prices") or {}
    cards = {}
    for card_id, entry in catalog.items():
        if normalize_id(card_id) not in wanted:
            continue
        if card_id in market_prices:
            entry = dict(entry, conditionMarket=market_prices[card_id], conditionMarketAt=market.get("fetchedAt"))
        cards[card_id] = entry
    with open(STOCK_CATALOG_FILE, "w", encoding="utf-8") as f:
        json.dump({"updatedAt": datetime.now(timezone.utc).isoformat(), "cards": cards}, f, separators=(",", ":"))
    print(f"Wrote {len(cards)} stocked cards to {STOCK_CATALOG_FILE}")


def read_catalog():
    """Every game's cards, prices.json and the GAME_FILES merged into one catalog."""
    catalog = {}
    for name in [CATALOG_FILE] + list(GAME_FILES.values()):
        try:
            with open(name, encoding="utf-8") as f:
                catalog.update(json.load(f))
        except (OSError, ValueError):
            pass
    return catalog


def write_catalog(catalog):
    """Splits the catalog into its game files and writes them. Returns { file: { cards, changedAt } }:
    changedAt only moves when a file's contents changed, so the shop app downloads only the files that did."""
    try:
        with open(VERSION_FILE, encoding="utf-8") as f:
            before = json.load(f).get("files") or {}
    except (OSError, ValueError):
        before = {}
    now = datetime.now(timezone.utc).isoformat()
    split = {name: {} for name in [CATALOG_FILE] + list(GAME_FILES.values())}
    for card_id, entry in catalog.items():
        # Pictures from the old card API (images.carddex.dev), on entries no step rebuilds: TCGplayer's instead
        match = re.search(r"/product/(\d+)", entry.get("tcgUrl") or "")
        if match and "carddex" in (entry.get("image") or ""):
            entry["image"] = f"https://tcgplayer-cdn.tcgplayer.com/product/{match.group(1)}_200w.jpg"
        split[GAME_FILES.get(entry.get("game"), CATALOG_FILE)][card_id] = entry
    files = {}
    for name, cards in split.items():
        text = json.dumps(cards, separators=(",", ":"))  # no indenting: about half the size to download
        try:
            with open(name, encoding="utf-8") as f:
                same = f.read() == text
        except OSError:
            same = False
        if not same:
            with open(name, "w", encoding="utf-8") as f:
                f.write(text)
        changed_at = (before.get(name) or {}).get("changedAt") if same else None
        files[name] = {"cards": len(cards), "changedAt": changed_at or now}
    return files


def r2_files_before():
    """The R2 files' lines of prices_version.json as they are (parts other than 12 keep them as they were)."""
    try:
        with open(VERSION_FILE, encoding="utf-8") as f:
            before = json.load(f).get("files") or {}
    except (OSError, ValueError):
        before = {}
    return {name: info for name, info in before.items() if (info or {}).get("r2")}


def write_r2(cards):
    """Part 12's cards (see R2_FILES) into R2_DIR, for publish_r2.py: each game's files (split by shard_of) and the
    card files (R2_DIR/cards/<n>.json). Returns their prices_version.json lines: changedAt moves only when a file's
    contents changed (told by its sha256, since the last copy is in R2, not here)."""
    before = r2_files_before()
    now = datetime.now(timezone.utc).isoformat()
    split = {name: {} for names in R2_FILES.values() for name in names}
    for card_id, entry in cards.items():
        names = R2_FILES[entry["game"]]
        split[names[shard_of(card_id) % len(names)]][card_id] = entry
    os.makedirs(os.path.join(R2_DIR, SHARD_DIR), exist_ok=True)
    files = {}
    for name, part in split.items():
        data = json.dumps(part, separators=(",", ":")).encode("utf-8")
        with open(os.path.join(R2_DIR, name), "wb") as f:
            f.write(data)
        sha = hashlib.sha256(data).hexdigest()
        old = before.get(name) or {}
        changed_at = old.get("changedAt") if old.get("sha256") == sha else None
        files[name] = {"cards": len(part), "changedAt": changed_at or now, "sha256": sha, "r2": True}
        print(f"{name}: {len(part)} cards, {len(data) / 1e6:.1f} MB")
    shards = [{} for _ in range(SHARD_COUNT)]
    for card_id, entry in cards.items():
        shards[shard_of(card_id)][card_id] = entry
    for n, part in enumerate(shards):
        with open(os.path.join(R2_DIR, SHARD_DIR, f"{n}.json"), "w", encoding="utf-8") as f:
            json.dump(part, f, separators=(",", ":"))
    print(f"Wrote {SHARD_COUNT} R2 card files (largest {max(len(s) for s in shards)} cards)")
    return files


def build_price_catalog(part):
    updates = {}

    if part in ("all", "1"):
        for rarity in RARITY_QUERIES:
            fetch_rarity(updates, rarity)
        fetch_singles(updates)
        for set_id in ALL_CARD_SETS:
            fetch_all_cards(updates, set_id)
        for group in PROMO_GROUPS:
            fetch_promo_group(updates, group)

    if part in ("all", "2"):
        for set_id in ALL_HOLO_SETS:
            fetch_all_holos(updates, set_id)

    if part in ("all", "2", "3", "4"):
        fetch_overnumbered(updates, part)

    if part in ("all", "4"):
        fetch_swsh_era(updates)

    # A single part only replaces its own cards and keeps everything else as it was
    catalog = read_catalog() if part != "all" else {}

    # The steps below look at the database as it is (cards added before stay; printings listed
    # another way, or as stocked cards, are skipped)
    previous = read_catalog()
    existing = dict(previous)
    existing.update(catalog)
    existing.update(updates)

    if part in ("all", "2"):
        fetch_artists(updates, existing)

    if part in ("all", "3"):
        # Jumbo cards, and SV / ME commons, uncommons and rares over CHEAP_MIN_PRICE
        groups = get_json(f"{TCGCSV_BASE}/groups", headers=TCGCSV_HEADERS).get("results", [])
        time.sleep(REQUEST_DELAY)
        fetch_jumbo(updates, groups)
        fetch_sv_me_commons(updates, groups, existing)

    if part in ("all", "6"):
        # Stamped cards and pattern variants, from every English Pokémon group
        groups = get_json(f"{TCGCSV_BASE}/groups", headers=TCGCSV_HEADERS).get("results", [])
        time.sleep(REQUEST_DELAY)
        merged = dict(existing)
        merged.update(updates)
        fetch_variants(updates, groups, merged)

    for sealed_part in SEALED_GAMES:
        if part in ("all", sealed_part):
            # Every sealed product: Pokémon (7), Magic (9), One Piece and Lorcana (11)
            fetch_sealed(updates, sealed_part, previous)

    if part in ("all", "8"):
        # Every card in Miscellaneous Cards & Products, and the whole sets in WHOLE_GROUPS
        groups = get_json(f"{TCGCSV_BASE}/groups", headers=TCGCSV_HEADERS).get("results", [])
        time.sleep(REQUEST_DELAY)
        merged = dict(existing)
        merged.update(updates)
        fetch_whole_groups(updates, groups, merged)

    if part in ("all", "10"):
        # Every card in every Pokémon set: the old set-all entries are rebuilt (one another step
        # now lists is dropped). Last, so it sees every other step's cards.
        catalog = {k: v for k, v in catalog.items() if v.get("group") != WHOLE_SET_GROUP}
        merged = {k: v for k, v in existing.items() if v.get("group") != WHOLE_SET_GROUP}
        merged.update(updates)
        fetch_whole_sets(updates, merged)

    if part in ("all", "11"):
        # Every One Piece and Lorcana card, rebuilt the same way (their sealed products are SEALED_GAMES above)
        catalog = {k: v for k, v in catalog.items() if v.get("group") != OTHER_GAME_GROUP}
        merged = {k: v for k, v in existing.items() if v.get("group") != OTHER_GAME_GROUP}
        merged.update(updates)
        fetch_whole_sets(updates, merged, OTHER_GAME_CATEGORIES, OTHER_GAME_GROUP)

    stock = load_stock()
    r2_cards = None
    if part in ("all", "12"):
        if os.environ.get("R2_ENABLED") == "1":
            # Every Magic and Yu-Gi-Oh! single, kept apart from the catalog (R2 only, see R2_FILES). Products on
            # the stock list are part 5's; printings another step lists (sealed, stocked) are left to it.
            merged = dict(existing)
            merged.update(updates)
            r2_cards = {}
            fetch_whole_sets(r2_cards, merged, R2_GAME_CATEGORIES, R2_GAME_GROUP,
                             skip_products={row["Product ID"] for row in stock})
            mark_priced(r2_cards, {})
        else:
            print("Part 12: no R2_ENABLED (the R2 secrets aren't set up), skipped")
    if part in ("all", "5"):
        # Japanese cards and stocked cards are rebuilt every run (cards that left the
        # list drop out, and stocked cards now covered elsewhere aren't listed twice).
        # Sword & Shield era cards also have tcg- IDs but belong to part 4 ("group"): kept.
        catalog = {k: v for k, v in catalog.items() if not (k.startswith("jp-") or is_stock_entry(k, v)
                                                           or v.get("group") == ASIAN_GROUP)}
        fetch_japanese(updates)
        fetch_asian(updates, previous)
        existing = dict(catalog)
        existing.update(updates)
        existing = {k: v for k, v in existing.items() if not is_stock_entry(k, v)}
        fetch_stock(updates, stock, existing)

    catalog.update(updates)
    mark_stocked(catalog, stock)
    mark_priced(catalog, previous)
    mark_standard(catalog, previous)
    add_bulk_tags(catalog)

    # Save to prices.json and the other games' files
    if _cards is not None:
        _cards.save_ids()  # IDs given to cards added this run (card_ids.json)
    files = write_catalog(catalog)
    files.update(write_r2(r2_cards) if r2_cards is not None else r2_files_before())

    update_history(catalog)
    if part in ("all", "5"):
        update_condition_market(catalog, stock)

    write_card_shards(catalog)
    # The website's /pack-value page (pack_values.py): what opening each sealed product is expected to return
    # (Magic sets only in part 12, which has every Magic single)
    from pack_values import write_pack_values
    write_pack_values(catalog, {k: v for k, v in r2_cards.items() if v.get("game") == "Magic: The Gathering"}
                      if r2_cards is not None else None)
    # Last, so nobody sees a new version before its files are written. The shop app checks this tiny
    # file often and only downloads the big prices.json when it changed (also after a run started by
    # hand during the day); the price page uses it to know when its saved shards are out of date.
    # "cards" is prices.json's count (installed apps check a download against it), "total" every game's,
    # "files" each game file's count and when it last changed.
    with open(VERSION_FILE, "w", encoding="utf-8") as f:
        json.dump({"updatedAt": datetime.now(timezone.utc).isoformat(), "part": part,
                   "cards": files[CATALOG_FILE]["cards"], "total": len(catalog), "files": files}, f)

    print(f"Successfully updated {len(updates)} cards (part {part}); the database has {len(catalog)} cards (" +
          ", ".join(f"{name} {info['cards']}" for name, info in files.items()) + ").")

if __name__ == "__main__":
    # Usage: python update_prices.py [all|1|2|...|10]   (defaults to all)
    part = sys.argv[1] if len(sys.argv) > 1 else "all"
    if part != "all" and part not in PARTS:
        print(f"Unknown part '{part}'. Use all, {', '.join(PARTS)}.")
        sys.exit(2)
    print(f"Running part {part}: {PARTS.get(part, 'everything')}")

    try:
        build_price_catalog(part)
    except RuntimeError as e:
        # Leave the existing prices.json untouched rather than publish a partial one
        print(f"Price update stopped, prices.json was not changed: {e}")
        sys.exit(1)
