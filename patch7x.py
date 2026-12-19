#!/usr/bin/env python3
"""
patch7x.py  -  Assistent kann Termine anlegen (Aktion "event")

Was der Patch macht (nur index.html wird veraendert):
  1. Neue Aktion  {"type":"event", ...}: Gemini bereitet einen Termin vor, du bestaetigst per Knopf.
  2. Termine landen im eigenen Modul "assistant_events" (-> Supabase, wie die Notizen).
     Der Sync-Kalender ("calendar") wird vom Sync-Skript ueberschrieben und bleibt unberuehrt.
  3. Die eigenen Termine erscheinen im Kalender-Tab und in "Naechste Termine" (Start-Tab).
  4. Gemini bekommt die Termine der naechsten 3 Wochen (Titel + Zeit) als Kontext
     und den heutigen Wochentag, damit er Kollisionen vermeiden und "naechsten Freitag" richtig rechnen kann.
  5. In den Assistenten-Einstellungen (Zahnrad) stehen die angelegten Termine mit Loeschen-Knopf.

Aufruf:  python patch7x.py [pfad/zu/index.html]
Idempotent: ein zweiter Lauf aendert nichts. Bricht ohne Schreiben ab, wenn ein Anker nicht passt.
"""
import sys
from pathlib import Path

MARK = "EVENTS_V7X"


def find_index():
    if len(sys.argv) > 1:
        return Path(sys.argv[1])
    for p in (Path(__file__).resolve().parent / "index.html", Path.cwd() / "index.html"):
        if p.exists():
            return p
    sys.exit("index.html nicht gefunden (Pfad als Argument angeben).")


def main():
    path = find_index()
    raw = path.read_bytes().decode("utf-8")
    crlf = "\r\n" in raw
    src = raw.replace("\r\n", "\n")

    if MARK in src:
        print("patch7x: schon eingespielt, nichts zu tun.")
        return

    # Voraussetzung: Aktionssystem (Stimmung/Journal/Ausgabe/Notiz) ist vorhanden
    for need in ("function norm(a)", "data-ins-act", "async function runAction(n)", "function readNotes()"):
        if need not in src:
            sys.exit("patch7x: Voraussetzung fehlt (" + need + "). Zuerst die Assistenten-Version mit Aktionen einspielen.")

    def rep(old, new):
        nonlocal src
        n = src.count(old)
        if n != 1:
            sys.exit("patch7x: Anker %d-mal gefunden statt 1x, Abbruch ohne Aenderung:\n  %s" % (n, old[:90]))
        src = src.replace(old, new)

    # ---- 1. Kalender: eigene Termine zu den Sync-Terminen mischen -------------------------------
    rep(r'''function calData() { return readLocal("calendar", null); }''',
        r'''function calData() {
      const base = readLocal("calendar", null);   /* EVENTS_V7X */
      let mine = []; try { mine = readLocal("assistant_events", []) || []; } catch (e) {}
      mine = Array.isArray(mine) ? mine.filter(e => e && e.title && typeof e.start === "string") : [];
      if (!mine.length) return base;
      return Object.assign({}, base || {}, { events: ((base && Array.isArray(base.events)) ? base.events : []).concat(mine) });
    }''')

    # ---- 2. Insights: Terme-Zaehlung pro Tag nutzt die gemischten Termine -----------------------
    rep(r'''try { cal = readLocal("calendar", null); } catch (e) {}''',
        r'''try { cal = (typeof calData === "function") ? calData() : readLocal("calendar", null); } catch (e) {}''')

    # ---- 3. Hilfsfunktionen fuer eigene Termine --------------------------------------------------
    rep(r'''async function writeNotes(l) { writeLocal("assistant_notes", l); await Store.set("assistant_notes", l); }''',
        r'''async function writeNotes(l) { writeLocal("assistant_notes", l); await Store.set("assistant_notes", l); }

  // ---------- Termine: eigene Termine des Assistenten (getrennt vom Sync-Kalender) ----------
  function readEvents() { try { const l = readLocal("assistant_events", []); return Array.isArray(l) ? l.filter(e => e && e.title && typeof e.start === "string") : []; } catch (e) { return []; } }
  async function writeEvents(l) { writeLocal("assistant_events", l); await Store.set("assistant_events", l); }
  const pad2x = v => String(v).padStart(2, "0");
  const localIsoX = d => d.getFullYear() + "-" + pad2x(d.getMonth() + 1) + "-" + pad2x(d.getDate()) + "T" + pad2x(d.getHours()) + ":" + pad2x(d.getMinutes()) + ":00";
  function buildEvent(n) {
    const e = { id: "e" + Date.now().toString(36) + Math.random().toString(36).slice(2, 5), title: n.title, cal: "Assistent", allDay: !n.time };
    if (n.time) { e.start = n.date + "T" + n.time + ":00"; e.end = localIsoX(new Date(new Date(e.start).getTime() + n.dur * 6e4)); }
    else { e.start = n.date; e.end = n.date; }
    if (n.location) e.location = n.location;
    return e;
  }''')

    # ---- 4. Systemprompt: neue Aktion erklaeren --------------------------------------------------
    rep(r'''«merk dir»''', r'''«merk dir», «leg einen Termin an», «plane ein»''')
    rep(r'''nie in der Zukunft,''', r'''ausser bei Terminen nie in der Zukunft,''')
    rep("'" + r'''{"type":"note","text":"kurzer Merksatz"}''',
        r''''{"type":"event","date":"...","time":"HH:MM oder leer für ganztägig","duration_min":Zahl optional (Standard 60),"title":"Text","location":"optional"}  (Termin im App-Kalender; das Datum darf heute oder in der Zukunft liegen)',
      "Bei Terminen: Prüfe zuerst die KOMMENDEN TERMINE und die Tageswerte auf Kollisionen (Prüfung, Training, anderer Termin) und sag in einem Satz, warum du diese Zeit wählst. Rechne Wochentage vom heutigen Datum aus. Fehlen Datum oder Uhrzeit, frag nach.",
      '{"type":"note","text":"kurzer Merksatz"}''')

    # ---- 5. Kontext: Wochentag heute + kommende Termine ------------------------------------------
    rep(r'''let out = "Heute ist " + today() + ".''',
        r'''let out = "Heute ist " + ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"][wd(today())] + ", " + today() + ".''')

    rep(r'''const notes = readNotes();
    if (notes.length) out += ''',
        r'''try {
      const now = new Date(), hz = new Date(now.getTime() + 21 * 864e5);
      const up = calEvents().filter(e => e.en >= now && e.s <= hz).slice(0, 40);
      if (up.length) out += "\n\nKOMMENDE TERMINE (n\u00e4chste 3 Wochen; Datum; Zeit; Titel; Kalender):\n" + up.map(e => [calKey(e.s), e.allDay ? "ganzt\u00e4gig" : calHM(e.s) + "\u2013" + calHM(e.en), e.title || "", e.cal || ""].join("; ")).join("\n");
    } catch (e) {}
    const notes = readNotes();
    if (notes.length) out += ''')

    # ---- 6. Pruefung der Aktion (streng, nur geprueftes JSON wird ausgefuehrt) -------------------
    rep(r'''if (a.type === "note") {''',
        r'''if (a.type === "event") {
      const title = String(a.title || "").trim().slice(0, 100);
      if (!title) return { ok: false, why: "Titel fehlt" };
      if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || isNaN(Date.parse(date + "T12:00:00Z")) || date < addD(t, -7) || date > addD(t, 730)) return { ok: false, why: "Datum nicht erlaubt (h\u00f6chstens 2 Jahre voraus)" };
      let time = "";
      const tm = String(a.time == null ? "" : a.time).trim();
      if (tm) {
        const m = /^(\d{1,2}):(\d{2})$/.exec(tm);
        if (!m || Number(m[1]) > 23 || Number(m[2]) > 59) return { ok: false, why: "Uhrzeit nicht lesbar" };
        time = pad2x(m[1]) + ":" + m[2];
      }
      let dur = 60;
      if (a.duration_min != null && a.duration_min !== "") { dur = Math.round(parseNum(a.duration_min)); if (!isFinite(dur) || dur < 5 || dur > 1440) return { ok: false, why: "Dauer nicht plausibel" }; }
      return { ok: true, a: { type: "event", date, time, dur: time ? dur : 0, title, location: String(a.location || "").trim().slice(0, 80) } };
    }
    if (a.type === "note") {''')

    # ---- 7. Anzeige der Aktion + Ausfuehren ------------------------------------------------------
    rep(r'''return "Merken: «" + n.text''',
        r'''if (n.type === "event") return "Termin: " + n.title + " \u00b7 " + dmyS(n.date) + (n.time ? ", " + n.time + " Uhr" : " (ganzt\u00e4gig)") + (n.location ? " \u00b7 " + n.location : "");
    return "Merken: «" + n.text''')

    rep(r'''if (n.type === "note") {''',
        r'''if (n.type === "event") {
      const l = readEvents(), e = buildEvent(n);
      if (!l.some(x => x.title === e.title && x.start === e.start)) l.push(e);
      await writeEvents(l.slice(-100)); return;
    }
    if (n.type === "note") {''')

    rep(r'''const ICON = { ''', r'''const ICON = { event: "\ud83d\udcc5", ''')
    rep(r'''"Merk dir: "]];''', r'''"Merk dir: "], ["\ud83d\udcc5 Termin", "Leg einen Termin an: "]];''')

    # ---- 8. Einstellungen: eigene Termine anzeigen/loeschen, Datenschutz-Hinweis -----------------
    rep(r'''const cfgPanel = (showCfg || !c.key)''',
        r'''const evs = readEvents().slice().sort((a, b) => a.start < b.start ? -1 : 1);
    const evHtml = evs.length ? '<div class="pt-2 border-t border-slate-800 space-y-1"><div class="text-slate-400">Vom Assistenten angelegte Termine (' + evs.length + ")</div>" + evs.map(e => '<div class="flex items-start justify-between gap-2"><span>' + esc(dmyS(e.start.slice(0, 10)) + (e.allDay ? "" : " " + e.start.slice(11, 16)) + " \u00b7 " + e.title) + '</span><button type="button" data-ins-delev="' + esc(e.id) + '" class="text-slate-500 hover:text-slate-200 shrink-0" aria-label="L\u00f6schen">\u2715</button></div>').join("") + "</div>" : "";
    const cfgPanel = (showCfg || !c.key)''')
    rep(r'''Speichern</button>' + notesHtml + "</div>" : "";''',
        r'''Speichern</button>' + notesHtml + evHtml + "</div>" : "";''')
    rep(r'''else if ((b = q("[data-ins-delnote]")))''',
        r'''else if ((b = q("[data-ins-delev]"))) { const id = b.getAttribute("data-ins-delev"); writeEvents(readEvents().filter(e => e.id !== id)).then(render); }
    else if ((b = q("[data-ins-delnote]")))''')
    rep(r'''Ausgaben, Noten, Termine) an Google.''',
        r'''Ausgaben, Noten, Termine) sowie Titel und Zeit der Termine in den n\u00e4chsten 3 Wochen an Google.''')

    out = src.replace("\n", "\r\n") if crlf else src
    path.write_bytes(out.encode("utf-8"))
    print("patch7x: fertig (%s). Aktion 'event' ist aktiv." % path)


if __name__ == "__main__":
    main()
