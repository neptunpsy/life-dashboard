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
MESSWERTE_TAGE = int(os.environ.get("SYNC_MESSWERTE_TAGE", "365") or 365)  # Rueckblick fuer Gewicht, VO2max, FTP, Schwellenpuls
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

def sicher(fn, *a, **kw):
    """Ruft eine Garmin-Methode auf, gibt bei Fehlern None zurueck."""
    try:
        return fn(*a, **kw)
    except Exception as e:
        print("  Hinweis:", getattr(fn, "__name__", "?"), "->", str(e)[:80])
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


# ---------- Messwerte fuer das Leistungsjournal ----------
# Gewicht, VO2max (Velo/Laufen), FTP und Schwellenpuls. Alles optional: fehlt ein Wert oder eine
# Methode in deiner garminconnect-Version, wird er einfach uebersprungen (Hinweis in der Ausgabe).

def _datum(x):
    """Datum (YYYY-MM-DD) aus einem Garmin-Eintrag holen."""
    for k in ("calendarDate", "date", "from", "startDate", "summaryDate", "measurementDate"):
        v = x.get(k)
        if isinstance(v, str) and len(v) >= 10 and v[4] == "-":
            return v[:10]
    return None


def _reihe(obj):
    """(datum, wert)-Paare aus unterschiedlich geformten Garmin-Antworten ziehen."""
    if isinstance(obj, dict):
        for k in ("values", "data", "items"):
            if isinstance(obj.get(k), list):
                obj = obj[k]
                break
        else:
            obj = [obj]
    out = []
    for it in obj if isinstance(obj, list) else []:
        if not isinstance(it, dict):
            continue
        d, v = _datum(it), None
        for k in ("value", "functionalThresholdPower", "heartRate", "hearRate", "avg"):
            if it.get(k) is not None:
                v = it.get(k)
                break
        try:
            v = float(v)
        except (TypeError, ValueError):
            continue
        if d and v > 0:
            out.append((d, v))
    return out


def _aenderungen(paare, typ, nk=0):
    """Nur Werte uebernehmen, die sich gegenueber dem vorherigen geaendert haben."""
    out, letzter = [], None
    for d, v in sorted(set(paare)):
        v = round(v, nk) if nk else round(v)
        if v != letzter:
            out.append({"datum": d, "typ": typ, "wert": v})
            letzter = v
    return out


def gewicht(api, start, ende):
    r = sicher(api.get_weigh_ins, start.isoformat(), ende.isoformat()) or {}
    paare = []
    for s in r.get("dailyWeightSummaries") or []:
        m = s.get("latestWeight") or {}
        if not m and s.get("allWeightMetrics"):
            m = s["allWeightMetrics"][-1]
        paare.append((s.get("summaryDate") or m.get("calendarDate"), m.get("weight")))
    if not paare:
        for m in r.get("dateWeightList") or []:
            paare.append((m.get("calendarDate"), m.get("weight")))
    out = {}
    for d, w in paare:
        try:
            w = float(w)
        except (TypeError, ValueError):
            continue
        if w > 400:            # Garmin liefert Gramm
            w /= 1000
        if d and 20 < w < 400:
            out[d[:10]] = round(w, 1)
    return [{"datum": d, "typ": "weight", "wert": w} for d, w in sorted(out.items())]


def vo2max(api, start, ende):
    """VO2max Laufen ('generic') und Velo ('cycling'), woechentlich abgefragt."""
    tage, t = [], start
    while t <= ende:
        tage.append(t)
        t += timedelta(days=7)
    if tage[-1] != ende:
        tage.append(ende)
    paare = {"vo2_run": [], "vo2_bike": []}
    for t in tage:
        r = sicher(api.get_max_metrics, t.isoformat())
        for it in r if isinstance(r, list) else ([r] if isinstance(r, dict) else []):
            for key, typ in (("generic", "vo2_run"), ("cycling", "vo2_bike")):
                v = it.get(key) or {}
                wert = v.get("vo2MaxPreciseValue") or v.get("vo2MaxValue")
                try:
                    wert = float(wert)
                except (TypeError, ValueError):
                    continue
                if wert > 0:
                    paare[typ].append(((v.get("calendarDate") or t.isoformat())[:10], wert))
        time.sleep(0.2)
    return _aenderungen(paare["vo2_run"], "vo2_run", 1) + _aenderungen(paare["vo2_bike"], "vo2_bike", 1)


def ftp(api, start, ende):
    paare = []
    rng = getattr(api, "get_functional_threshold_power_range", None)
    if rng:
        paare = _reihe(sicher(rng, start.isoformat(), ende.isoformat(), sport="CYCLING", aggregation="daily"))
    if not paare and hasattr(api, "get_cycling_ftp"):
        r = sicher(api.get_cycling_ftp)
        paare = _reihe(r)
        if not paare:
            d = r[0] if isinstance(r, list) and r else r
            if isinstance(d, dict) and d.get("functionalThresholdPower"):
                paare = [(ende.isoformat(), float(d["functionalThresholdPower"]))]
    return _aenderungen(paare, "ftp")


def schwellenpuls(api, start, ende):
    """Schwellenpuls laut Garmin (Laktatschwelle, Laufen)."""
    f = getattr(api, "get_lactate_threshold", None)
    if not f:
        return []
    r = sicher(f, latest=False, start_date=start.isoformat(), end_date=ende.isoformat(), aggregation="daily")
    paare = _reihe((r or {}).get("heart_rate")) if isinstance(r, dict) else []
    if not paare:
        r = sicher(f, latest=True) or {}
        sh = r.get("speed_and_heart_rate") or {}
        if sh.get("heartRate"):
            paare = [((sh.get("calendarDate") or ende.isoformat())[:10], float(sh["heartRate"]))]
    return _aenderungen(paare, "lthr")


def messwerte(api, heute, tage=None):
    """tage: Rueckblick in Tagen (Standard: MESSWERTE_TAGE). Der laufende Sync nutzt wenige Tage."""
    start = heute - timedelta(days=tage or MESSWERTE_TAGE)
    out = []
    for fn in (gewicht, vo2max, ftp, schwellenpuls):
        try:
            teil = fn(api, start, heute)
        except Exception as e:
            print("  Hinweis:", fn.__name__, "->", str(e)[:80])
            teil = []
        print("  ", fn.__name__, ":", len(teil), "Werte")
        out += teil
    return out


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
    print("Lade Messwerte (Gewicht, VO2max, FTP, Schwellenpuls) ...")
    daten["messwerte"] = messwerte(api, heute)
    kal = kalender()
    if kal is not None:
        daten["kalender"] = kal
    with open(AUSGABE, "w", encoding="utf-8") as f:
        json.dump(daten, f, ensure_ascii=False, indent=1)
    print(f"Fertig: {len(akt)} Aktivitaeten, {len(tage)} Tage, {len(daten['messwerte'])} Messwerte, "
          f"{len(kal) if kal is not None else 'kein'} Kalendertermine -> {AUSGABE}")


if __name__ == "__main__":
    main()
