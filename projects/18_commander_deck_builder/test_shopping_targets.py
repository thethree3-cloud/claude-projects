"""Tests for shopping-list price alerts (no network)."""

import json
import tempfile
import unittest
from pathlib import Path

import shopping_targets
import watchlist


class FakeDB:
    def __init__(self, prices):
        self.cards = {n: {"name": n, "oracle_id": "oid-" + n, "usd": p, "eur": None} for n, p in prices.items()}

    def get(self, name):
        return self.cards.get(name)

    def find_name(self, name):
        return None


class ShoppingTargetTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.wl = watchlist.WatchList(self.dir / "w.sqlite")
        self.addCleanup(self.wl.close)
        self.db = FakeDB({"Sol Ring": 1.21, "Ancient Tomb": 60.0, "Mox Opal": 50.0})

    def write(self, cards):
        p = self.dir / "want.json"
        p.write_text(json.dumps({"cards": cards}))
        return p

    def test_load_targets_keeps_only_cards_with_a_target(self):
        p = self.write([{"n": "Sol Ring", "q": 1, "tp": 1.5}, {"n": "Ancient Tomb", "tp": None},
                        {"n": "Bad", "tp": "x"}, {"tp": 2}, "junk"])
        self.assertEqual(shopping_targets.load_targets(p), {"Sol Ring": 1.5})
        self.assertEqual(shopping_targets.load_targets(self.dir / "missing.json"), {})

    def test_sync_sets_alerts_reports_hits_and_cleans_up(self):
        n, removed, unknown = shopping_targets.sync(self.wl, self.db, {"Sol Ring": 1.5, "Ancient Tomb": 40.0, "Nope": 1.0},
                                                    log=lambda *_: None)
        self.assertEqual((n, removed, unknown), (2, 0, ["Nope"]))
        hits = self.wl.target_hits(self.db)
        self.assertEqual([(h["name"], h["direction"], h["target"]) for h in hits], [("Sol Ring", "below", 1.5)])
        # Ancient Tomb leaves the list: its watch entry (added by the sync) goes too.
        n, removed, _ = shopping_targets.sync(self.wl, self.db, {"Sol Ring": 1.0}, log=lambda *_: None)
        self.assertEqual((n, removed), (1, 1))
        self.assertFalse(self.wl.is_watched("Ancient Tomb"))
        self.assertEqual(self.wl.target_hits(self.db), [])   # 1.21 is above the new 1.00 target

    def test_cards_you_watch_yourself_keep_note_and_above_alert(self):
        self.wl.add(self.db, "Mox Opal", note="my spec")
        self.wl.set_target("Mox Opal", above=80.0)
        shopping_targets.sync(self.wl, self.db, {"Mox Opal": 55.0}, log=lambda *_: None)
        row = self.wl.conn.execute("SELECT note, target_above, target_below FROM watched WHERE name = 'Mox Opal'").fetchone()
        self.assertEqual(tuple(row), ("my spec", 80.0, 55.0))
        shopping_targets.sync(self.wl, self.db, {}, log=lambda *_: None)
        self.assertTrue(self.wl.is_watched("Mox Opal"))   # not removed: you added it, not the shopping list
        row = self.wl.conn.execute("SELECT target_above, target_below FROM watched WHERE name = 'Mox Opal'").fetchone()
        self.assertEqual(tuple(row), (80.0, None))         # its shopping alert is cleared, yours stays


if __name__ == "__main__":
    unittest.main()
