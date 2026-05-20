# HTW RoomFinder

Find a free room at HTW Berlin.

This is a tiny personal tool that scrapes the public HTW LSF schedule into a
local SQLite database and serves a small web UI that lists which rooms are
currently free, ordered by how long they will stay free.

![scope: TA campus by default — easy to broaden]

## What it does

1. **Scrape rooms** — pulls the room directory from LSF.
2. **Scrape metadata** — visits each building page to read the
   *Zusatzbezeichnung* per room (Seminarraum, Büroraum, Hör-/Lehrsaal …).
3. **Scrape schedules** — fetches the weekly schedule for every relevant room.
4. **Web UI** — Flask app that shows free rooms for today, tomorrow, or the
   day after, sorted by free-duration descending.

Filtering and sorting in the UI:

- Only "teaching"-style rooms are shown (Seminarraum, Hör-/Lehrsaal,
  Übungsraum, Mehrzweck-/Medienunterrichtsraum). The allowlist lives at
  the top of [`app.py`](app.py) and is one edit away from being just
  `{"Seminarraum"}`.
- Rooms with no events in the database at all are tagged "keine Daten" and
  pushed to the bottom in grey — they might still be in use even though
  LSF lists no schedule for them.

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

## Populating the database

Run these once (and again whenever the semester rolls over). Each step is
idempotent.

```bash
python scrape.py rooms     # populate the rooms table
python scrape.py meta      # add Zusatzbezeichnung from each building page
python scrape.py events    # fetch this week's schedules
# or just:
python scrape.py all
```

By default everything is scoped to buildings whose names start with `TA`
(the Wilhelminenhof campus). Pass `--prefix ""` to walk the entire LSF
directory, or `--prefix Marktstraße` etc. for other campuses.

Other flags:

- `--delay 0.8` — sleep between requests (be nice to LSF).
- `--limit N` — for testing; only fetches N rooms.
- `--week 21_2026` — explicit ISO week (defaults to current).

## Running the UI

Local dev (Flask, queries SQLite directly):

```bash
python app.py             # listens on http://127.0.0.1:8000
python app.py --port 9000 # custom port
```

Open the URL, click *Heute / Morgen / Übermorgen* to switch days.

For today, "free" is computed from the current wall-clock time. For future
days it's computed from 00:00, so you see the full day's free window per
room.

## Publishing to GitHub Pages

The `docs/` folder is a self-contained static site. It loads a single
`docs/data.json` snapshot and does all of the "is this room free right now"
logic client-side in JS — no server needed.

`docs/data.json` is rebuilt from the local SQLite DB by `build.py`, which
applies the same room-type allowlist as `app.py` and **strips the
`lecturer` column** (DSGVO — see [Caveats](#caveats)).

Deploy flow (manual — no Action):

```bash
python scrape.py all    # refresh the local DB (data/htw.db, gitignored)
python build.py         # write docs/data.json from the DB, sans lecturer
git add docs/data.json
git commit -m "data refresh"
git push
```

Then in the repo on GitHub: *Settings → Pages → Source: main / docs*.

To preview the static site locally before pushing:

```bash
python -m http.server -d docs 8765
# open http://127.0.0.1:8765
```

(`fetch("data.json")` won't work from `file://`, hence the small server.)

## CLI queries

There's also a small CLI for quick lookups without the web UI:

```bash
python query.py free now                       # free in the next 90 minutes
python query.py free 2026-05-21 10:00 12:00    # explicit date + window
python query.py room "TA Gebäude A 002"        # dump a room's schedule
```

## Files

- [`scrape.py`](scrape.py) — three subcommands: `rooms`, `meta`, `events`, `all`.
- [`parse.py`](parse.py) — HTML parsing of the LSF popup, building pages, and
  schedule list views.
- [`db.py`](db.py) — SQLite schema + helpers. DB lives at `data/htw.db`.
- [`query.py`](query.py) — CLI for free-room and per-room queries.
- [`app.py`](app.py) — Flask web UI for local dev.
- [`build.py`](build.py) — DB → `docs/data.json` exporter (strips lecturer).
- [`docs/`](docs/) — static site for GitHub Pages: `index.html`, `app.js`,
  generated `data.json`.

## Caveats

- Data is only as fresh as the last `scrape.py events` run.
- "Free" means no LSF-listed event overlaps. Ad-hoc bookings, exam blocks
  not in LSF, and the "keine Daten" rooms are all invisible to this tool.
- The scraper hits a publicly accessible read-only endpoint with a polite
  delay. Don't crank it down — this is a personal tool, not a service.
- **PII / DSGVO.** `data/htw.db` contains lecturer names from LSF — keep it
  out of git (`.gitignore` already does this). `build.py` drops that column
  before writing `docs/data.json`, but event titles still come from LSF
  verbatim and may include lecturer initials; skim a sample before
  publishing if you want to be extra careful.

## License

Personal project, no warranty. The scraped data belongs to HTW Berlin.
