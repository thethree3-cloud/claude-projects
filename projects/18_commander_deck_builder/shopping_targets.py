"""Price alerts from the Card Scanner's shopping list, checked by the daily update.

The scanner page keeps your shopping list in your claude.ai account, which this
computer can't read. When Claude updates the scanner it saves the list here as
``data/scanner_artifact/want.json`` ({"cards": [{"n": name, "q": qty, "tp": target}, ...]}).
The daily update then copies every target into the watch list as a "below"
alert, so the digest's "Target prices reached" section reports hits.

Cards this adds are marked with the note "shopping list"; when a card leaves the
list (or loses its target) the watch entry is removed again. Cards you watch
yourself keep their own note and "above" alert; only their "below" alert is set.

    python shopping_targets.py            # sync now and print the result
"""

import json
from pathlib import Path

HERE = Path(__file__).parent
WANT = HERE / "data" / "scanner_artifact" / "want.json"
NOTE = "shopping list"
META = "shopping_targets"   # names whose "below" alert came from the shopping list


def load_targets(path=WANT):
    """``{card name: target price}`` from the saved shopping list; empty if there's none."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    out = {}
    for c in (data.get("cards") if isinstance(data, dict) else None) or []:
        try:
            name, tp = c.get("n"), c.get("tp")
            if isinstance(name, str) and tp is not None and float(tp) >= 0:
                out[name] = round(float(tp), 2)
        except (TypeError, ValueError, AttributeError):
            continue
    return out


def sync(wl, db, targets, log=print):
    """Make the watch list's "below" alerts match ``targets``. Returns (set, removed, unknown)."""
    done, unknown = 0, []
    for name, tp in targets.items():
        if not wl.is_watched(name):
            try:
                name = wl.add(db, name, note=NOTE)
            except LookupError:
                unknown.append(name)
                continue
        row = wl.conn.execute("SELECT target_above FROM watched WHERE name = ?", (name,)).fetchone()
        wl.set_target(name, above=row[0] if row else None, below=tp)
        done += 1
    removed = 0
    for (name,) in wl.conn.execute("SELECT name FROM watched WHERE note = ?", (NOTE,)).fetchall():
        if name not in targets:
            wl.remove(name)
            removed += 1
    # Cards you watch yourself: clear only the "below" alerts this sync set before.
    before = set(json.loads(wl.get_meta(META) or "[]"))
    for name in before - set(targets):
        row = wl.conn.execute("SELECT target_above FROM watched WHERE name = ?", (name,)).fetchone()
        if row:
            wl.set_target(name, above=row[0], below=None)
    wl.set_meta(META, json.dumps(sorted(set(targets) - set(unknown))))
    if unknown:
        log(f"shopping targets: no card matched {', '.join(unknown)}")
    return done, removed, unknown


def main():
    import card_db
    import watchlist
    db = card_db.open_db(log=lambda *_: None)
    wl = watchlist.WatchList()
    try:
        targets = load_targets()
        n, removed, _ = sync(wl, db, targets)
        print(f"{n} target{'s' if n != 1 else ''} set, {removed} removed.")
        for h in wl.target_hits(db):
            print(f"  HIT: {h['name']} {h['usd']:.2f} ({h['direction']} {h['target']:.2f})")
    finally:
        wl.close()


if __name__ == "__main__":
    main()
