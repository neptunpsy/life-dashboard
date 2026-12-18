"""
Erzeugt garmin.json fuer das Finanz-Dashboard (Tabs "Woche" und "Fortschritt").
Liest nur Daten, aendert nichts bei Garmin.

Installation:  py -m pip install garminconnect icalendar recurring-ical-events
Start:         py garmin_export.py
"""
import getpass, json, os, time
from datetime import date, datetime, timedelta

from garminconnect import Garmin

TAGE = int(os.environ.get("SYNC_TAGE", "84") or 84)   # Tage zurueck (84 = 12 Wochen); per Umgebungsvariable SYNC_TAGE aenderbar
ICS_URL = ""       # optional: geheime iCal-Adresse deines Google Kalenders (in Anfuehrungszeichen)
KALENDER_TAGE = 14 # so viele Tage voraus aus dem Kalender
STORE = os.path.expanduser("~/.garminconnect")
AUSGABE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "garmin.json")


def anmelden():
    try:
        api = Garmin()
        api.login(STORE)
        return api
    except Exception:
        email = os.environ.get("GARMIN_EMAIL", "").strip()
        pw = os.environ.get("GARMIN_PASSWORD", "")

        if email and pw:
            api = Garmin(email, pw)
            api.login()
            try:
                os.makedirs(STORE, exist_ok=True)
                api.garth.dump(STORE)
            except Exception:
                pass
            return api

        email = input("Garmin E-Mail: ")
        pw = getpass.getpass("Passwort: ")
        api = Garmin(email, pw, prompt_mfa=lambda: input("MFA-Code: "))
        api.login(STORE)
        return api

def sicher(fn, *a):
    """Ruft eine Garmin-Methode auf, gibt bei Fehlern None zurueck."""
    try:
        return fn(*a)
    except Exception as e:
        print("  Hinweis:", fn.__name__, "->", str(e)[:80])
        return None


def zahl(v, minimum=0):
    """Gibt v als ganze Zahl zurueck, sonst None (auch bei Platzhaltern wie -1)."""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return round(v) if v >= minimum else None


def sport(key):
    k = (key or "").lower()
    if "swim" in k: return "swim"
    if "run" in k: return "run"
    if "cycl" in k or "bik" in k or "ride" in k: return "bike"
    return "other"


def zonen(api, aid):
    """Sekunden pro Herzfrequenz-Zone 1 bis 5 (oder None)."""
    z = sicher(api.get_activity_hr_in_timezones, aid) if aid else None
    if not z:
        return None
    sek = [0] * 5
    for e in z:
        n = e.get("zoneNumber") or 0
        if 1 <= n <= 5:
            sek[n - 1] = round(e.get("secsInZone") or 0)
    return sek


def aktivitaeten(api, start, ende):
    out = []
    for x in sicher(api.get_activities_by_date, start.isoformat(), ende.isoformat()) or []:
        out.append({
            "datum": (x.get("startTimeLocal") or "")[:10],
            "sport": sport((x.get("activityType") or {}).get("typeKey")),
            "name": x.get("activityName") or "",
            "dauer_min": round((x.get("duration") or 0) / 60),
            "distanz_m": round(x.get("distance") or 0),
            "avg_hr": round(x.get("averageHR") or 0) or None,
            "avg_power": round(x.get("avgPower") or 0) or None,
            "np": round(x.get("normPower") or 0) or None,
            "load": round(x.get("activityTrainingLoad") or 0) or None,
            "id": x.get("activityId"),
            "max_hr": round(x.get("maxHR") or 0) or None,
            "max_power": round(x.get("maxPower") or 0) or None,
            "kalorien": round(x.get("calories") or 0) or None,
            "hoehenmeter_m": round(x.get("elevationGain") or 0) or None,
            "start": (x.get("startTimeLocal") or "")[:16],
            "vo2max": x.get("vO2MaxValue"),
            "training_effect": x.get("aerobicTrainingEffect"),
            "zonen": zonen(api, x.get("activityId")),
        })
    return sorted(out, key=lambda a: a["datum"])


def taeglich(api, tag):
    d = tag.isoformat()
    schlaf = sicher(api.get_sleep_data, d) or {}
    stats = sicher(api.get_stats, d) or {}
    hrv = sicher(api.get_hrv_data, d) or {}
    dto = schlaf.get("dailySleepDTO") or {}
    s = dto.get("sleepTimeSeconds")
    score = ((dto.get("sleepScores") or {}).get("overall") or {}).get("value")
    return {
        "datum": d,
        "schlaf_h": round(s / 3600, 1) if s else None,
        "schlaf_score": zahl(score),
        "ruhepuls": stats.get("restingHeartRate"),
        "hrv": (hrv.get("hrvSummary") or {}).get("lastNightAvg"),
        "bb_max": zahl(stats.get("bodyBatteryHighestValue")),
        "stress": zahl(stats.get("averageStressLevel")),
        "schritte": zahl(stats.get("totalSteps")),
    }


def kalender():
    if not ICS_URL:
        return None
    import urllib.request
    import icalendar, recurring_ical_events
    with urllib.request.urlopen(ICS_URL, timeout=30) as r:
        cal = icalendar.Calendar.from_ical(r.read())
    heute = date.today()
    ev = recurring_ical_events.of(cal).between(heute - timedelta(days=TAGE), heute + timedelta(days=KALENDER_TAGE))
    out = []
    for e in ev:
        s, z = e.get("DTSTART").dt, e.get("DTEND").dt
        ganz = not isinstance(s, datetime)
        if not ganz:
            s, z = s.astimezone(), z.astimezone()
        out.append({
            "titel": str(e.get("SUMMARY", "")),
            "start": s.strftime("%Y-%m-%dT%H:%M") if not ganz else s.isoformat(),
            "ende": z.strftime("%Y-%m-%dT%H:%M") if not ganz else z.isoformat(),
            "ganztag": ganz,
            "ort": str(e.get("LOCATION", "")),
        })
    return sorted(out, key=lambda e: e["start"])


def main():
    api = anmelden()
    heute = date.today()
    start = heute - timedelta(days=TAGE)
    print("Lade Aktivitaeten und Herzfrequenz-Zonen ...")
    akt = aktivitaeten(api, start, heute)
    print("Lade Tageswerte (kann 1 bis 2 Minuten dauern) ...")
    tage = []
    for i in range(TAGE, -1, -1):
        tage.append(taeglich(api, heute - timedelta(days=i)))
        time.sleep(0.2)
    daten = {"erzeugt": datetime.now().isoformat(timespec="minutes"),
             "aktivitaeten": akt, "taeglich": tage}
    kal = kalender()
    if kal is not None:
        daten["kalender"] = kal
    with open(AUSGABE, "w", encoding="utf-8") as f:
        json.dump(daten, f, ensure_ascii=False, indent=1)
    print(f"Fertig: {len(akt)} Aktivitaeten, {len(tage)} Tage, "
          f"{len(kal) if kal is not None else 'kein'} Kalendertermine -> {AUSGABE}")


if __name__ == "__main__":
    main()
