"""
Holt Termine aus iCal-Adressen (z. B. Google Calendar) und schreibt sie in Supabase
(user_state, module_key="calendar").

Einmalig installieren:
    python -m pip install icalendar recurring-ical-events requests tzdata
Starten:
    python sync_calendar.py
Diese Datei NICHT auf GitHub hochladen (enthaelt Passwort und geheime Kalender-Links).
"""
import ast
import datetime as dt
import json
import os
import re
import time
from urllib.parse import parse_qs, quote, urlparse
from zoneinfo import ZoneInfo

import requests
import recurring_ical_events
from icalendar import Calendar

# ---------------- EINSTELLUNGEN ----------------
SUPABASE_URL = os.environ.get("SUPABASE_URL", "https://fzeqivpipppvpmgiatwq.supabase.co")
ANON_KEY = os.environ.get("ANON_KEY", "HIER_DEN_ANON_KEY")
EMAIL = os.environ.get("APP_EMAIL", "HIER_DEINE_EMAIL")
PASSWORD = os.environ.get("APP_PASSWORD", "HIER_DEIN_PASSWORT")

DEFAULT_CALENDARS = {
    "Privat": "https://calendar.google.com/calendar/ical/DEINE_ADRESSE/basic.ics",
}
DAYS_BACK = int(os.environ.get("CAL_DAYS_BACK", "370"))  # Tage rueckwaerts (fuer Rueckblick und Analysen)
DAYS_AHEAD = 60
TZ = ZoneInfo("Europe/Zurich")
# -----------------------------------------------


def load_calendars():
    """Liest das Secret ICAL_URLS. Erlaubt sind:
    - JSON:        {"Privat": "https://.../basic.ics"}
    - Dict mit einfachen Anfuehrungszeichen: {'Privat': 'https://...'}
    - Zeilen:      Name=https://...   (oder nur eine URL pro Zeile)
    URLs werden nie ausgegeben."""
    raw = (os.environ.get("ICAL_URLS") or "").strip().lstrip("\ufeff")
    if not raw:
        return DEFAULT_CALENDARS
    data = None
    try:
        data = json.loads(raw)
    except ValueError:
        try:
            data = ast.literal_eval(raw)
        except Exception:
            data = None
    if isinstance(data, dict):
        cals = {str(k).strip(): str(v).strip() for k, v in data.items() if v}
    elif isinstance(data, str):
        cals = {"Privat": data.strip()}
    else:
        cals = {}
        zeilen = [z.strip() for z in raw.splitlines() if z.strip()]
        for i, zeile in enumerate(zeilen, 1):
            name, sep, url = zeile.partition("=")
            if sep and name.strip() and "://" not in name:
                cals[name.strip()] = url.strip()
            else:
                cals["Privat" if i == 1 else f"Kalender {i}"] = zeile
    cals = {k: re.sub(r"^webcal://", "https://", v, flags=re.I) for k, v in cals.items()}
    cals = {k: v for k, v in cals.items() if v.lower().startswith("http")}
    if not cals:
        raise SystemExit(
            'FEHLER: ICAL_URLS ist gesetzt, enthaelt aber keine gueltige Kalender-URL. '
            'Erwartet wird z. B. {"Privat": "https://calendar.google.com/calendar/ical/.../basic.ics"}. '
            'Bitte das GitHub-Secret ICAL_URLS pruefen.'
        )
    return cals


CALENDARS = load_calendars()


def to_local(v):
    if isinstance(v, dt.datetime):
        if v.tzinfo is None:
            v = v.replace(tzinfo=TZ)
        return v.astimezone(TZ)
    return v


HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "text/calendar, text/plain;q=0.9, */*;q=0.5",
}
VERSUCHE = 3
PAUSE = 3   # Sekunden, wird pro Versuch verdoppelt/verdreifacht


def clean_url(u):
    """Entfernt Leerzeichen, Zeilenumbrueche, unsichtbare Zeichen und Anfuehrungszeichen aus einer eingefuegten Adresse."""
    u = re.sub(r"[\s\u200b-\u200f\u2028\u2029\u2060\ufeff\u00a0]+", "", str(u))
    return u.strip("\"'<>,;")


def ungueltige_zeichen(u):
    return len(re.findall(r"[^A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]", u))


def gekuerzt(text, url):
    """Kurze, bereinigte Server-Antwort fuer das Log; Teile der Adresse (Schluessel) werden geschwaerzt."""
    t = " ".join((text or "").split())[:160]
    for teil in re.split(r"[?&=]", url)[1:]:
        if len(teil) >= 8:
            t = t.replace(teil, "***")
    return t


def fetch_ical(url):
    """Holt die Adresse bis zu VERSUCHE-mal. Gibt (Inhalt, None) oder (None, (Status, Antwort-Auszug)) zurueck."""
    letzte = (None, "")
    for versuch in range(1, VERSUCHE + 1):
        try:
            r = requests.get(url, headers=HEADERS, timeout=30)
            r.raise_for_status()
            return r.content, None
        except requests.RequestException as exc:
            resp = getattr(exc, "response", None)
            status = getattr(resp, "status_code", None)
            letzte = (status, gekuerzt(getattr(resp, "text", ""), url) if resp is not None else "")
            if status in (401, 403, 404):
                break   # Wiederholen bringt hier nichts
        if versuch < VERSUCHE:
            time.sleep(PAUSE * versuch)
    return None, letzte


def embed_zu_ical(url):
    """Google-Einbettungslink -> oeffentliche iCal-Adresse (klappt nur bei oeffentlichen Kalendern)."""
    src = (parse_qs(urlparse(url).query).get("src") or [""])[0]
    if not src:
        return None
    return "https://calendar.google.com/calendar/ical/" + quote(src, safe="") + "/public/basic.ics"


def collect_events():
    now_local = dt.datetime.now(TZ)
    start_bound = (now_local - dt.timedelta(days=DAYS_BACK)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    end_bound = (now_local + dt.timedelta(days=DAYS_AHEAD)).replace(
        hour=23, minute=59, second=59, microsecond=0
    )

    events = []
    failed = []
    for name, url in CALENDARS.items():
        if not url or "DEINE_ADRESSE" in url:
            print(f"WARNUNG: Kalender '{name}' hat keine gueltige URL – uebersprungen.")
            failed.append(name)
            continue
        umgewandelt = False
        if "/calendar/embed" in url:
            ical = embed_zu_ical(url)
            if not ical:
                print(f"FEHLER: Kalender '{name}': Einbettungslink ohne Kalender-ID – uebersprungen.")
                failed.append(name)
                continue
            print(f"HINWEIS: Kalender '{name}' ist ein Einbettungslink, versuche die oeffentliche iCal-Adresse.")
            url, umgewandelt = ical, True
        url = clean_url(url)
        schlecht = ungueltige_zeichen(url)
        if schlecht:
            print(f"HINWEIS: Die Adresse von '{name}' enthaelt {schlecht} ungueltige Zeichen (Laenge {len(url)}). Bitte neu einfuegen.")
        content, fehler = fetch_ical(url)
        if content is None:
            status, auszug = fehler
            print(f"FEHLER: Kalender '{name}' konnte nicht geladen werden "
                  f"({'HTTP ' + str(status) if status else 'Verbindungsfehler'}, {VERSUCHE} Versuche). Die URL wird aus Sicherheitsgruenden nicht ausgegeben.")
            if auszug:
                print(f"        Antwort des Servers (gekuerzt): {auszug}")
            if umgewandelt:
                print("        Der Kalender ist vermutlich nicht oeffentlich. Noetig ist die 'Geheime Adresse im iCal-Format' "
                      "(Google Kalender > Einstellungen des Kalenders > Kalender integrieren).")
            failed.append(name)
            continue
        if b"BEGIN:VCALENDAR" not in content[:4096]:
            print(f"FEHLER: Kalender '{name}' lieferte keine iCal-Daten (Login-Seite oder falscher Link). Kalender uebersprungen.")
            failed.append(name)
            continue
        cal = Calendar.from_ical(content)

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
    return events, failed


def main():
    events, failed = collect_events()
    now = dt.datetime.now(dt.timezone.utc).isoformat()

    r = requests.post(
        f"{SUPABASE_URL}/auth/v1/token?grant_type=password",
        headers={"apikey": ANON_KEY},
        json={"email": EMAIL, "password": PASSWORD},
        timeout=30,
    )
    r.raise_for_status()
    tok = r.json()

    if failed:
        try:
            g = requests.get(
                f"{SUPABASE_URL}/rest/v1/user_state",
                headers={"apikey": ANON_KEY, "Authorization": "Bearer " + tok["access_token"]},
                params={"select": "payload", "user_id": "eq." + tok["user"]["id"], "module_key": "eq.calendar"},
                timeout=30,
            )
            g.raise_for_status()
            rows = g.json()
            alt = (rows[0]["payload"] or {}).get("events", []) if rows else []
            for name in failed:
                behalten = [e for e in alt if e.get("cal") == name]
                events.extend(behalten)
                if behalten:
                    print(f"HINWEIS: Von '{name}' werden {len(behalten)} Termine vom letzten erfolgreichen Lauf behalten.")
            events.sort(key=lambda x: x["start"])
        except Exception:
            print("HINWEIS: Alte Termine konnten nicht gelesen werden; fehlgeschlagene Kalender fehlen vorerst.")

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
    if failed:
        # Daten der funktionierenden Kalender sind gespeichert; der rote Lauf soll auf das Problem hinweisen
        raise SystemExit("WARNUNG: Nicht geladen wurden: " + ", ".join(failed) + ". Bitte ICAL_URLS pruefen.")


if __name__ == "__main__":
    main()
