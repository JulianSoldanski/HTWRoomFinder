"""Scrape HTW Berlin LSF room schedules into the local SQLite database.

Usage:
    python scrape.py rooms                 # populate the rooms table
    python scrape.py meta                  # fill in Zusatzbezeichnung per room
    python scrape.py events                # fetch schedules for known rooms
    python scrape.py all                   # rooms, meta, then events

Flags:
    --prefix TA       Only scrape rooms whose name starts with this prefix
                      (default: TA). Use --prefix "" to scrape everything.
                      For `meta`, only buildings whose name starts with the
                      prefix are visited.
    --limit N         Only fetch this many rooms (useful for testing).
    --delay SECONDS   Sleep between requests (default: 0.8).
    --week W_YYYY     Week to query (default: current ISO week, e.g. 21_2026).
                      The list view returns all semester events regardless,
                      but a valid in-semester week is required for the page
                      to render.

`events` skips rooms whose Zusatzbezeichnung is "Büroraum" (offices have no
public schedule). Run `meta` first to populate that column.
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys
import time
from urllib.parse import urlencode

import requests

import db
import parse as parser_

BASE = "https://lsf.htw-berlin.de/qisserver/rds"

ROOM_LIST_PARAMS = {
    "state": "change",
    "type": "6",
    "moduleParameter": "raumSelect",
    "nextdir": "change",
    "next": "SearchSelect.vm",
    "target": "raumSearch",
    "subdir": "raum",
    "init": "y",
    "source": ("state=change&type=5&moduleParameter=raumSearch&nextdir=change"
               "&next=search.vm&subdir=raum&_form=display&topitem=facilities"
               "&subitem=search&function=nologgedin&field=dtxt"),
    "targetfield": "dtxt",
    "_form": "display",
}

BUILDING_LIST_PARAMS = {
    "state": "change",
    "type": "6",
    "moduleParameter": "gebaeudeSelect",
    "nextdir": "change",
    "next": "SearchSelect.vm",
    "target": "gebaeudeSearch",
    "subdir": "gebaeude",
    "init": "y",
    "_form": "display",
}


def session() -> requests.Session:
    s = requests.Session()
    s.headers.update({
        "User-Agent": "HTWRoomFinder/0.1 (personal project; contact via github)",
        "Accept-Language": "de,en;q=0.8",
    })
    return s


def current_iso_week() -> str:
    today = dt.date.today()
    year, week, _ = today.isocalendar()
    return f"{week}_{year}"


def fetch_room_list(s: requests.Session) -> list[dict]:
    url = f"{BASE}?{urlencode(ROOM_LIST_PARAMS)}"
    r = s.get(url, timeout=30)
    r.raise_for_status()
    return parser_.parse_room_list(r.text)


def fetch_building_list(s: requests.Session) -> list[dict]:
    url = f"{BASE}?{urlencode(BUILDING_LIST_PARAMS)}"
    r = s.get(url, timeout=30)
    r.raise_for_status()
    return parser_.parse_building_list(r.text)


def fetch_building_rooms(s: requests.Session, gebid: int) -> list[dict]:
    params = {
        "state": "verpublish",
        "status": "init",
        "vmfile": "no",
        "moduleCall": "webInfo",
        "publishConfFile": "webInfoGeb",
        "publishSubDir": "gebaeude",
        "k_gebaeude.gebid": str(gebid),
        "expand": "Räume",
    }
    r = s.get(BASE, params=params, timeout=30)
    r.raise_for_status()
    return parser_.parse_building_rooms(r.text)


def fetch_room_schedule(s: requests.Session, rgid: int, week: str) -> str:
    params = {
        "state": "wplan",
        "raum.rgid": str(rgid),
        "week": week,
        "act": "Raum",
        "pool": "Raum",
        "show": "liste",
        "P.vx": "lang",
        "P.subc": "plan",
    }
    r = s.get(BASE, params=params, timeout=30)
    r.raise_for_status()
    return r.text


def building_of(name: str) -> str | None:
    # "TA Gebäude A 002 - TA Gebäude A" -> "TA Gebäude A"
    if " - " in name:
        return name.split(" - ", 1)[1].strip()
    parts = name.split()
    return parts[0] if parts else None


def cmd_rooms(args: argparse.Namespace) -> None:
    s = session()
    print("Fetching room list…", flush=True)
    rooms = fetch_room_list(s)
    print(f"  found {len(rooms)} rooms total", flush=True)

    if args.prefix:
        rooms = [r for r in rooms if r["name"].startswith(args.prefix)]
        print(f"  filtered to {len(rooms)} rooms starting with {args.prefix!r}", flush=True)

    now = dt.datetime.now().isoformat(timespec="seconds")
    with db.connect() as conn:
        for r in rooms:
            db.upsert_room(conn, r["rgid"], r["name"],
                           building_of(r["name"]), None, now)
        conn.commit()
    print(f"  wrote {len(rooms)} rooms to {db.DB_PATH}")


def cmd_meta(args: argparse.Namespace) -> None:
    s = session()
    print("Fetching building list…", flush=True)
    buildings = fetch_building_list(s)
    print(f"  found {len(buildings)} buildings total", flush=True)

    if args.prefix:
        buildings = [b for b in buildings if b["name"].startswith(args.prefix)]
        print(f"  filtered to {len(buildings)} starting with {args.prefix!r}",
              flush=True)

    total_updated = 0
    total_seen = 0
    failures = 0
    with db.connect() as conn:
        for i, b in enumerate(buildings, 1):
            try:
                rooms = fetch_building_rooms(s, b["gebid"])
            except requests.RequestException as e:
                failures += 1
                print(f"  [{i:3d}/{len(buildings)}] {b['name']:30s} → ERROR {e}",
                      file=sys.stderr, flush=True)
                time.sleep(args.delay)
                continue

            updated = 0
            for r in rooms:
                total_seen += 1
                if db.update_room_zusatzbezeichnung(conn, r["rgid"], r["zusatz"]):
                    updated += 1
            conn.commit()
            total_updated += updated
            print(f"  [{i:3d}/{len(buildings)}] {b['name']:30s} "
                  f"→ {len(rooms):3d} rooms, {updated:3d} updated", flush=True)
            time.sleep(args.delay)

    print(f"\nDone: {total_updated} rooms updated "
          f"({total_seen} seen across building pages, {failures} failures).")


def cmd_events(args: argparse.Namespace) -> None:
    week = args.week or current_iso_week()
    s = session()

    where = []
    params: list = []
    if args.prefix:
        where.append("name LIKE ?")
        params.append(args.prefix + "%")
    # Skip office rooms — they have no public schedule. Rooms whose metadata
    # hasn't been scraped yet (zusatzbezeichnung IS NULL) are kept.
    where.append("(zusatzbezeichnung IS NULL OR zusatzbezeichnung != 'Büroraum')")
    sql = "SELECT rgid, name FROM rooms WHERE " + " AND ".join(where) + " ORDER BY name"

    with db.connect() as conn:
        cur = conn.execute(sql, params)
        rooms = cur.fetchall()

    if not rooms:
        print("No rooms in DB. Run `python scrape.py rooms` first.", file=sys.stderr)
        sys.exit(1)

    if args.limit:
        rooms = rooms[:args.limit]

    print(f"Scraping {len(rooms)} rooms (week={week}, delay={args.delay}s)…")
    total_events = 0
    failures = 0
    with db.connect() as conn:
        for i, (rgid, name) in enumerate(rooms, 1):
            try:
                html = fetch_room_schedule(s, rgid, week)
                room_name, room_type, events = parser_.parse_room_schedule(html, rgid)
                if room_type:
                    conn.execute(
                        "UPDATE rooms SET room_type = ? WHERE rgid = ?",
                        (room_type, rgid),
                    )
                db.replace_events(conn, rgid, events)
                conn.commit()
                total_events += len(events)
                print(f"  [{i:4d}/{len(rooms)}] {name:40s} → {len(events):3d} events",
                      flush=True)
            except requests.RequestException as e:
                failures += 1
                print(f"  [{i:4d}/{len(rooms)}] {name:40s} → ERROR {e}",
                      file=sys.stderr, flush=True)
            time.sleep(args.delay)
    print(f"\nDone: {total_events} events across {len(rooms) - failures} rooms "
          f"({failures} failures).")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--prefix", default="TA",
                        help='Only rooms whose name starts with this (default: "TA").')
    common.add_argument("--delay", type=float, default=0.8,
                        help="Seconds to sleep between requests (default: 0.8).")

    p_rooms = sub.add_parser("rooms", parents=[common], help="Populate the rooms table.")
    p_rooms.set_defaults(func=cmd_rooms)

    p_meta = sub.add_parser("meta", parents=[common],
                            help="Fill in Zusatzbezeichnung by walking building pages.")
    p_meta.set_defaults(func=cmd_meta)

    p_events = sub.add_parser("events", parents=[common], help="Fetch schedules.")
    p_events.add_argument("--limit", type=int, default=0,
                          help="Only fetch this many rooms (0 = all).")
    p_events.add_argument("--week", default=None,
                          help="Week to query, e.g. 21_2026 (default: current ISO week).")
    p_events.set_defaults(func=cmd_events)

    p_all = sub.add_parser("all", parents=[common], help="Run rooms, meta, then events.")
    p_all.add_argument("--limit", type=int, default=0)
    p_all.add_argument("--week", default=None)
    def _all(args):
        cmd_rooms(args)
        cmd_meta(args)
        cmd_events(args)
    p_all.set_defaults(func=_all)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
