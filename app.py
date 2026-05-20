"""Tiny Flask UI: which rooms are free, sorted by how long they'll stay free.

Run with:
    python app.py            # listens on http://127.0.0.1:8000
    python app.py --port 9000
then open the printed URL. Use the day buttons to switch between
today / tomorrow / day after.
"""
from __future__ import annotations

import datetime as dt
from flask import Flask, render_template_string, request

import db
from query import event_occurs_on

END_OF_DAY = dt.time(23, 59)
DAY_LABELS = ["Heute", "Morgen", "Übermorgen"]
WEEKDAY_DE = ["Montag", "Dienstag", "Mittwoch", "Donnerstag",
              "Freitag", "Samstag", "Sonntag"]

# Only show rooms whose Zusatzbezeichnung is one of these. Trim to just
# {"Seminarraum"} for a stricter view; add types from the rooms table to
# broaden it. NULL (unknown) rooms are excluded — run `python scrape.py meta`
# to populate them.
ROOM_TYPE_ALLOWLIST = {
    "Seminarraum",
    "Medienunt.Unterrichtsr.",
    "Mehrzweckunterrichtsraum",
    "Hör-/Lehrsaal ansteigend",
    "Hör-/Lehrsaal ans.Ex.bühn",
    "Übungsraum",
}

app = Flask(__name__)


def _events_on(conn, rgid: int, day: dt.date) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM events WHERE rgid = ? AND weekday = ? "
        "ORDER BY start_time",
        (rgid, day.isoweekday()),
    ).fetchall()
    return [e for e in rows if event_occurs_on(e, day)]


def _free_info(events: list[dict], from_time: dt.time) -> dict | None:
    """Given a room's events for the day and a "current" time, decide whether
    the room is free now and for how long.

    Returns None if the room is currently busy. Otherwise returns
    {'free_until': time, 'free_minutes': int, 'next_event': dict | None}.
    """
    next_event = None
    for ev in events:
        ev_start = dt.time.fromisoformat(ev["start_time"])
        ev_end = dt.time.fromisoformat(ev["end_time"])
        if ev_start <= from_time < ev_end:
            return None  # currently busy
        if ev_start > from_time and next_event is None:
            next_event = ev

    free_until = (dt.time.fromisoformat(next_event["start_time"])
                  if next_event else END_OF_DAY)
    free_minutes = ((dt.datetime.combine(dt.date.today(), free_until)
                     - dt.datetime.combine(dt.date.today(), from_time))
                    .seconds // 60)
    return {
        "free_until": free_until,
        "free_minutes": free_minutes,
        "next_event": next_event,
    }


def compute_free_rooms(day: dt.date, from_time: dt.time,
                       prefix: str = "TA") -> list[dict]:
    placeholders = ",".join("?" * len(ROOM_TYPE_ALLOWLIST))
    sql = (
        "SELECT r.rgid, r.name, r.building, r.zusatzbezeichnung, "
        "       (SELECT COUNT(*) FROM events e WHERE e.rgid = r.rgid) AS event_count "
        "FROM rooms r "
        f"WHERE r.zusatzbezeichnung IN ({placeholders})"
    )
    params: list = list(ROOM_TYPE_ALLOWLIST)
    if prefix:
        sql += " AND r.name LIKE ?"
        params.append(prefix + "%")
    sql += " ORDER BY r.name"

    with db.connect() as conn:
        conn.row_factory = lambda c, row: {d[0]: row[i] for i, d in enumerate(c.description)}
        rooms = conn.execute(sql, params).fetchall()

        result = []
        for room in rooms:
            events = _events_on(conn, room["rgid"], day)
            info = _free_info(events, from_time)
            if info is None:
                continue
            # Rooms with no events at all in the DB are suspicious — could be
            # rooms that LSF never publishes a schedule for. Tag them so the UI
            # can demote and grey them.
            room["no_data"] = room["event_count"] == 0
            result.append({**room, **info})

    # Sort: rooms with data first (by free duration desc), no-data rooms last
    # (also by free duration desc among themselves).
    result.sort(key=lambda r: (r["no_data"], -r["free_minutes"]))
    return result


TEMPLATE = """<!doctype html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>HTW freie Räume</title>
<style>
  body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
         margin: 2rem auto; max-width: 900px; color: #222; padding: 0 1rem; }
  h1 { margin-bottom: 0.25rem; }
  .meta { color: #666; margin-bottom: 1.5rem; }
  .days { display: flex; gap: 0.5rem; margin-bottom: 1.5rem; flex-wrap: wrap; }
  .days a { padding: 0.5rem 1rem; border: 1px solid #ccc; border-radius: 6px;
            text-decoration: none; color: #222; background: #fafafa; }
  .days a.active { background: #1a73e8; color: white; border-color: #1a73e8; }
  table { width: 100%; border-collapse: collapse; }
  th, td { text-align: left; padding: 0.5rem 0.75rem; border-bottom: 1px solid #eee; }
  th { background: #f5f5f5; font-weight: 600; }
  tr:hover td { background: #fafafa; }
  .dur { font-variant-numeric: tabular-nums; white-space: nowrap; }
  .next { color: #666; font-size: 0.9em; }
  .empty { padding: 2rem; text-align: center; color: #888; }
  tr.nodata td { color: #aaa; }
  .tag { display: inline-block; font-size: 0.75em; padding: 0.05rem 0.4rem;
         border-radius: 999px; background: #eee; color: #777;
         margin-left: 0.4rem; vertical-align: middle; }

  /* Mobile: collapse each row into a stacked card. */
  @media (max-width: 640px) {
    body { margin: 1rem auto; padding: 0 0.75rem; }
    h1 { font-size: 1.4rem; }
    table, thead, tbody, tr, td { display: block; width: 100%; }
    thead { display: none; }
    tr { border: 1px solid #eee; border-radius: 8px; margin-bottom: 0.6rem;
         padding: 0.5rem 0.75rem; }
    tr:hover td { background: transparent; }
    td { border: none; padding: 0.15rem 0; }
    td.name { font-weight: 600; font-size: 1.05rem; }
    td:empty { display: none; }
    td[data-label]::before {
      content: attr(data-label) ": ";
      color: #888; font-size: 0.85em; margin-right: 0.25rem;
    }
    td.name::before { content: none; }
    .next { font-size: 0.85em; }
  }
</style>
</head>
<body>
<h1>Freie Räume</h1>
<div class="meta">
  {{ day_label }} · {{ day_iso }} ({{ weekday_de }}) · ab {{ from_time.strftime("%H:%M") }}
  · {{ rooms|length }} Räume frei
</div>
<div class="days">
  {% for i in range(3) %}
    <a href="?day={{ i }}" class="{% if i == offset %}active{% endif %}">
      {{ day_labels[i] }}
    </a>
  {% endfor %}
</div>
{% if rooms %}
<table>
  <thead>
    <tr>
      <th>Raum</th>
      <th>Gebäude</th>
      <th>Typ</th>
      <th class="dur">Frei bis</th>
      <th class="dur">Frei für</th>
      <th>Nächste Belegung</th>
    </tr>
  </thead>
  <tbody>
    {% for r in rooms %}
    <tr class="{% if r.no_data %}nodata{% endif %}">
      <td class="name">
        {{ r.name }}
        {% if r.no_data %}<span class="tag" title="In LSF sind für diesen Raum keine Veranstaltungen hinterlegt — kann trotzdem belegt sein.">keine Daten</span>{% endif %}
      </td>
      <td data-label="Gebäude">{{ r.building or "" }}</td>
      <td data-label="Typ">{{ r.zusatzbezeichnung or "" }}</td>
      <td class="dur" data-label="Frei bis">{{ r.free_until.strftime("%H:%M") }}</td>
      <td class="dur" data-label="Frei für">
        {% set h = r.free_minutes // 60 %}{% set m = r.free_minutes % 60 %}
        {% if h %}{{ h }}h {{ "%02d"|format(m) }}m{% else %}{{ m }}m{% endif %}
      </td>
      <td class="next" data-label="Nächste Belegung">
        {% if r.next_event %}
          {{ r.next_event.start_time[:5] }}–{{ r.next_event.end_time[:5] }}
          · {{ r.next_event.title }}
        {% else %}
          —
        {% endif %}
      </td>
    </tr>
    {% endfor %}
  </tbody>
</table>
{% else %}
<div class="empty">Keine freien Räume in diesem Zeitraum.</div>
{% endif %}
</body>
</html>
"""


@app.route("/")
def index():
    try:
        offset = int(request.args.get("day", 0))
    except ValueError:
        offset = 0
    offset = max(0, min(offset, 2))

    today = dt.date.today()
    day = today + dt.timedelta(days=offset)
    # For "today" use the current wall-clock time; for future days, start at
    # midnight so the user sees the full day's free windows.
    from_time = (dt.datetime.now().time().replace(second=0, microsecond=0)
                 if offset == 0 else dt.time(0, 0))

    rooms = compute_free_rooms(day, from_time)
    return render_template_string(
        TEMPLATE,
        rooms=rooms,
        offset=offset,
        day_labels=DAY_LABELS,
        day_label=DAY_LABELS[offset],
        day_iso=day.isoformat(),
        weekday_de=WEEKDAY_DE[day.isoweekday() - 1],
        from_time=from_time,
    )


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port", type=int, default=8000,
                   help="Port to listen on (default: 8000).")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--debug", action="store_true")
    a = p.parse_args()
    app.run(host=a.host, port=a.port, debug=a.debug)
