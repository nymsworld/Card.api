Last updated: 2026-12-17 - covers commits up to 8de89fbc1

# Card.api Recovery Handbook

Written for the owner (little coding experience) or a human developer taking over. Where something could not be confirmed from the files, it says "unsure". No secret values are in here, only where they live.

## 1. What this is and who it's for

Card.api is the **website and price engine for Kanto Misplay Society (KMS)**, the owner's trading card shop. Every night it downloads card prices (Pokemon mostly, also Magic, Yu-Gi-Oh!, One Piece, Lorcana) and saves them as data files. It also serves the shop's public website at **kantomisplay.cc** (homepage, contact, schedule, condition guide, "how we price", updates, vote, app downloads) and the **price-check page** (pricing.kantomisplay.cc, or kantomisplay.cc with `?id=...`), where customers scan a sticker or search a card and see the shop's price.

Customers use the website; staff use the separate shop app (kms-app), which reads the same price files. The README in the repo is just one line ("Ex pricing for vending"); there is no CLAUDE.md in this project.

## 2. Big-picture map

```
 TCGplayer data (tcgcsv.com)   TCGdex (api.tcgdex.net)              JustTCG (condition prices)
            \                          |                                /
             +--------- update_prices.py (Python, run by GitHub Actions nightly, 12 parts) ---------+
                                         |                                                         |
                 writes JSON price files into this repo (git)                      big Magic / Yu-Gi-Oh! files -> Cloudflare R2
                 (prices.json, cards/*.json, ...)                                  bucket (data.kantomisplay.cc) via publish_r2.py
                                         |                                                         |
                 GitHub (nymsworld/Card.api, branch main) -------- raw.githubusercontent.com ------+
                                         |                                         |
                 Cloudflare Pages (the website) <---- reads price files ---- index.html (price page)
                 serves index.html, home.html, functions/*.js            kms-app, kms-collection(-data) read them too
```

How the other projects in `C:\Users\nmartin\Documents\GitHub` relate (from files seen; details of the others are in their own handbooks):
- **kms-app**: the shop's staff app. It reads this project's price files (the code comments say its `price-cache.js` reads the same file lists as `index.html`) and the vote results (`functions/api/site` there reads `vote-polls/`). It also provides the shop stock list that gets copied into `shop_stock_kms.json` (the "Update KMS shop stock" commits). Exact mechanism: unsure.
- **kms-collection** ("Misplay Collecting", the free collection app) and **kms-collection-data**: they only **read** Card.api's public data (Pokemon cards and prices). They never write back.
- **Card.api-vendor-pages**: a second folder that is another checkout of the same GitHub repo (same remote, older commit, "Vendor shops' customer pages"). Treat it as a stale copy; do not work there unless you know why. Unsure of its purpose today.
- **tcg-pull-app, nightcheck, wakeband**: no references found in this project.
- Also referenced: `kms-staff.pages.dev` (staff site, allowed in the security headers).

## 3. Folder and file guide

| Path | What it is |
|---|---|
| `update_prices.py` | The big script (about 2,200 lines). Fetches prices and card lists, applies the shop's pricing rules, writes the JSON files. Run as `python update_prices.py <part 1-12 or all>`. Top of the file has comments explaining each part. |
| `publish_r2.py` | Uploads the `r2/` folder (huge Magic / Yu-Gi-Oh! price files, not kept in git) to the Cloudflare R2 bucket. Run by the workflow after part 12. |
| `.github/workflows/daily_pricing.yml` | The only automation: runs the price update every night in 12 parts, commits results. |
| `index.html` | The **price-check page** (about 140 KB, all its code inline). Loads prices from raw.githubusercontent.com and data.kantomisplay.cc. |
| `home.html` | The shop's **homepage and its other pages** (contact, schedule, terms of service, privacy policy, etc.), one file that draws the right page from the address. The footer carries TCGplayer's credit line and links to Terms and Privacy. |
| `functions/` | Cloudflare Pages "Functions" (small server code). `index.js` decides homepage vs price page for `/`. `contact.js`, `schedule.js`, `condition-guide.js`, `how-we-price.js`, `updates.js`, `feature-request.js`, `beta.js`, `new-arrivals.js`, `apps.js`, `terms.js`, `privacy.js` each just serve `home.html`. `lib/home.js` does the serving; `lib/security.js` adds security headers and redirects `*.pages.dev` addresses. |
| `_headers` | Security rules sent with every file (what scripts/sites the page may load). When the page starts using a new outside site, add it here AND in `functions/lib/security.js` (they must match). |
| `sw.js`, `manifest.webmanifest`, `icon-*.png` | Make the price page installable on a phone and open offline. Change `VERSION` in `sw.js` to make phones drop the old copy. |
| `prices.json` (about 36 MB), `prices_magic.json`, `prices_onepiece.json`, `prices_lorcana.json`, `prices_yugioh.json` | The price data, rewritten nightly. Do not hand-edit. |
| `prices_version.json` | Small file saying which price files changed and when; readers use it to know when to re-download. Written last on purpose. |
| `cards/0.json ... N.json` | Price data split into small pieces so a scanned card can be looked up quickly (a "shard" per card ID). Generated. |
| `price_history.json` | Price history over time. Generated. |
| `condition_market.json`, `condition_prices.json` | Prices for worn conditions (LP/MP/HP/DMG). `condition_market.json` is generated from JustTCG data (once the `JUSTTCG_PRIVATE` variable is `1` it's no longer in this repo: it lives in a private R2 bucket, and the website asks kms-app's staff site for the card it shows); `condition_prices.json` holds values for specific cards (commits like "Condition prices: Pikachu (...)" edit it). |
| `condition_ratios.json` | Learned condition shares: what cards like a given one sell for in each worn condition, as a share of Near Mint, by price band, era and rarity group (no per-card prices). The page's `conditionShare` uses them in place of the flat 85 / 70 / 50 / 30% for cards with no condition price of their own. Written by `update_prices.py` only when `JUSTTCG_PLAN=starter` (JustTCG allows derived prices on paid plans only) and deleted on the free plan; a condition the learned shares don't predict better than the flat percent keeps the flat percent. |
| `price_rules.json` | Each shop's pricing rule (percent, rounding, floors), one entry per shop under `shops` (`kms`, `gg`, and vendor shops like `v-a2test`). Edited from the staff app (commits like "Price rules (A2 Test): ..."); see "How we price" page. |
| `shop_stock.json`, `shop_stock_kms.json`, `shop_stock_gg.json`, `shop_stock_<vendor>.json` (e.g. `shop_stock_v-a2test.json`), `stock_cards.csv`, `stock_catalog.json` | Which cards/products the shop(s) stock ("kms" = Kanto Misplay Society, "gg" = a second shop). `shop_stock_kms.json` is updated automatically from the staff app ("Update KMS shop stock", `[skip ci]`). `stock_catalog.json` is generated. |
| `added_cards.json`, `standard_reprints.json` | Extra card lists used by the updater (cards added by hand; reprints in Standard). |
| `pokemon_cards.py`, `card_ids.json` | Where the English Pokémon cards of parts 1-4 (and Standard legality) come from: TCGplayer's data plus TCGdex. `card_ids.json` keeps every card's ID by TCGplayer product (frozen from prices.json when carddex was dropped, Dec 2026), so IDs printed on stickers never change; new cards get `<set>-<number>` (never an ID prices.json already has for another card) and are added to it by the nightly job. A card already listed under a `tcg-` ID (stocked, whole sets, variants) keeps only that ID. Never edit or renumber an ID there. |
| `home_kms.json`, `home_kms_cards.json` | Homepage settings (featured item, socials, contact, store link) and the 12 art cards shown. Auto-committed by the staff app ("Website homepage settings/cards"). |
| `dev_updates.json` | Developer's updates posts shown on /updates (currently none). |
| `vote-polls/`, `vote-img/`, `vote.html` | The "vote on our new look" feature (`kantomisplay.cc/vote`). Each vote is one JSON file; `vote-polls/README.md` explains the format. `current.json` picks the active vote. Votes themselves are stored in a database in kms-app's Cloudflare setup (table `site_votes`), not here. |
| `item-pictures/kms/`, `item-pictures/<vendor>/` | Pictures of each shop's sealed/other items ("Shop item picture" commits). |
| `cond-img/`, `fonts/`, `app-icons/`, `logo.jpg`, `gg-logo.png`, `home-header.*` | Images and fonts. `double_rare_labels.zip`: label art for printing (use unsure). |
| `.wrangler/`, `__pycache__/`, `r2/` | Temporary/generated, ignored by git. Safe to delete. |
| `shops.json` | The list of shops the price page knows: KMS, GG and **vendor shops** (other shops using the paid shop app; IDs start with `v-`, e.g. `v-a2test` = "A2 Test Shop", a test shop). Each has a name, short name, sticker code, web address part (`slug`), color and logo. Written automatically by the staff site ("Shop list ..." commits). Don't hand-edit. |
| `shop-logos/` | Vendor shops' logos (e.g. `v-a2test.png`), written by the staff site ("Shop logo: ..." commits). |
| `condition_prices_<vendor>.json` | A vendor shop's own condition prices for specific cards (like `condition_prices.json` for KMS), e.g. `condition_prices_v-a2test.json`. |

## 4. Accounts and services

| Service | What it's for | Secrets (names only) | If lost |
|---|---|---|---|
| **GitHub** (user/org `nymsworld`, repo `Card.api`) | Holds the code AND the price data; runs the nightly job (Actions); serves price files via raw.githubusercontent.com | Repo secrets: `JUSTTCG_API_KEY`, `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET` (Settings > Secrets and variables > Actions) | Lose GitHub access = lose the site's data feed. Keep recovery codes for 2-factor. Keep a local clone (this folder) as backup. |
| **Cloudflare** | Hosts the website (Pages), the domains/DNS for kantomisplay.cc, and the R2 bucket (`kms-card-data`, public at data.kantomisplay.cc) | R2 access key pair (made in Cloudflare > R2 > API tokens, "Object Read & Write" on that bucket only) | Create a new R2 token and update the four R2 secrets in GitHub. If the Pages project is lost, recreate it and point it at the GitHub repo (see below). |
| **JustTCG** (api.justtcg.com) | API giving worn-condition prices. Free plan = personal, non-commercial use only; Starter ($19/month) allows commercial use but not publishing the data as a dataset | `JUSTTCG_API_KEY` in GitHub secrets. Repo **variables** (Settings > Secrets and variables > Actions > Variables): `JUSTTCG_PLAN` (`free` or `starter`: how often and how many cards), `JUSTTCG_PRIVATE` (`1` = `condition_market.json` kept in a private R2 bucket, not in this public repo; needs secrets `R2_PRIVATE_BUCKET`, `R2_PRIVATE_ACCESS_KEY_ID`, `R2_PRIVATE_SECRET_ACCESS_KEY`) | Without the key the condition step is simply skipped; get a new key from their site and replace the secret. Upgrading the plan keeps the same key: just set `JUSTTCG_PLAN`. |
| **tcgcsv.com / TCGplayer data** | Free source of card lists, market prices and card pictures | none | If it is down the nightly part may fail; retry later. |
| **TCGdex** (api.tcgdex.net) | Free, MIT-licensed Pokémon card data: artists, regulation marks, Standard legality, card kinds and game text, matched to TCGplayer's cards by set + number (`pokemon_cards.py`). Replaced api.carddex.dev in Dec 2026. | none | If it is down, parts 1-4 stop without changing prices.json, and Standard legality is kept from the last run; retry later. |
| **Cloudflare Turnstile** | Bot check on forms (`challenges.cloudflare.com` allowed in headers) | Keys unsure (likely in the kms-app/Cloudflare settings) | Unsure. |
| **Domain kantomisplay.cc** | The shop's address | registrar login: unsure which registrar | Keep registrar login safe; unsure otherwise. |

The website is deployed by Cloudflare Pages (project `card-api`) on each push to `main`, **except commits that say `[skip ci]`**, which is every price run's. So files served from kantomisplay.cc itself (not data.kantomisplay.cc or GitHub) are as old as the last normal commit. To remove a data file from the site, push a commit without `[skip ci]` afterwards. `condition_market.json` (JustTCG's prices) is private since Dec 30, 2026 and must not be served there.

## 5. Tools to install on a fresh PC

| Tool | Why | Check |
|---|---|---|
| Git | get and save code | `git --version` |
| Python 3.11 (the workflow uses 3.11) | run `update_prices.py` | `python --version` |
| pip packages `requests` (workflow pins 2.32.5) and `boto3` (1.43.100, only for R2 upload) | the script's libraries | `pip install requests==2.32.5 boto3==1.43.100` |
| Node.js (LTS) | needed to run Wrangler | `node --version` |
| Wrangler (Cloudflare's tool; used via `npx wrangler`) | test the site locally, manual deploy | `npx wrangler --version` |
| GitHub CLI `gh` (optional) | trigger workflows from a terminal | `gh --version` |
| A text editor (VS Code) | reading files | - |

## 6. Step-by-step

**Get the code**
```
git clone https://github.com/nymsworld/Card.api.git
cd Card.api
```
Downloads the repo (it is large, hundreds of MB of history, because price files are committed nightly).

**Run the price updater locally (rarely needed; it hits the network and rewrites big files)**
```
pip install requests==2.32.5
python update_prices.py 1
```
Runs part 1 only. Parts 1-12 are listed in `update_prices.py` (`PARTS`). `all` runs everything (long). Don't commit the result unless you mean to: the nightly job normally does that. Condition prices need `JUSTTCG_API_KEY` set in your terminal; without it that step is skipped.

**Preview the website locally**
```
npx wrangler pages dev .
```
Serves this folder as Cloudflare Pages would, including `functions/`. (Wrangler's local state is the `.wrangler/` folder. The `_headers` file allows `http://127.0.0.1:8788`, which is this local address.)

**Deploy**
Probably: save and push to GitHub `main` and Cloudflare Pages publishes it (unsure, see section 4):
```
git add <the files you changed>
git commit -m "Short description"
git pull --rebase origin main
git push origin main
```
Pull first, because the nightly job pushes to `main` constantly. Commits made by the job say `[skip ci]`. If Cloudflare is not auto-deploying, a manual deploy would be `npx wrangler pages deploy . --project-name <project name>` (project name: unsure, look in the Cloudflare dashboard).

**Build an app**: this project has no app build; the shop and collection apps are other projects.

## 7. Everyday tasks

- **Change the shop's pricing rule**: edit `price_rules.json` (or use the staff app, which commits it). The page and next nightly run use it. Explanation of fields is in `update_prices.py` comments near "price_rules" (unsure of exact location; search for `price_rules`).
- **Add a card to the stocked list by hand**: add its ID to `SINGLE_CARD_IDS` near the top of `update_prices.py` (card IDs as in prices.json, like `sv5-114`), commit, then run workflow part 1 manually (see section 8).
- **Add a card by an artist / a whole set**: edit the lists at the top of `update_prices.py` (`ARTISTS`, `ALL_CARD_SETS`, `ALL_HOLO_SETS`, `CONDITION_PRICING_SETS`).
- **Set a specific card's condition prices**: edit `condition_prices.json` (see recent "Condition prices: ..." commits for the pattern).
- **Update the homepage featured item / art cards / socials**: `home_kms.json`, `home_kms_cards.json` (normally written automatically by the staff app).
- **Post a developer update**: add to `dev_updates.json` (`posts` list; format: look at git history, last non-empty version - unsure of fields).
- **Run a new public vote**: add `vote-polls/<id>.json` per `vote-polls/README.md`, put pictures in `vote-img/<id>/`, set `vote-polls/current.json` to it. To close, set `"open": false`.
- **Add a new outside website the page loads from**: add it to both `_headers` and `functions/lib/security.js`.
- **Add a new website page**: add a `functions/<name>.js` like `contact.js` and make `home.html` draw it (look at how `apps.js` was added in commit `893a6f2c`).
- **Change the terms of service or privacy policy** (kantomisplay.cc/terms and /privacy, for shops using the paid shop app): edit the `data-page="terms"` / `data-page="privacy"` sections in `home.html` and change their "Last updated" date. If a promise changes (price, late-payment grace period, how long data is kept), change the kms-app shop app to match, and email vendors 30 days ahead (section 15 of the terms says so).
- **Make phones refresh the installed page**: bump `VERSION` in `sw.js`.

## 8. Automatic jobs

`.github/workflows/daily_pricing.yml` ("Update Pokemon Card Prices Daily"):
- Runs **12 times a day**, 06:05 UTC to 11:05 UTC (about 25 min apart; overnight Eastern time). Each run does one "part" (Part 1 = Double Rares/promos ... Part 10 = every Pokemon card ... Part 12 = every Magic and Yu-Gi-Oh! single, uploaded to R2). Splitting avoids rate limits from the card APIs.
- After each part it commits the changed price files with a message like "Auto-update prices.json (part 7) [skip ci]" and pushes to `main`. If another run pushed first, it reruns itself (up to 3 tries).
- Only one runs at a time (concurrency group `price-update`).
- Can be run by hand: GitHub > repo > Actions > "Update Pokemon Card Prices Daily" > Run workflow, choose a part or `all`.
- Without the R2 secrets, part 12 is skipped; without `JUSTTCG_API_KEY`, the condition step is skipped.

Other automatic commits (made by kms-app / other tools, not by a workflow here): "Update KMS shop stock", "Update V-... shop stock", "Shop list", "Shop logo", "Shop item picture", "Price rules (...)", "Website homepage cards/settings", "Developer's updates". Where they originate: kms-app (unsure of mechanism).

**Health check**: GitHub > Actions: the recent runs should be green, 12 per day. `git log --oneline -15` should show "Auto-update prices.json (part N)" commits from today. `prices_version.json` has an `updatedAt` timestamp that should be within about a day. Check the price page shows prices and that `https://data.kantomisplay.cc/` files are fresh (part 12).

## 9. Troubleshooting

- **A night's parts are red / missing**: open the failed run's log in Actions. Common causes: the card API or tcgcsv.com was down or rate-limited (just click "Re-run" or run the part manually), or a push clash (the job retries itself).
- **No Magic / Yu-Gi-Oh! singles on the page**: part 12 is failing or R2 secrets are wrong/expired. Check the "Set Up R2 Publishing" step's log ("No R2 secrets yet: part 12 is skipped"). Recreate the R2 token and update the secrets.
- **No worn-condition prices**: log says "Condition prices: no JUSTTCG_API_KEY, skipped" -> set/replace the key, or the JustTCG quota is used up.
- **Prices look stale on the page**: the phone may have an old saved page; bump `VERSION` in `sw.js`. Also check Actions.
- **Page blocks something new (blank image/script, "Refused to ..." in browser console)**: the security headers; update `_headers` and `functions/lib/security.js` together.
- **`git push` rejected**: the nightly job pushed. `git pull --rebase origin main`, then push again.
- **A vendor shop's price page shows the wrong name or logo**: check its entry in `shops.json` and that its logo file exists in `shop-logos/`. The page waits for `shops.json` before showing any logo, so a slow connection can briefly show no logo; that is on purpose.
- **Repo is slow/huge**: normal; price files are committed daily (over 1,200 commits already).
- **Website not updating after a push**: check Cloudflare Pages deployments (see section 4 uncertainty).

## 10. Rules and gotchas the owner set (from code comments and commit history; there is no CLAUDE.md here)

- Price files are generated: never hand-edit `prices*.json`, `cards/`, `price_history.json`, `stock_catalog.json`, `condition_market.json`, `condition_ratios.json`.
- The giant Magic/Yu-Gi-Oh! files must **not** go in git (they go to R2). `r2/` is ignored.
- `prices_version.json` must be pushed only after the R2 upload finished (so it never names files that don't exist yet).
- Keep `_headers` and `functions/lib/security.js` the same.
- Keep the file lists (`R2_FILES` in `update_prices.py`, `R2_GAME_FILES` in `index.html`, and kms-app's `price-cache.js`) the same, or readers break.
- The header logo `<img class="brand-logo">` in `index.html` has **no `src` of its own**: `setBrandLogo()` gives it KMS's, GG's or a vendor shop's logo once the page knows which shop it is (a new picture stays hidden until it has loaded), so KMS's logo never flashes on a vendor's page. Don't put a static `src` back. The staff app (kms-app) sets its own profile's logo over it.
- Card IDs like `tcg-<product id>` must not change: printed stickers use them.
- Once a cheap card is added (over $0.50 threshold) it stays so stickers keep working.
- The `*.pages.dev` addresses should not be indexed or used; visitors are redirected to kantomisplay.cc, and `www.kantomisplay.cc` goes to kantomisplay.cc.
- Pins on action versions in the workflow are deliberate; don't loosen them casually.
- Other sibling apps depend on these file names and formats; renaming files breaks them.
- The kms-app shop app links to `kantomisplay.cc/terms` and `/privacy`; don't rename those addresses. Keep TCGplayer's credit line ("This product uses TCGplayer data but is not endorsed or certified by TCGplayer.") in the footer: TCGplayer's API terms ask for it wherever its data is shown.
- Sibling project rule (kms-collection's CLAUDE.md): several sessions may work in these folders at once: commit only your own files by path, and never force-push.

## 11. Glossary

- **Repo / repository**: the project's folder tracked by git, also stored on GitHub.
- **Commit / push / pull**: saving a snapshot / uploading it / downloading others' changes.
- **GitHub Actions / workflow**: GitHub's robot that runs scripts on a schedule (`.github/workflows/`).
- **Cron**: a schedule format (`5 6 * * *` = 06:05 UTC daily).
- **Secret**: a stored password/key that workflows can use but nobody can read back.
- **Cloudflare Pages**: free website hosting; **Functions**: small server programs in `functions/`; **R2**: Cloudflare's file storage (like a cloud folder); **Wrangler**: Cloudflare's command-line tool.
- **JSON**: a plain text data format (lists and key/value pairs).
- **API**: a web address a program asks for data.
- **TCGplayer / tcgcsv**: the main US card marketplace / a free copy of its data.
- **Shard**: a data file split into small pieces (`cards/N.json`).
- **Part (1-12)**: one slice of the nightly update.
- **NM / LP / MP / HP / DMG**: card conditions (Near Mint, Lightly Played, Moderately Played, Heavily Played, Damaged).
- **ex / V / ACE SPEC / Double Rare**: Pokemon card types/rarities the script filters on.
- **Service worker**: browser code that lets a website work offline.
- **`[skip ci]`**: tells GitHub not to run automation on that commit.
- **KMS / GG**: Kanto Misplay Society / the second shop in the stock files.
- **Vendor shop**: another card shop that uses the paid shop app; it gets its own price page, stock, price rules and logo here (IDs start with `v-`).
- **dvh**: a CSS size meaning "the phone screen's real visible height" (so nothing hides under the browser's toolbar).
- **Terms of service (ToS)**: the rules vendors agree to when paying for the shop app.

## 12. How to get help without an AI

Hire a **freelance web developer comfortable with Python and Cloudflare Pages / GitHub Actions** (search: "Cloudflare Pages Functions developer", "GitHub Actions Python freelancer", on Upwork or similar). Hand them: this file, repo access (invite them as a collaborator on GitHub `nymsworld/Card.api`), view access to the Cloudflare dashboard, and the list of secret names from section 4 (give values only through a password manager, never by email). Tell them what is wrong, e.g. "nightly price update failing since DATE; see Actions log" or "Magic prices missing on the site". Useful search terms: "GitHub Actions workflow_dispatch", "Cloudflare R2 boto3", "wrangler pages dev", "tcgcsv.com". For the shop apps, hand them the other projects' handbooks too, since they read these files.

## Change log (auto-updated daily)

- 2026-12-17:
  - Vendor shop price pages no longer flash the KMS logo while loading: the header logo now has no picture of its own until the page knows which shop it is (rule added in section 10).
  - Website design polish: softer see-through borders, matching rounded corners on stock tiles, page heights that fit phones (no hiding under the browser toolbar), the homepage's newest-cards row fades at its right edge, and the theme button / "+ Add to List" fade between states.
  - English Pokémon cards (parts 1-4) now come from TCGplayer's data plus TCGdex instead of carddex; `pokemon_cards.py` and `card_ids.json` (frozen card IDs so stickers never change) were added. Already described in sections 3 and 4.
  - The first vendor test shop ("A2 Test Shop", `v-a2test`) appeared: `shops.json`, `shop-logos/`, its own stock, condition prices, item pictures and price rules (whole dollars, $1.00 minimum). File guide updated.
  - The usual automatic nightly price updates and homepage art-card refreshes ran (Dec 4-16); nothing to do.
- 2026-12-05:
  - New website pages: **Terms of service** (kantomisplay.cc/terms) and **Privacy policy** (kantomisplay.cc/privacy) for shops using the shop app, served from `home.html` by new `functions/terms.js` and `functions/privacy.js`.
  - The website footer now shows TCGplayer's credit line and links to those pages.
  - The usual automatic nightly price updates, shop stock updates and homepage art-card refreshes ran (Dec 2-4); nothing to do.
- 2026-12-04: Initial handbook written.

Last commit covered: 8de89fbc1
