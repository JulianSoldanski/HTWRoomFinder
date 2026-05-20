"""HTML parsers for the HTW LSF room listing and room schedule pages."""
from __future__ import annotations

import re
from datetime import date, datetime
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup

from db import WEEKDAY_DE

RGID_RE = re.compile(r"raum\.rgid=(\d+)")
GEBID_RE = re.compile(r"gebaeude\.gebid=(\d+)")
PUBLISHID_RE = re.compile(r"publishid=(\d+)")
TIME_RE = re.compile(r"(\d{1,2}:\d{2})")
DATE_RE = re.compile(r"(\d{1,2}\.\d{1,2}\.\d{4})")


def parse_room_list(html: str) -> list[dict]:
    """Parse the room selection popup -> list of {rgid, name}.

    The popup contains anchors with `raum.rgid=NNN&...&text=<room-name>`.
    """
    soup = BeautifulSoup(html, "lxml")
    rooms: dict[int, str] = {}
    for a in soup.find_all("a", href=True):
        href = a["href"]
        m = RGID_RE.search(href)
        if not m:
            continue
        rgid = int(m.group(1))
        name = a.get_text(strip=True)
        if not name:
            continue
        if rgid not in rooms:
            rooms[rgid] = name
    return [{"rgid": k, "name": v} for k, v in rooms.items()]


def parse_building_list(html: str) -> list[dict]:
    """Parse the building selection popup -> list of {gebid, name}.

    The popup is noisy: a few entries (e.g. "TA Gebäude N 01") appear
    thousands of times with different gebids, evidently one per room rather
    than one per building. We dedupe by display name and keep the first gebid
    seen so the caller issues one HTTP request per real building.
    """
    soup = BeautifulSoup(html, "lxml")
    by_name: dict[str, int] = {}
    for a in soup.find_all("a", href=True):
        m = GEBID_RE.search(a["href"])
        if not m:
            continue
        name = a.get_text(strip=True)
        if not name:
            continue
        by_name.setdefault(name, int(m.group(1)))
    return [{"gebid": gebid, "name": name} for name, gebid in by_name.items()]


def parse_building_rooms(html: str) -> list[dict]:
    """Parse a building info page -> list of {rgid, kurz, beschreibung, zusatz}.

    The page contains a table with the headers ``Kurzbezeichnung``,
    ``Beschreibung`` and ``Zusatzbezeichnung``. Each row has an ``<a>`` linking
    to the room with ``raum.rgid=NNN``; we use that to recover the rgid.
    Rows without an rgid link are skipped (defensive — shouldn't happen).
    """
    soup = BeautifulSoup(html, "lxml")
    results: list[dict] = []
    for table in soup.find_all("table"):
        headers = [_clean(th.get_text()) for th in table.find_all("th")]
        if not headers:
            continue
        try:
            i_kurz = headers.index("Kurzbezeichnung")
            i_besch = headers.index("Beschreibung")
            i_zusatz = headers.index("Zusatzbezeichnung")
        except ValueError:
            continue

        for tr in table.find_all("tr"):
            tds = tr.find_all("td")
            if len(tds) != len(headers):
                continue
            rgid: int | None = None
            for a in tr.find_all("a", href=True):
                m = RGID_RE.search(a["href"])
                if m:
                    rgid = int(m.group(1))
                    break
            if rgid is None:
                continue
            results.append({
                "rgid": rgid,
                "kurz": _clean(tds[i_kurz].get_text()),
                "beschreibung": _clean(tds[i_besch].get_text()),
                "zusatz": _clean(tds[i_zusatz].get_text()) or None,
            })
    return results


def parse_de_date(s: str) -> str | None:
    """'21.04.2026' -> '2026-04-21'."""
    s = s.strip()
    if not s:
        return None
    try:
        return datetime.strptime(s, "%d.%m.%Y").date().isoformat()
    except ValueError:
        return None


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def normalize_recurrence(raw: str) -> str:
    raw = raw.lower()
    if "wöch" in raw or "woech" in raw:
        return "weekly"
    if "14" in raw or "tägl" in raw:
        return "biweekly"
    if "einzel" in raw:
        return "single"
    if "block" in raw:
        return "block"
    return raw.strip()


def parse_room_schedule(html: str, rgid: int) -> tuple[str | None, str | None, list[dict]]:
    """Parse the wplan list view (`show=liste&P.vx=lang`) into a list of events.

    Returns (room_name, room_type, events). The page often groups events under
    course `<h3>` headers, sometimes followed by a `Gruppe X` subheader, then a
    `<table>` of one or more occurrence rows. Each row's `Raum` column may or
    may not match the queried room; we only keep rows that link back to this
    `rgid`, so we don't accidentally store other rooms when a course occupies
    multiple rooms.
    """
    soup = BeautifulSoup(html, "lxml")

    room_name, room_type = _extract_room_header(soup)
    events: list[dict] = []

    current_title: str | None = None
    current_publishid: str | None = None
    current_group: str | None = None

    for node in soup.find_all(["h3", "table"]):
        if node.name == "h3":
            link = node.find("a")
            if link and "publishid" in link.get("href", ""):
                current_title = _clean(link.get_text())
                m = PUBLISHID_RE.search(link["href"])
                current_publishid = m.group(1) if m else None
                current_group = None
            else:
                # likely a "Gruppe X" sub-header
                current_group = _clean(node.get_text()) or None
            continue

        # table: only ones inside the schedule have the summary attribute
        summary = node.get("summary", "")
        if "Veranstaltungstermine" not in summary:
            continue
        if not current_title:
            continue

        for row in _extract_event_rows(node, rgid):
            row["title"] = current_title
            row["publishid"] = current_publishid
            row["group_label"] = current_group
            row["rgid"] = rgid
            events.append(row)

    return room_name, room_type, events


def _extract_room_header(soup: BeautifulSoup) -> tuple[str | None, str | None]:
    """Heuristic: the first big bold heading lists 'TA Gebäude A 002 • Seminarraum (Seminarraum)'."""
    for tag in soup.find_all(["b", "strong", "h2", "td"]):
        text = _clean(tag.get_text())
        if "•" in text and any(prefix in text for prefix in ("TA ", "EGZ", "WH ", "WBG")):
            name, _, rest = text.partition("•")
            room_type = rest.strip()
            # strip trailing "(Seminarraum)" duplicate
            room_type = re.sub(r"\s*\(.*\)\s*$", "", room_type).strip() or None
            return name.strip(), room_type
    return None, None


def _extract_event_rows(table, target_rgid: int) -> list[dict]:
    rows: list[dict] = []
    headers = [_clean(th.get_text()) for th in table.find_all("th")]
    if not headers:
        return rows

    for tr in table.find_all("tr"):
        tds = tr.find_all("td")
        if len(tds) != len(headers):
            continue
        cells = {headers[i]: tds[i] for i in range(len(headers))}

        # Only keep rows where the listed room matches the queried rgid.
        # Some courses occupy multiple rooms; we don't want to attribute the
        # whole row to our room unless it's actually this one.
        raum_cell = cells.get("Raum")
        if raum_cell and not _row_matches_room(raum_cell, target_rgid):
            continue

        weekday_de = _clean(cells.get("Tag").get_text()) if cells.get("Tag") else ""
        weekday = WEEKDAY_DE.get(weekday_de)
        if not weekday:
            continue

        times = TIME_RE.findall(cells.get("Zeit").get_text() if cells.get("Zeit") else "")
        if len(times) < 2:
            continue
        start_time, end_time = times[0], times[1]

        rhythm_text = _clean(cells.get("Rhythmus").get_text()) if cells.get("Rhythmus") else ""
        recurrence = normalize_recurrence(rhythm_text)

        dauer_text = cells.get("Dauer").get_text() if cells.get("Dauer") else ""
        date_matches = DATE_RE.findall(dauer_text)
        date_from = parse_de_date(date_matches[0]) if date_matches else None
        date_to = parse_de_date(date_matches[1]) if len(date_matches) > 1 else date_from

        excluded_cell = cells.get("fällt aus am")
        excluded_dates = []
        if excluded_cell:
            for m in DATE_RE.findall(excluded_cell.get_text()):
                iso = parse_de_date(m)
                if iso:
                    excluded_dates.append(iso)

        lecturer_cell = cells.get("Lehrperson")
        lecturer = _clean(lecturer_cell.get_text()) if lecturer_cell else None

        rows.append({
            "weekday": weekday,
            "start_time": start_time,
            "end_time": end_time,
            "recurrence": recurrence,
            "date_from": date_from,
            "date_to": date_to,
            "excluded_dates": ",".join(excluded_dates) if excluded_dates else None,
            "lecturer": lecturer or None,
        })
    return rows


def _row_matches_room(raum_cell, target_rgid: int) -> bool:
    """A Raum cell may contain multiple <a> entries (one per room used).
    Return True if any link references the rgid we requested.
    """
    links = raum_cell.find_all("a", href=True)
    if not links:
        return True  # no link at all → conservatively keep
    for a in links:
        m = RGID_RE.search(a["href"])
        if m and int(m.group(1)) == target_rgid:
            return True
    return False
