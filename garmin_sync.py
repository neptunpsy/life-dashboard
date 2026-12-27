"""
Garmin -> Supabase (user_state, module_key="body"). Laeuft auf deinem PC, weil Garmin Logins von Cloud-Servern oft sperrt.
Braucht garmin_export.py im selben Ordner (Login, Aktivitaeten und Zonen kommen von dort).

Installation:  py -m pip install garminconnect requests
Start:         py garmin_sync.py                      (holt nur die letzten Tage, dauert ca. 30 Sekunden)
               py garmin_sync.py --voll               (holt 84 Tage neu)
               py garmin_sync.py --import garmin.json (laedt deine bestehende garmin.json einmalig hoch)
Diese Datei NICHT auf GitHub hochladen (enthaelt Passwort).
"""
import json
import os
import sys
from datetime import date, datetime, timedelta

import requests
from datetime import timezone

from garmin_export import anmelden, aktivitaeten, sicher

# ---------------- EINSTELLUNGEN ----------------
SUPABASE_URL = os.environ.get("SUPABASE_URL", "https://fzeqivpipppvpmgiatwq.supabase.co")
ANON_KEY = os.environ.get("ANON_KEY", "HIER_DEN_ANON_KEY")
EMAIL = os.environ.get("APP_EMAIL", "HIER_DEINE_EMAIL")
PASSWORD = os.environ.get("APP_PASSWORD", "HIER_DEIN_PASSWORT")
TAGE_VOLL = 84      # bei --voll oder beim ersten Mal
TAGE_NEU = 5        # sonst nur die letzten Tage neu holen
BEHALTEN_TAGE = int(os.environ.get("BEHALTEN_TAGE", "1000"))  # aeltere Daten werden aus der Cloud entfernt  # HISTORIE_PATCH
# -----------------------------------------------


def hdr(jwt):
    return {"apikey": ANON_KEY, "Authorization": "Bearer " + jwt, "Content-Type": "application/json"}


def sb_login():
    r = requests.post(f"{SUPABASE_URL}/auth/v1/token?grant_type=password", headers={"apikey": ANON_KEY},
                      json={"email": EMAIL, "password": PASSWORD}, timeout=30)
    r.raise_for_status()
    t = r.json()
    return t["access_token"], t["user"]["id"]


def sb_get(jwt, uid):
    r = requests.get(f"{SUPABASE_URL}/rest/v1/user_state", headers=hdr(jwt), timeout=30,
                     params={"select": "payload", "user_id": f"eq.{uid}", "module_key": "eq.body"})
    r.raise_for_status()
    rows = r.json()
    return rows[0]["payload"] if rows else None


def sb_put(jwt, uid, payload):
    now = datetime.utcnow().isoformat() + "Z"
    h = hdr(jwt)
    h["Prefer"] = "resolution=merge-duplicates,return=minimal"
    r = requests.post(f"{SUPABASE_URL}/rest/v1/user_state?on_conflict=user_id,module_key", headers=h, timeout=30,
                      json={"user_id": uid, "module_key": "body", "payload": payload, "updated_at": now})
    r.raise_for_status()


def zeit(ms):
    """Garmin 'Local'-Zeitstempel (ms) -> 'YYYY-MM-DDTHH:MM'."""
    if not ms:
        return None
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M")


def stunden(sek):
    return round(sek / 3600, 2) if sek else None


def taeglich(api, tag):
    d = tag.isoformat()
    schlaf = sicher(api.get_sleep_data, d) or {}
    stats = sicher(api.get_stats, d) or {}
    hrv = sicher(api.get_hrv_data, d) or {}
    sd = schlaf.get("dailySleepDTO") or {}
    s = sd.get("sleepTimeSeconds")
    score = ((sd.get("sleepScores") or {}).get("overall") or {}).get("value")
    return {
        "datum": d,
        "schlaf_h": round(s / 3600, 1) if s else None,
        "schlaf_score": score,
        "tiefschlaf_h": stunden(sd.get("deepSleepSeconds")),
        "rem_h": stunden(sd.get("remSleepSeconds")),
        "einschlafen": zeit(sd.get("sleepStartTimestampLocal")),
        "aufwachen": zeit(sd.get("sleepEndTimestampLocal")),
        "ruhepuls": stats.get("restingHeartRate"),
        "hrv": (hrv.get("hrvSummary") or {}).get("lastNightAvg"),
        "schritte": stats.get("totalSteps"),
        "stress": stats.get("averageStressLevel"),
        "stress_max": stats.get("maxStressLevel"),
        "bb_max": stats.get("bodyBatteryHighestValue"),
        "bb_tief": stats.get("bodyBatteryLowestValue"),
        "distanz_m": stats.get("totalDistanceMeters"),
        "stockwerke": stats.get("floorsAscended"),
        "kalorien_aktiv": stats.get("activeKilocalories"),
        "kalorien_gesamt": stats.get("totalKilocalories"),
        "intensitaet_min": ((stats.get("moderateIntensityMinutes") or 0) + 2 * (stats.get("vigorousIntensityMinutes") or 0)) or None,
    }


def zusammenfuehren(alt, tage_neu, akt_neu, start, heute):
    """Neue Werte ueberschreiben alte, fehlende (None) Werte behalten den alten Stand."""
    t = {x["datum"]: x for x in alt.get("taeglich", [])}
    for x in tage_neu:
        old = t.get(x["datum"], {})
        t[x["datum"]] = {**old, **{k: v for k, v in x.items() if v is not None}}
    grenze = (heute - timedelta(days=BEHALTEN_TAGE)).isoformat()
    taeglich_neu = sorted((x for x in t.values() if x["datum"] >= grenze), key=lambda x: x["datum"])
    akt = [a for a in alt.get("aktivitaeten", []) if start.isoformat() > a["datum"] >= grenze] + akt_neu
    return {
        "erzeugt": datetime.now().isoformat(timespec="minutes"),
        "taeglich": taeglich_neu,
        "aktivitaeten": sorted(akt, key=lambda a: a["datum"]),
    }


def importieren(alt, neu):
    """Fuegt eine Export-Datei zu den Daten in Supabase hinzu: neue Werte ergaenzen oder ueberschreiben alte, fehlende bleiben
    erhalten, zusaetzliche Schluessel (z. B. 'messwerte') bleiben unveraendert."""
    out = dict(alt)
    grenze = (date.today() - timedelta(days=BEHALTEN_TAGE)).isoformat()
    t = {x["datum"]: x for x in alt.get("taeglich", [])}
    for x in neu.get("taeglich", []):
        t[x["datum"]] = {**t.get(x["datum"], {}), **{k: v for k, v in x.items() if v is not None}}
    out["taeglich"] = sorted((x for x in t.values() if x["datum"] >= grenze), key=lambda x: x["datum"])

    def schluessel(x):
        return (x.get("datum"), x.get("name"), x.get("dauer_min"), x.get("distanz_m"))
    a = {}
    for x in alt.get("aktivitaeten", []):
        a[schluessel(x)] = x
    for x in neu.get("aktivitaeten", []):
        a[schluessel(x)] = {**a.get(schluessel(x), {}), **{k: v for k, v in x.items() if v is not None}}
    out["aktivitaeten"] = sorted((x for x in a.values() if x["datum"] >= grenze), key=lambda x: x["datum"])
    out["erzeugt"] = datetime.now().isoformat(timespec="minutes")
    return out


def main():
    args = sys.argv[1:]
    jwt, uid = sb_login()
    if "--import" in args or "--import-ersetzen" in args:
        ersetzen = "--import-ersetzen" in args
        pfad = args[args.index("--import-ersetzen" if ersetzen else "--import") + 1]
        data = json.load(open(pfad, encoding="utf-8"))
        if ersetzen:
            sb_put(jwt, uid, data)
            print(f"OK: {len(data['taeglich'])} Tage, {len(data['aktivitaeten'])} Aktivitaeten hochgeladen (ersetzt).")
        else:
            gemischt = importieren(sb_get(jwt, uid) or {}, data)
            sb_put(jwt, uid, gemischt)
            print(f"OK: jetzt {len(gemischt['taeglich'])} Tage, {len(gemischt['aktivitaeten'])} Aktivitaeten in Supabase "
                  "(bestehende Daten ergaenzt, nichts ueberschrieben).")
        return
    alt = sb_get(jwt, uid) or {"taeglich": [], "aktivitaeten": []}
    voll = "--voll" in args
    tage_voll = TAGE_VOLL
    if voll:
        i = args.index("--voll")
        if i + 1 < len(args) and args[i + 1].isdigit():
            tage_voll = int(args[i + 1])
    wunsch = int(os.environ.get("SYNC_TAGE") or 0)
    tage = tage_voll if (voll or not alt["taeglich"]) else max(TAGE_NEU, wunsch)
    heute = date.today()
    start = heute - timedelta(days=tage)
    api = anmelden()
    print(f"Hole {tage} Tage von Garmin ...")
    akt_neu = aktivitaeten(api, start, heute)
    tage_neu = [taeglich(api, heute - timedelta(days=i)) for i in range(tage, -1, -1)]
    daten = zusammenfuehren(alt, tage_neu, akt_neu, start, heute)
    sb_put(jwt, uid, daten)
    print(f"OK: {len(daten['taeglich'])} Tage, {len(daten['aktivitaeten'])} Aktivitaeten in Supabase.")


if __name__ == "__main__":
    main()
