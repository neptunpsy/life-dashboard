"""
Holt Termine aus iCal-Adressen (z. B. Google Calendar) und schreibt sie in Supabase
(user_state, module_key="calendar").

Einmalig installieren:
    python -m pip install icalendar recurring-ical-events requests tzdata
Starten:
    python sync_calendar.py
Diese Datei NICHT auf GitHub hochladen (enthaelt Passwort und geheime Kalender-Links).
"""
import datetime as dt
import json
import os
from zoneinfo import ZoneInfo

import requests
import recurring_ical_events
from icalendar import Calendar

# ---------------- EINSTELLUNGEN ----------------
SUPABASE_URL = os.environ.get("SUPABASE_URL", "https://fzeqivpipppvpmgiatwq.supabase.co")
ANON_KEY = os.environ.get("ANON_KEY", "HIER_DEN_ANON_KEY")
EMAIL = os.environ.get("APP_EMAIL", "HIER_DEINE_EMAIL")
PASSWORD = os.environ.get("APP_PASSWORD", "HIER_DEIN_PASSWORT")

CALENDARS = json.loads(os.environ["ICAL_URLS"]) if os.environ.get("ICAL_URLS") else {
    "Privat": "https://calendar.google.com/calendar/ical/DEINE_ADRESSE/basic.ics",
}
DAYS_BACK = 35
DAYS_AHEAD = 60
TZ = ZoneInfo("Europe/Zurich")
# -----------------------------------------------


def to_local(v):
    if isinstance(v, dt.datetime):
        if v.tzinfo is None:
            v = v.replace(tzinfo=TZ)
        return v.astimezone(TZ)
    return v


def collect_events():
    now_local = dt.datetime.now(TZ)
    start_bound = (now_local - dt.timedelta(days=DAYS_BACK)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    end_bound = (now_local + dt.timedelta(days=DAYS_AHEAD)).replace(
        hour=23, minute=59, second=59, microsecond=0
    )

    events = []
    for name, url in CALENDARS.items():
        if not url or "DEINE_ADRESSE" in url:
            print(f"WARNUNG: Kalender '{name}' hat keine gueltige URL – uebersprungen.")
            continue
        r = requests.get(url, timeout=30)
        r.raise_for_status()
        cal = Calendar.from_ical(r.content)

        count_cal = 0
        for ev in recurring_ical_events.of(cal).between(start_bound, end_bound):
            if str(ev.get("STATUS", "")).upper() == "CANCELLED":
                continue
            s = ev["DTSTART"].dt
            e = ev["DTEND"].dt if ev.get("DTEND") else s
            all_day = not isinstance(s, dt.datetime)
            if all_day:
                last = e - dt.timedelta(days=1) if (isinstance(e, dt.date) and e > s) else s
                start_s, end_s = s.isoformat(), last.isoformat()
            else:
                start_s, end_s = to_local(s).isoformat(), to_local(e).isoformat()

            events.append({
                "id": f"{ev.get('UID')}|{start_s}",
                "title": str(ev.get("SUMMARY", "(ohne Titel)")),
                "start": start_s,
                "end": end_s,
                "allDay": all_day,
                "location": str(ev.get("LOCATION", "")),
                "cal": name,
            })
            count_cal += 1
        print(f"Kalender '{name}': {count_cal} Termine geladen.")

    events.sort(key=lambda x: x["start"])
    return events


def main():
    events = collect_events()
    now = dt.datetime.now(dt.timezone.utc).isoformat()

    r = requests.post(
        f"{SUPABASE_URL}/auth/v1/token?grant_type=password",
        headers={"apikey": ANON_KEY},
        json={"email": EMAIL, "password": PASSWORD},
        timeout=30,
    )
    r.raise_for_status()
    tok = r.json()

    row = {
        "user_id": tok["user"]["id"],
        "module_key": "calendar",
        "payload": {"synced": now, "events": events},
        "updated_at": now,
    }
    r = requests.post(
        f"{SUPABASE_URL}/rest/v1/user_state?on_conflict=user_id,module_key",
        headers={
            "apikey": ANON_KEY,
            "Authorization": "Bearer " + tok["access_token"],
            "Content-Type": "application/json",
            "Prefer": "resolution=merge-duplicates,return=minimal",
        },
        json=row,
        timeout=30,
    )
    r.raise_for_status()
    print(f"OK: {len(events)} Termine nach Supabase geschrieben.")


if __name__ == "__main__":
    main()
