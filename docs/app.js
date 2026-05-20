"use strict";

const WEEKDAY_DE = ["Montag","Dienstag","Mittwoch","Donnerstag","Freitag","Samstag","Sonntag"];
const DAY_LABELS = ["Heute","Morgen","Übermorgen"];
const END_OF_DAY = 23 * 60 + 59;

// Local-timezone ISO date (avoid toISOString() which is UTC).
function isoDate(d){
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

// ISO weekday: 1 = Monday … 7 = Sunday.
function isoWeekday(d){
  return ((d.getDay() + 6) % 7) + 1;
}

function parseTime(s){
  const [h, m] = s.split(":").map(Number);
  return h * 60 + m;
}

function minToTime(min){
  const h = Math.floor(min / 60), m = min % 60;
  return `${String(h).padStart(2,"0")}:${String(m).padStart(2,"0")}`;
}

function fmtMinutes(min){
  const h = Math.floor(min / 60), m = min % 60;
  return h ? `${h}h ${String(m).padStart(2,"0")}m` : `${m}m`;
}

// Port of query.py:event_occurs_on. Decides whether one weekly/biweekly/
// single/block event row covers the given date.
function eventOccursOn(ev, date){
  const iso = isoDate(date);
  if (ev.date_from && iso < ev.date_from) return false;
  if (ev.date_to   && iso > ev.date_to)   return false;
  if (ev.weekday !== isoWeekday(date))    return false;
  if (ev.excluded && ev.excluded.includes(iso)) return false;
  if (ev.recurrence === "biweekly" && ev.date_from){
    const start = new Date(ev.date_from + "T00:00:00");
    const days = Math.floor((date - start) / 86400000);
    if (days < 0) return false;
    if (Math.floor(days / 7) % 2 !== 0) return false;
  }
  return true;
}

function computeFreeRooms(data, day, fromMinutes){
  const out = [];
  for (const r of data.rooms){
    const todays = r.events
      .filter(e => eventOccursOn(e, day))
      .sort((a, b) => parseTime(a.start) - parseTime(b.start));

    let busy = false, next = null;
    for (const e of todays){
      const s = parseTime(e.start), en = parseTime(e.end);
      if (s <= fromMinutes && fromMinutes < en){ busy = true; break; }
      if (s > fromMinutes && next === null) next = e;
    }
    if (busy) continue;

    const freeUntil = next ? parseTime(next.start) : END_OF_DAY;
    out.push({
      ...r,
      no_data: r.events.length === 0,
      free_until_min: freeUntil,
      free_minutes: freeUntil - fromMinutes,
      next_event: next,
    });
  }
  out.sort((a, b) => (a.no_data - b.no_data) || (b.free_minutes - a.free_minutes));
  return out;
}

function escapeHtml(s){
  return String(s).replace(/[&<>"']/g, c =>
    ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));
}

function getDayOffset(){
  const p = new URLSearchParams(location.search);
  const n = parseInt(p.get("day") || "0", 10);
  return Math.max(0, Math.min(2, isNaN(n) ? 0 : n));
}

function render(data, dayOffset){
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const day = new Date(today.getTime() + dayOffset * 86400000);

  let fromMinutes;
  if (dayOffset === 0){
    const now = new Date();
    fromMinutes = now.getHours() * 60 + now.getMinutes();
  } else {
    fromMinutes = 0;
  }

  const rooms = computeFreeRooms(data, day, fromMinutes);

  document.getElementById("meta").textContent =
    `${DAY_LABELS[dayOffset]} · ${isoDate(day)} (${WEEKDAY_DE[isoWeekday(day) - 1]}) · ab ${minToTime(fromMinutes)} · ${rooms.length} Räume frei`;

  for (const a of document.querySelectorAll(".days a")){
    a.classList.toggle("active", Number(a.dataset.day) === dayOffset);
  }

  const target = document.getElementById("content");
  if (rooms.length === 0){
    target.innerHTML = '<div class="empty">Keine freien Räume in diesem Zeitraum.</div>';
  } else {
    const rows = rooms.map(r => {
      const nextText = r.next_event
        ? `${r.next_event.start}–${r.next_event.end} · ${escapeHtml(r.next_event.title)}`
        : "—";
      const tag = r.no_data
        ? '<span class="tag" title="In LSF sind für diesen Raum keine Veranstaltungen hinterlegt — kann trotzdem belegt sein.">keine Daten</span>'
        : "";
      return `
        <tr class="${r.no_data ? 'nodata' : ''}">
          <td class="name">${escapeHtml(r.name)} ${tag}</td>
          <td data-label="Gebäude">${escapeHtml(r.building || "")}</td>
          <td data-label="Typ">${escapeHtml(r.type || "")}</td>
          <td class="dur" data-label="Frei bis">${minToTime(r.free_until_min)}</td>
          <td class="dur" data-label="Frei für">${fmtMinutes(r.free_minutes)}</td>
          <td class="next" data-label="Nächste Belegung">${nextText}</td>
        </tr>`;
    }).join("");
    target.innerHTML = `
      <table>
        <thead>
          <tr>
            <th>Raum</th><th>Gebäude</th><th>Typ</th>
            <th class="dur">Frei bis</th>
            <th class="dur">Frei für</th>
            <th>Nächste Belegung</th>
          </tr>
        </thead>
        <tbody>${rows}</tbody>
      </table>`;
  }

  document.getElementById("footer").textContent =
    `Daten erzeugt am ${data.generated_at}`;
}

async function main(){
  let data;
  try {
    const resp = await fetch("data.json", { cache: "no-cache" });
    if (!resp.ok) throw new Error(`data.json: ${resp.status} ${resp.statusText}`);
    data = await resp.json();
  } catch (e){
    document.getElementById("meta").textContent = "Fehler beim Laden der Daten.";
    document.getElementById("content").innerHTML =
      `<div class="empty">${escapeHtml(e.message)}</div>`;
    return;
  }
  render(data, getDayOffset());
}

main();
