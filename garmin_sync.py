"""
Garmin -> Supabase (user_state, module_key="body"). Laeuft auf deinem PC, weil Garmin Logins von Cloud-Servern oft sperrt.
Braucht garmin_export.py im selben Ordner (Login, Aktivitaeten, Zonen und Messwerte kommen von dort).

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

from garmin_export import anmelden, aktivitaeten, sicher, messwerte

# ---------------- EINSTELLUNGEN ----------------
SUPABASE_URL = os.environ.get("SUPABASE_URL", "https://fzeqivpipppvpmgiatwq.supabase.co")
ANON_KEY = os.environ.get("ANON_KEY", "HIER_DEN_ANON_KEY")
EMAIL = os.environ.get("APP_EMAIL", "HIER_DEINE_EMAIL")
PASSWORD = os.environ.get("APP_PASSWORD", "HIER_DEIN_PASSWORT")
TAGE_VOLL = 84      # bei --voll oder beim ersten Mal
TAGE_NEU = 5        # sonst nur die letzten Tage neu holen
BEHALTEN_TAGE = 365 # aeltere Daten werden aus der Cloud entfernt
MESSWERTE_TAGE_VOLL = 365  # Gewicht, VO2max, FTP, Schwellenpuls: Rueckblick beim ersten Mal / bei --voll
MESSWERTE_TAGE_NEU = 14    # im laufenden Sync nur die letzten Tage
MESSWERTE_BEHALTEN_TAGE = 3 * 365
NUR_AENDERUNGEN = ("ftp", "vo2_run", "vo2_bike", "lthr")  # hier zaehlt nur, wann sich der Wert aendert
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


def taeglich(api, tag):
    d = tag.isoformat()
    schlaf = sicher(api.get_sleep_data, d) or {}
    stats = sicher(api.get_stats, d) or {}
    hrv = sicher(api.get_hrv_data, d) or {}
    s = (schlaf.get("dailySleepDTO") or {}).get("sleepTimeSeconds")
    return {
        "datum": d,
        "schlaf_h": round(s / 3600, 1) if s else None,
        "ruhepuls": stats.get("restingHeartRate"),
        "hrv": (hrv.get("hrvSummary") or {}).get("lastNightAvg"),
        "schritte": stats.get("totalSteps"),
        "stress": stats.get("averageStressLevel"),
        "bb_max": stats.get("bodyBatteryHighestValue"),
    }


def messwerte_zusammenfuehren(alt, neu, heute):
    """Neue Messwerte ergaenzen die alten (gleicher Tag und Typ: neu gewinnt).
    FTP, VO2max und Schwellenpuls werden nur bei Aenderung behalten, sonst entstuende jeden Tag ein gleicher Punkt."""
    m = {(x["datum"], x["typ"]): x for x in alt}
    for x in neu:
        m[(x["datum"], x["typ"])] = x
    grenze = (heute - timedelta(days=MESSWERTE_BEHALTEN_TAGE)).isoformat()
    out, letzter = [], {}
    for x in sorted(m.values(), key=lambda x: (x["typ"], x["datum"])):
        if x["datum"] < grenze:
            continue
        if x["typ"] in NUR_AENDERUNGEN and letzter.get(x["typ"]) == x["wert"]:
            continue
        letzter[x["typ"]] = x["wert"]
        out.append(x)
    return sorted(out, key=lambda x: (x["datum"], x["typ"]))


def zusammenfuehren(alt, tage_neu, akt_neu, start, heute, mess_neu=None):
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
        "messwerte": messwerte_zusammenfuehren(alt.get("messwerte", []), mess_neu or [], heute),
    }


def main():
    args = sys.argv[1:]
    jwt, uid = sb_login()
    if "--import" in args:
        data = json.load(open(args[args.index("--import") + 1], encoding="utf-8"))
        sb_put(jwt, uid, data)
        print(f"OK: {len(data['taeglich'])} Tage, {len(data['aktivitaeten'])} Aktivitaeten hochgeladen.")
        return
    alt = sb_get(jwt, uid) or {"taeglich": [], "aktivitaeten": []}
    voll = "--voll" in args or not alt["taeglich"]
    tage = TAGE_VOLL if voll else TAGE_NEU
    heute = date.today()
    start = heute - timedelta(days=tage)
    api = anmelden()
    print(f"Hole {tage} Tage von Garmin ...")
    akt_neu = aktivitaeten(api, start, heute)
    tage_neu = [taeglich(api, heute - timedelta(days=i)) for i in range(tage, -1, -1)]
    # Messwerte: beim ersten Mal (noch kein Eintrag "messwerte") oder bei --voll mit langem Rueckblick, sonst nur die letzten Tage
    mtage = MESSWERTE_TAGE_VOLL if (voll or "messwerte" not in alt) else MESSWERTE_TAGE_NEU
    try:
        mess_neu = messwerte(api, heute, mtage)
    except Exception as e:
        print("  Hinweis: Messwerte uebersprungen ->", str(e)[:80])
        mess_neu = []
    daten = zusammenfuehren(alt, tage_neu, akt_neu, start, heute, mess_neu)
    sb_put(jwt, uid, daten)
    print(f"OK: {len(daten['taeglich'])} Tage, {len(daten['aktivitaeten'])} Aktivitaeten, "
          f"{len(daten['messwerte'])} Messwerte in Supabase.")


if __name__ == "__main__":
    main()
