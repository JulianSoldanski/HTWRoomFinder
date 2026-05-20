"""Build the static data.json for the GitHub Pages site.

Reads from data/htw.db, applies the same room-type allowlist as app.py,
strips PII (lecturer names — DSGVO), and writes docs/data.json. Run after
`python scrape.py all` and before `git push`.
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import db
from app import ROOM_TYPE_ALLOWLIST

OUT = Path(__file__).parent / "docs" / "data.json"
PREFIX = "TA"


def main() -> None:
    placeholders = ",".join("?" * len(ROOM_TYPE_ALLOWLIST))
    with db.connect() as conn:
        conn.row_factory = lambda c, row: {d[0]: row[i] for i, d in enumerate(c.description)}
        rooms = conn.execute(
            f"SELECT rgid, name, building, zusatzbezeichnung FROM rooms "
            f"WHERE zusatzbezeichnung IN ({placeholders}) "
            f"AND name LIKE ? ORDER BY name",
            [*ROOM_TYPE_ALLOWLIST, PREFIX + "%"],
        ).fetchall()

        for r in rooms:
            evs = conn.execute(
                # NOTE: lecturer is intentionally omitted (DSGVO).
                "SELECT weekday, start_time, end_time, recurrence, "
                "       date_from, date_to, excluded_dates, title "
                "FROM events WHERE rgid = ? ORDER BY weekday, start_time",
                (r["rgid"],),
            ).fetchall()
            r["events"] = [
                {
                    "weekday": e["weekday"],
                    "start": e["start_time"],
                    "end": e["end_time"],
                    "recurrence": e["recurrence"],
                    "date_from": e["date_from"],
                    "date_to": e["date_to"],
                    "excluded": [s for s in (e["excluded_dates"] or "").split(",") if s],
                    "title": e["title"],
                }
                for e in evs
            ]

    payload = {
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "prefix": PREFIX,
        "rooms": [
            {
                "rgid": r["rgid"],
                "name": r["name"],
                "building": r["building"],
                "type": r["zusatzbezeichnung"],
                "events": r["events"],
            }
            for r in rooms
        ],
    }

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False))
    n_rooms = len(payload["rooms"])
    n_events = sum(len(r["events"]) for r in payload["rooms"])
    size_kb = OUT.stat().st_size / 1024
    print(f"Wrote {OUT} — {n_rooms} rooms, {n_events} events, {size_kb:.1f} KB")


if __name__ == "__main__":
    main()
