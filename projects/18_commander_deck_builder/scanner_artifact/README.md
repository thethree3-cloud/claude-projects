# Commander Card Scanner

A phone-friendly page (a claude.ai artifact) built on this project's data. Take
a photo of one card, a few loose cards, or a binder page. Claude reads the
names, and every name is checked against the card database before anything is
shown. Each card gets a price for each version, a price trend, and how well it
fits your commander. It's also a bulk-sorting tool: cards worth pulling are
flagged, sorted by place, and exported for selling.

The same rule as the deck builder: **the model reads, code decides.** Claude
only transcribes title bars (and the small set code and number when it can read
them). Code owns every fact: which card a name is, the price, the color
identity, EDHREC numbers, legality.

## Measured scan accuracy

From `eval_scan.py` (`claude-opus-5-5`, 2026-11-26). It uses the same prompt,
image shrinking, zoomed quarters and name matching as the page, on the 5
hand-checked binder pages behind `fixtures/binder_truth.json`:

| Photo | Cards right | Wrong or extra | Typical time |
|---|---|---|---|
| Binder page (9 cards) | **45 / 45** | 0 | ~6 s |
| 4-card cut (2×2) | **20 / 20** | 0 | ~4 s |
| 6-card cut (two rows) | **30 / 30** | 0 | ~6 s |

Every name was an exact match, so nothing needed correcting. The full 15-call run
cost $0.67. With a 3-call pilot and a 3-call re-run of one page, the total was
$0.93 for 21 calls.

**What this does and doesn't show:**
- **Same set and setting.** The pages are from one set (Born of the Gods),
  photographed in decent light. Foils, glare, older frames and cards loose on a
  table aren't covered yet. The 4- and 6-card cuts are still binder pockets.
- **The page's model may differ.** On the page, Claude runs on whatever model
  the viewer's plan serves for its default tier, which may score differently
  from the model named here.
- **Set codes and collector numbers aren't scored.** The answer key has names
  only.
- **A test fix, not a model fix.** The first run counted 5 "extra" cards on one
  page. Looking at the cut showed the third row's title bars really were in the
  picture, so Claude was right. The cut was tightened and that page re-run.

To add a case, put the photo in a folder and add its names (slot order) to
`fixtures/binder_truth.json`, then run:

```bash
python scanner_artifact/eval_scan.py --photos /mnt/c/Users/<you>/Downloads/magic
```

## What it does

The page is split into tabs along the bottom (Scan, Store, Deck, Shop, Pile),
each with its own link (`#scan`, `#store`, …), under a dark "deckbox lid" header
with a five-color mana stripe. The Store tab switches scanning to Store case
mode; the Scan tab switches back to your own cards. The look before this
redesign is kept in `archive/index-classic-2026-11-28.html`.

- **Scan:** one card, 4 to 9 loose cards, or a binder page. Photos queue up,
  and you can pick up to 30 at once. The screen stays awake while photos are
  read. Large photos also send four zoomed-in quarters, because the platform
  shrinks each image to about 1.2 MP. Each name is matched exactly, corrected
  (closest real card, flagged for you), or shown as unknown, never guessed.
- **Review before adding:** checkboxes, the set symbol, and price for each
  card. A **PULL** or **LEAVE** tag compares the price with your threshold.
- **Price:** the cheapest regular printing, or your exact printing. The set
  code and number read from the photo set it automatically, or you pick it with
  "Mine" in the versions table. Each card also shows a 14-week trend (MTGJSON)
  and the Card Kingdom buylist offer.
- **Rising:** a blue ▲ RISING tag on cards showing up in clearly more new
  Archidekt decks this week than in the 4 weeks before (from the daily sample
  in `archidekt.sqlite`). A card needs 10+ decks, 1.5× its earlier share, and a
  two-proportion z of 2 or more, so small-sample noise doesn't get tagged.
- **Fit:** pick a commander, or use Prices only. For the commanders with
  cached EDHREC data, fit uses real inclusion % and synergy. For any other
  commander it uses color identity plus overall rank, and says so.
- **Decks:** paste a list from Moxfield, Archidekt or the deck builder. The
  page shows:
  - off-color and banned cards;
  - deck shape (lands, ramp, draw, removal, wipes) from Scryfall Tagger roles;
  - the lowest bracket it fits (Game Changers, mass land denial, extra turns,
    and two-card combos from Commander Spellbook; 3+ card combos aren't checked);
  - the two-card combos in the list, and the most popular ones it's one card
    away from (in its colors, with price and + Want);
  - swap ideas and popular missing cards, with a budget filter;
  - copy buttons, and a review from Claude.
- **Buy:** a shopping list (synced like the pile) that shows each card's
  cheapest regular printing, how much that saves against a typical printing,
  and a total, then exports TCGplayer Mass Entry or a CSV. Cards already in
  your pile are left out. Buy-timing tags come from the 14 weekly prices:
  *Near its low*, *Dropping*, *Spiked: wait*, and *May climb* (Rising on
  Archidekt). **Best value** ranks the commander's EDHREC cards you don't own
  by inclusion % per dollar under a price limit; **Upgrades across your decks**
  counts the popular cards missing from each saved deck. **Deal check** (photo
  or name plus an asking price) compares the price with market and the Card
  Kingdom buylist, for buying at a store. At a shop's inventory kiosk, type
  each card's **store price** on the shopping list: every card is marked Good,
  Fair or Over against market, the total splits "buy here" from "cheaper
  online", and exports can leave out what you're buying at the store. Each
  store price has a condition (NM, LP, MP, HP, DMG): played copies are compared
  with a discounted market (LP 85%, MP 70%, HP 55%, damaged 40% of near mint,
  rules of thumb), here, in Store mode and in Deal check.
  **Price alerts:** an "Alert under $" target per card. The page tags cards at
  or under target; when Claude updates the scanner it saves the list as
  `data/scanner_artifact/want.json`, and the daily update's "shopping targets"
  step (`shopping_targets.py`) turns the targets into watch-list alerts that the
  digest reports under "Target prices reached".
- **Store mode:** a "My cards / Store case" switch on the scan section. In
  Store case, photos of a shop's display case are read the same way, but
  nothing goes into your pile: each card shows its market price, 14-week trend
  and 30-day change, Card Kingdom's offer, buy-timing tag, fit with your
  commander, and ON YOUR LIST / GOOD FIT tags. Sort by price, going up, going
  down, or wanted first; type the case price in "Store $"; tap + Want to add it
  to the shopping list. Results stay on the device. Secret Lair / Universes
  Beyond cards printed under another name (Balin's Tomb, Battle Bus) are
  matched to the real card through `flavor.json`, and priced at the printing
  that carries that name (Battle Bus: $14.96, not the regular Copter's $0.64). `eval_store_case.py`
  measures how many names are read from a whole case photo vs closer shots.
- **What you're missing:** each saved deck compares its list with your pile
  (basic lands left out). It shows a progress bar, how many cards you own and
  still need, and the cost to finish at the cheapest printings. The cards you
  still need are listed cheapest first. One button adds them all to the shopping
  list, with Undo, and "Under $2 only" narrows the list.
- **Fits your commanders:** if you have more than one commander (the one picked
  now plus each saved deck's), every open card lists its fit with each of them.
  Tap a name to switch to that commander. The card's title bar and the photo
  review show a "Fits 2" or "Fits Krenko" tag.
- **Partner commanders:** type "tymna + kraum" in the commander box, or paste a
  deck that marks two commanders. Fit uses both partners' colors. When the pair
  has no EDHREC page of its own, fit blends the two partners' pages (each card
  gets the higher of its two numbers), and the commander note says so.
- **Organize:** places (binder or box, page, slot), a set-symbol filter, and a
  trade binder (cards in none of your decks). Trade binder, Export, Copy list and
  Clear are in the ⋯ menu next to the sort buttons.
- **Export:** TCGplayer Mass Entry, Moxfield/Archidekt collection CSV, or a
  sell list with Card Kingdom offers. Exports follow the current filters, with
  an option for PULL cards only.
- **Sync:** for the owner, the pile and decks are saved to their account and
  shown on every device. Anyone else the page is shared with keeps theirs in
  their own browser.

## How it fits together

```
updater.py (daily)          ──► step 10 "scanner export"
export_scanner_data.py      ──► data/scanner_artifact/  (gitignored)
   cards.json        34k cards: identity, type, price, rank, flags, roles, set, rarity
   printings/x.json  every printing with nonfoil/foil/etched prices, one file per letter
   commanders.json   cached EDHREC pages: inclusion % and synergy
   trends.json       weekly prices + Card Kingdom buylist (watchlist.sqlite)
   set_icons.json    Scryfall set symbols (downloaded once, cached)
   oracle.json       rules text, loaded only for "Ask Claude"
   rising.json       cards rising in new Archidekt decks (data/archidekt.sqlite)
   combos.json       ~4,000 Commander-legal 2-card combos (Commander Spellbook, weekly)
   flavor.json       alternate printed names ("Battle Bus" = Smuggler's Copter) + their printings, 610 of them
index.html                  the page; Claude is reached through the artifact runtime
eval_scan.py                the accuracy test above
eval_store_case.py          store display case: whole photo vs 4 closer cuts
```

The artifact can't call Scryfall or EDHREC, and can't show their images. That's
why the facts ship beside the page, and the card images are your own photos
plus "View on Scryfall" links. The update job rebuilds the files every day, but
the page only picks them up when it is republished.

**Privacy:** photos go to Claude on the viewer's own account, and the
thumbnails stay on the device. No API key lives in the page.
