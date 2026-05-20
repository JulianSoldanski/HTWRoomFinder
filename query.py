"""Quick CLI to find free rooms in the local SQLite DB.

Usage:
    python query.py free 2026-05-20 14:00 15:30
    python query.py free now            # uses current date/time, default 90 min window
    python query.py room "TA Gebäude A 002"   # dump all events for a room
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys

import db


def parse_when(args) -> tuple[dt.date, dt.time, dt.time]:
    if args.when == "now":
        now = dt.datetime.now()
        start = now.time().replace(second=0, microsecond=0)
        end = (now + dt.timedelta(minutes=90)).time().replace(second=0, microsecond=0)
        return now.date(), start, end
    d = dt.date.fromisoformat(args.when)
    start = dt.time.fromisoformat(args.start)
    end = dt.time.fromisoformat(args.end)
    return d, start, end


def event_occurs_on(ev: dict, day: dt.date) -> bool:
    """Decide whether an event row covers the given date.

    Honors date range, recurrence (weekly / biweekly / single / block),
    and the excluded_dates list.
    """
    if ev["date_from"]:
        if day < dt.date.fromisoformat(ev["date_from"]):
            return False
    if ev["date_to"]:
        if day > dt.date.fromisoformat(ev["date_to"]):
            return False
    if ev["weekday"] != day.isoweekday():
        return False
    if ev["excluded_dates"]:
        excluded = {dt.date.fromisoformat(s) for s in ev["excluded_dates"].split(",") if s}
        if day in excluded:
            return False

    rec = ev["recurrence"]
    if rec == "weekly" or rec == "single":
        return True
    if rec == "block":
        # block events typically run every weekday in the range; weekday check
        # above already constrains it.
        return True
    if rec == "biweekly":
        if not ev["date_from"]:
            return True
        start = dt.date.fromisoformat(ev["date_from"])
        # bi-weekly relative to the first scheduled day
        delta_days = (day - start).days
        return delta_days >= 0 and (delta_days // 7) % 2 == 0
    return True


def cmd_free(args) -> None:
    day, start, end = parse_when(args)
    weekday = day.isoweekday()
    weekday_de = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag",
                  "Samstag", "Sonntag"][weekday - 1]

    with db.connect() as conn:
        conn.row_factory = lambda c, row: {d[0]: row[i] for i, d in enumerate(c.description)}
        rooms = conn.execute(
            "SELECT rgid, name FROM rooms"
            + (" WHERE name LIKE ?" if args.prefix else "")
            + " ORDER BY name",
            ((args.prefix + "%",) if args.prefix else ()),
        ).fetchall()

        free = []
        for room in rooms:
            events = conn.execute(
                "SELECT * FROM events WHERE rgid = ? AND weekday = ?",
                (room["rgid"], weekday),
            ).fetchall()
            conflict = False
            for ev in events:
                if not event_occurs_on(ev, day):
                    continue
                ev_start = dt.time.fromisoformat(ev["start_time"])
                ev_end = dt.time.fromisoformat(ev["end_time"])
                # overlap test
                if ev_start < end and ev_end > start:
                    conflict = True
                    break
            if not conflict:
                free.append(room["name"])

    print(f"Free rooms on {day.isoformat()} ({weekday_de}) {start}–{end}: {len(free)}")
    for name in free:
        print(f"  {name}")


def cmd_room(args) -> None:
    with db.connect() as conn:
        conn.row_factory = lambda c, row: {d[0]: row[i] for i, d in enumerate(c.description)}
        room = conn.execute("SELECT * FROM rooms WHERE name = ?", (args.name,)).fetchone()
        if not room:
            row = conn.execute("SELECT * FROM rooms WHERE name LIKE ? LIMIT 1",
                               (f"%{args.name}%",)).fetchone()
            if not row:
                print(f"No room matching {args.name!r}", file=sys.stderr)
                sys.exit(1)
            room = row
        events = conn.execute(
            "SELECT * FROM events WHERE rgid = ? "
            "ORDER BY weekday, start_time, date_from",
            (room["rgid"],),
        ).fetchall()

    print(f"{room['name']}  (rgid={room['rgid']}, {room.get('room_type') or '?'})")
    print(f"{len(events)} events")
    weekday_names = ["", "Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
    for e in events:
        excl = f"  excl: {e['excluded_dates']}" if e["excluded_dates"] else ""
        print(f"  {weekday_names[e['weekday']]} {e['start_time']}–{e['end_time']}  "
              f"{e['recurrence']:<8}  {e['date_from']}..{e['date_to']}  "
              f"{e['title']}{excl}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    p_free = sub.add_parser("free", help="List free rooms at a given time.")
    p_free.add_argument("when", help='ISO date (YYYY-MM-DD) or the literal "now".')
    p_free.add_argument("start", nargs="?", default="00:00",
                        help="Start time HH:MM (ignored if when=now).")
    p_free.add_argument("end", nargs="?", default="23:59",
                        help="End time HH:MM (ignored if when=now).")
    p_free.add_argument("--prefix", default="TA",
                        help='Only rooms with this name prefix (default: "TA").')
    p_free.set_defaults(func=cmd_free)

    p_room = sub.add_parser("room", help="Dump all events for a single room.")
    p_room.add_argument("name", help="Exact or partial room name.")
    p_room.set_defaults(func=cmd_room)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
