"""
Holt Aufgaben aus Google Tasks und schreibt sie in Supabase (user_state, module_key="todo").
Das Dashboard (ToDo-Tab, Startseite) und spaeter die Uhr lesen sie von dort. Nur lesen, nichts wird in Google geaendert.

Alle Zugangsdaten kommen aus Umgebungsvariablen (GitHub-Secrets), in dieser Datei steht nichts Geheimes.
Benoetigt:  GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REFRESH_TOKEN   (Refresh-Token mit get_google_token.py holen)
            SUPABASE_URL, ANON_KEY, APP_EMAIL, APP_PASSWORD                 (dieselben wie beim Kalender-Sync)
Lokal testen:  python -m pip install requests   und dann   python sync_todo.py
"""
import datetime as dt
import os
import sys
import time

import requests

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
ANON_KEY = os.environ.get("ANON_KEY", "")
EMAIL = os.environ.get("APP_EMAIL", "")
PASSWORD = os.environ.get("APP_PASSWORD", "")
CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
REFRESH_TOKEN = os.environ.get("GOOGLE_REFRESH_TOKEN", "")

DONE_DAYS = 3        # erledigte Aufgaben der letzten N Tage mitnehmen
VERSUCHE = 3
API = "https://tasks.googleapis.com/tasks/v1"


def fehler(text):
    print("FEHLER: " + text)
    sys.exit(1)


def pruefe_einstellungen():
    fehlt = [n for n, v in [("SUPABASE_URL", SUPABASE_URL), ("ANON_KEY", ANON_KEY), ("APP_EMAIL", EMAIL), ("APP_PASSWORD", PASSWORD),
                            ("GOOGLE_CLIENT_ID", CLIENT_ID), ("GOOGLE_CLIENT_SECRET", CLIENT_SECRET), ("GOOGLE_REFRESH_TOKEN", REFRESH_TOKEN)] if not v]
    if fehlt:
        fehler("Diese Einstellungen (GitHub-Secrets) fehlen: " + ", ".join(fehlt))


def anfrage(methode, url, **kw):
    """HTTP mit ein paar Wiederholungen bei Netzwerkfehlern, 429 und 5xx. Gibt die Antwort zurueck."""
    letzte = None
    for versuch in range(1, VERSUCHE + 1):
        try:
            r = requests.request(methode, url, timeout=30, **kw)
            if r.status_code == 429 or r.status_code >= 500:
                letzte = "HTTP " + str(r.status_code)
            else:
                return r
        except requests.RequestException as exc:
            letzte = type(exc).__name__
        if versuch < VERSUCHE:
            time.sleep(3 * versuch)
    fehler("Keine Antwort von " + url.split("?")[0] + " (" + str(letzte) + ", " + str(VERSUCHE) + " Versuche).")


def google_zugang():
    r = anfrage("POST", "https://oauth2.googleapis.com/token", data={
        "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET, "refresh_token": REFRESH_TOKEN, "grant_type": "refresh_token"})
    if r.status_code != 200:
        try:
            code = r.json().get("error", "")
        except ValueError:
            code = ""
        hinweis = ""
        if code == "invalid_grant":
            hinweis = (" Das Refresh-Token ist abgelaufen oder widerrufen. Haeufigste Ursache: Der OAuth-Zustimmungsbildschirm steht auf 'Testing' "
                       "(Token laeuft nach 7 Tagen ab). In der Google Cloud Console auf 'In Produktion' stellen, dann get_google_token.py neu ausfuehren "
                       "und das Secret GOOGLE_REFRESH_TOKEN ersetzen.")
        elif code == "invalid_client":
            hinweis = " Client-ID oder Client-Secret stimmen nicht (GitHub-Secrets pruefen)."
        fehler("Google-Anmeldung fehlgeschlagen (HTTP " + str(r.status_code) + (", " + code if code else "") + ")." + hinweis)
    tok = r.json().get("access_token")
    if not tok:
        fehler("Google lieferte kein Zugangs-Token.")
    return tok


def google_seiten(tok, pfad, params):
    """Alle Seiten einer Google-Tasks-Liste abrufen."""
    out, token = [], None
    while True:
        p = dict(params, maxResults=100)
        if token:
            p["pageToken"] = token
        r = anfrage("GET", API + pfad, headers={"Authorization": "Bearer " + tok}, params=p)
        if r.status_code != 200:
            fehler("Google Tasks " + pfad + " antwortete mit HTTP " + str(r.status_code) + (" (Tasks API in der Cloud Console aktiviert?)" if r.status_code == 403 else "") + ".")
        j = r.json()
        out.extend(j.get("items", []))
        token = j.get("nextPageToken")
        if not token:
            return out


def umwandeln(item, liste):
    """Eine Google-Aufgabe in das kleine Format des Dashboards umwandeln."""
    titel = str(item.get("title", "")).strip()
    if not titel:
        return None
    due = str(item.get("due", ""))[:10]     # Google liefert nur ein Datum (Mitternacht UTC), keine Uhrzeit
    return {
        "id": item.get("id", ""),
        "list": liste["id"],
        "listTitle": liste["title"],
        "title": titel,
        "notes": str(item.get("notes", "")).strip()[:300],
        "due": due,
        "done": item.get("status") == "completed",
        "completed": str(item.get("completed", "")),
        "parent": item.get("parent", ""),
        "pos": item.get("position", ""),
        "link": item.get("webViewLink", ""),
    }


def hole_aufgaben():
    tok = google_zugang()
    listen = [{"id": l["id"], "title": l.get("title", "Aufgaben")} for l in google_seiten(tok, "/users/@me/lists", {})]
    seit = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=DONE_DAYS)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    aufgaben = []
    for l in listen:
        offen = google_seiten(tok, "/lists/" + l["id"] + "/tasks", {"showCompleted": "false", "showHidden": "false"})
        erledigt = google_seiten(tok, "/lists/" + l["id"] + "/tasks", {"showCompleted": "true", "showHidden": "true", "completedMin": seit})
        for it in offen + [x for x in erledigt if x.get("status") == "completed"]:
            t = umwandeln(it, l)
            if t:
                aufgaben.append(t)
        print("Liste '" + l["title"] + "': " + str(len(offen)) + " offen.")
    # Doppelte vermeiden (offene und erledigte Abfrage koennen sich ueberschneiden)
    gesehen, eindeutig = set(), []
    for t in aufgaben:
        if t["id"] in gesehen:
            continue
        gesehen.add(t["id"])
        eindeutig.append(t)
    return listen, eindeutig


def speichere(payload):
    r = anfrage("POST", SUPABASE_URL + "/auth/v1/token?grant_type=password", headers={"apikey": ANON_KEY}, json={"email": EMAIL, "password": PASSWORD})
    if r.status_code != 200:
        fehler("Supabase-Anmeldung fehlgeschlagen (HTTP " + str(r.status_code) + "). APP_EMAIL / APP_PASSWORD / ANON_KEY pruefen.")
    tok = r.json()
    jetzt = dt.datetime.now(dt.timezone.utc).isoformat()
    row = {"user_id": tok["user"]["id"], "module_key": "todo", "payload": payload, "updated_at": jetzt}
    r = anfrage("POST", SUPABASE_URL + "/rest/v1/user_state?on_conflict=user_id,module_key", headers={
        "apikey": ANON_KEY, "Authorization": "Bearer " + tok["access_token"], "Content-Type": "application/json",
        "Prefer": "resolution=merge-duplicates,return=minimal"}, json=row)
    if r.status_code >= 300:
        fehler("Supabase schreiben fehlgeschlagen (HTTP " + str(r.status_code) + ").")


def main():
    pruefe_einstellungen()
    listen, aufgaben = hole_aufgaben()      # bei jedem Google-Fehler Abbruch VOR dem Schreiben: der alte Stand bleibt erhalten
    payload = {"synced": dt.datetime.now(dt.timezone.utc).isoformat(), "lists": listen, "tasks": aufgaben}
    speichere(payload)
    offen = sum(1 for t in aufgaben if not t["done"])
    print("OK: " + str(offen) + " offene und " + str(len(aufgaben) - offen) + " kuerzlich erledigte Aufgaben nach Supabase geschrieben.")


if __name__ == "__main__":
    main()
