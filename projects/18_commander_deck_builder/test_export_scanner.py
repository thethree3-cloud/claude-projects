"""Tests for the Card Scanner export's EDHREC "top commanders" step (no network)."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import edhrec_client
import export_scanner_data


def card_page(*commanders):
    views = [{"name": n, "num_decks": d, "potential_decks": p} for n, d, p in commanders]
    return {"container": {"json_dict": {"cardlists": [
        {"header": "New Commanders", "cardviews": [{"name": "Brand New", "num_decks": 9, "potential_decks": 10}]},
        {"header": "Top Commanders", "cardviews": views},
        {"header": "Creatures", "cardviews": [{"name": "Some Creature"}]},
    ]}}}


class ParseTests(unittest.TestCase):
    def test_reads_only_top_commanders_most_decks_first(self):
        page = card_page(("B", 50, 100), ("A", 500, 1000), ("C", 5, 10))
        got = edhrec_client.parse_card_commanders(page, top=2)
        self.assertEqual([c["name"] for c in got], ["A", "B"])
        self.assertEqual(got[0], {"name": "A", "decks": 500, "potential": 1000})

    def test_unexpected_format_raises(self):
        with self.assertRaises(edhrec_client.EdhrecError):
            edhrec_client.parse_card_commanders({"nope": 1})


class ExportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name) / "cards"
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("CREATE TABLE cards (name TEXT, edhrec_rank INTEGER, type_line TEXT)")
        self.conn.executemany("INSERT INTO cards VALUES (?, ?, ?)", [
            ("Sol Ring", 1, "Artifact"), ("Forest", 2, "Basic Land — Forest"),
            ("Arcane Signet", 3, "Artifact"), ("Command Tower", 4, "Land")])
        self.calls = []

    def fetch(self, slug):
        self.calls.append(slug)
        if slug == "command-tower":
            raise edhrec_client.EdhrecError("no page")
        return card_page(("Atraxa, Praetors' Voice", 900, 1000))

    def run_export(self, **kw):
        return export_scanner_data.export_top_commanders(self.conn, cache_dir=self.cache, fetch=self.fetch,
                                                         log=lambda *_: None, **kw)

    def test_wanted_first_basics_skipped_budget_respected(self):
        out = self.run_export(wanted=["Arcane Signet"], budget=2)
        self.assertEqual(self.calls, ["arcane-signet", "sol-ring"])   # wanted first; Forest skipped; budget 2
        self.assertEqual(out["Sol Ring"], [["Atraxa, Praetors' Voice", 900, 1000]])
        self.assertNotIn("Command Tower", out)                          # not fetched yet

    def test_cache_reused_and_missing_pages_remembered(self):
        self.run_export(budget=10)
        first = list(self.calls)
        self.assertIn("command-tower", first)
        out = self.run_export(budget=10)
        self.assertEqual(self.calls, first)                             # second run: all from cache
        self.assertNotIn("Command Tower", out)                          # no page -> cached as empty, left out
        cached = json.loads((self.cache / "command-tower.json").read_text())
        self.assertEqual(cached["top"], [])


class RisingTests(unittest.TestCase):
    def trends(self, *cards, recent=750, base=210):
        return {"recent_decks": recent, "base_decks": base, "from": "2026-11-22", "base_from": "2026-10-25",
                "cards": [{"name": n, "decks": d, "share": d / recent, "base_share": b} for n, d, b in cards]}

    def test_keeps_only_clear_rises(self):
        r = export_scanner_data.rising_cards(self.trends(
            ("Real Riser", 45, 0.019),     # 6.0% vs 1.9%: kept
            ("Steady", 150, 0.19),         # 20% vs 19%: not 1.5x
            ("Too Few", 8, 0.0),           # under 10 decks
            ("Noise", 12, 0.012),          # 1.6% vs 1.2%: not 1.5x
            ("Brand New Card", 20, 0.0),   # 2.7% vs 0%: kept
            ("No Base", 30, None)))        # nothing to compare with
        self.assertEqual(sorted(r["cards"]), ["Brand New Card", "Real Riser"])
        self.assertEqual(r["cards"]["Real Riser"], [6.0, 1.9, 45])
        self.assertEqual((r["recent_decks"], r["base_decks"]), (750, 210))

    def test_small_samples_fail_the_z_test(self):
        # 3x the share, but on 40 vs 20 decks that's within noise.
        r = export_scanner_data.rising_cards(self.trends(("Lucky", 12, 0.10), recent=40, base=20))
        self.assertEqual(r["cards"], {})

    def test_no_earlier_window_gives_none(self):
        self.assertIsNone(export_scanner_data.rising_cards(self.trends(("X", 40, None), base=0)))


class FlavorTests(unittest.TestCase):
    def test_flavor_names_map_to_known_cards(self):
        import gzip
        with tempfile.TemporaryDirectory() as tmp:
            bulk = Path(tmp) / "b.jsonl.gz"
            rows = [{"name": "Smuggler's Copter", "flavor_name": "Battle Bus", "set": "sld", "collector_number": "446"},
                    {"name": "Smuggler's Copter", "flavor_name": "Battle Bus", "set": "sld", "collector_number": "446f"},
                    {"name": "Smuggler's Copter"},                                       # no flavor name
                    {"name": "Some Unknown Card", "flavor_name": "Ignored"},              # not a known card
                    {"name": "Fire // Ice", "set": "x", "collector_number": "1",
                     "card_faces": [{"name": "Fire", "flavor_name": "Hot"}, {"name": "Ice"}]},
                    {"name": "Sol Ring", "flavor_name": "Sol Ring"}]                      # same as the name
            with gzip.open(bulk, "wt", encoding="utf-8") as f:
                f.write("\n".join(json.dumps(r) for r in rows))
            got = export_scanner_data.export_flavor_names({"Smuggler's Copter", "Fire // Ice", "Sol Ring"}, bulk)
        self.assertEqual(got, {"Battle Bus": ["Smuggler's Copter", [["sld", "446"], ["sld", "446f"]]],
                               "Hot": ["Fire // Ice", [["x", "1"]]]})

    def test_missing_bulk_gives_empty(self):
        self.assertEqual(export_scanner_data.export_flavor_names({"X"}, Path("/nonexistent.gz")), {})


class ComboExportTests(unittest.TestCase):
    def variant(self, cid, cards, produces, requires=()):
        return {"id": cid, "uses": [{"card": {"name": n}} for n in cards], "requires": list(requires),
                "produces": [{"feature": {"name": p}} for p in produces], "popularity": 10}

    def test_fetch_keeps_complete_two_card_combos_and_follows_pages(self):
        pages = {
            "first": {"results": [self.variant("1-2", ["Thassa's Oracle", "Demonic Consultation"], ["Win the game"]),
                                  self.variant("3-4", ["A", "B"], ["Infinite mana"], requires=[{"template": "x"}]),
                                  self.variant("5", ["Solo"], ["Nothing"])], "next": "second"},
            "second": {"results": [self.variant("6-7", ["C", "D"], ["Infinite damage", "Infinite ETB", "Infinite LTB", "More"])],
                       "next": None},
        }
        seen = []
        get = lambda url: (seen.append(url), pages["first" if "variants" in url else url])[1]
        rows = export_scanner_data.fetch_two_card_combos(get=get, log=lambda *_: None, pause=0)
        self.assertEqual(rows, [["Thassa's Oracle", "Demonic Consultation", "Win the game", 10, "1-2"],
                                ["C", "D", "Infinite damage; Infinite ETB; Infinite LTB", 10, "6-7"]])
        self.assertEqual(len(seen), 2)

    def test_export_uses_cache_and_keeps_known_cards(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "c.json"
            rows = [["A", "B", "Win", 1, "x"], ["A", "Unknown", "Win", 1, "y"]]
            got = export_scanner_data.export_combos({"A", "B"}, cache=cache, fetch=lambda log: rows, log=lambda *_: None)
            self.assertEqual(got, [["A", "B", "Win", 1, "x"]])
            # Fresh cache: no fetch. Spellbook down with an old cache: the cache is used.
            fail = lambda log: (_ for _ in ()).throw(OSError("down"))
            self.assertEqual(export_scanner_data.export_combos({"A", "B"}, cache=cache, fetch=fail, log=lambda *_: None), got)
            self.assertEqual(export_scanner_data.export_combos({"A", "B"}, cache=cache, fetch=fail, max_age_days=-1,
                                                               log=lambda *_: None), got)


if __name__ == "__main__":
    unittest.main()
