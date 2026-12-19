#!/usr/bin/env python3
"""
Patch: Rückblick im Wrapped-Stil (Insights-Tab) mit Zeitraum 1W / 1M / 3M / 1J / Alltime.

Benutzung (im Ordner mit index.html):
    python3 patch_rueckblick.py            # patcht ./index.html
    python3 patch_rueckblick.py pfad/index.html

- legt index.html.bak an
- fügt den Block vor </body> ein
- erneutes Ausführen ersetzt den Block (Updates möglich, keine Duplikate)
"""
import re
import shutil
import sys
from pathlib import Path

START = "<!-- RUECKBLICK_V1_START -->"
END = "<!-- RUECKBLICK_V1_END -->"

BLOCK = r'''<!-- RUECKBLICK_V1_START -->
<script>
(function () {
  "use strict";
  // Rückblick im Wrapped-Stil: Karten aus Garmin-Aktivitaeten, Tagesdaten und Leistungsjournal.
  // Zeitraum: 1W / 1M / 3M / 1J / Alltime. Einhaengepunkt: Insights-Tab (oben).
  const PERIODS = [["7", "1W"], ["30", "1M"], ["90", "3M"], ["365", "1J"], ["all", "Alltime"]];
  const PNAME = { "7": "diese Woche", "30": "diesen Monat", "90": "die letzten 3 Monate", "365": "das letzte Jahr", "all": "alle Zeit" };
  const MON = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];
  const WDN = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"];
  const SPORT = { bike: "Radfahren & Bike", run: "Laufen", swim: "Schwimmen", other: "Berg, Kraft & Weitere" };
  const JTYPES = {
    weight: ["Gewicht", "kg", 1], ftp: ["FTP", "W", 0], vo2_bike: ["VO2max Velo", "", 1],
    vo2_run: ["VO2max Laufen", "", 1], lthr: ["Schwellenpuls", "bpm", 0], css: ["CSS Schwimmen", "min/100 m", -1]
  };

  let period = "30", slides = [], cur = 0, isOpen = false;

  // ---------- Helfer ----------
  const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const num = v => (v == null || v === "" || isNaN(Number(v))) ? null : Number(v);
  const grp = s => s.replace(/\B(?=(\d{3})+(?!\d))/g, "\u2019");
  const fmt = (v, d) => {
    if (v == null || !isFinite(v)) return "–";
    d = d || 0;
    const s = Math.abs(v).toFixed(d), p = s.split(".");
    return (v < 0 ? "−" : "") + grp(p[0]) + (p[1] ? "." + p[1] : "");
  };
  const today = () => new Date().toLocaleDateString("sv-SE");
  const addD = (s, n) => new Date(Date.parse(s + "T12:00:00Z") + n * 864e5).toISOString().slice(0, 10);
  const wd = s => (new Date(s + "T12:00:00Z").getUTCDay() + 6) % 7;
  const dmy = s => s.slice(8, 10) + "." + s.slice(5, 7) + "." + s.slice(0, 4);
  const dm = s => s.slice(8, 10) + "." + s.slice(5, 7) + ".";
  const diffDays = (a, b) => Math.round((Date.parse(b + "T12:00:00Z") - Date.parse(a + "T12:00:00Z")) / 864e5);
  const sum = (l, f) => l.reduce((a, x) => a + (f(x) || 0), 0);
  const avgOf = l => l.length ? l.reduce((a, b) => a + b, 0) / l.length : null;
  const hh = min => fmt(min / 60, 1) + " h";

  // ---------- Daten ----------
  function getData() {
    let raw = null;
    try { raw = readLocal("body", null); } catch (e) { raw = null; }
    const b = raw && (raw.body || raw);
    const acts = ((b && Array.isArray(b.aktivitaeten)) ? b.aktivitaeten : [])
      .filter(a => a && typeof a.datum === "string" && a.datum.length >= 10)
      .map(a => ({
        d: a.datum.slice(0, 10), sport: a.sport || "other", name: String(a.name || ""),
        min: num(a.dauer_min) || 0, m: num(a.distanz_m) || 0, hr: num(a.avg_hr),
        pw: num(a.avg_power), np: num(a.np), load: num(a.load) || 0,
        kcal: num(a.kalorien != null ? a.kalorien : a.calories) || 0,
        hm: num(a.hoehenmeter_m != null ? a.hoehenmeter_m : (a.ascent_m != null ? a.ascent_m : a.hoehenmeter)) || 0,
        z: Array.isArray(a.zonen) ? a.zonen.map(num) : null,
        start: typeof a.start === "string" ? a.start : null
      }));
    const days = ((b && Array.isArray(b.taeglich)) ? b.taeglich : [])
      .filter(d => d && typeof d.datum === "string" && d.datum.length >= 10)
      .map(d => {
        const st = num(d.stress);
        return { d: d.datum.slice(0, 10), sleep: num(d.schlaf_h), hrv: num(d.hrv), rhr: num(d.ruhepuls),
          stress: (st != null && st < 0) ? null : st, steps: num(d.schritte) };
      });
    let J = null;
    try { J = readLocal("journal", null); } catch (e) { J = null; }
    const jr = (J && Array.isArray(J.entries)) ? J.entries.filter(e => e && typeof e.date === "string" && typeof e.value === "number") : [];
    return { acts, days, jr };
  }

  function windowOf(data, p) {
    const t = today();
    if (p === "all") {
      const ds = data.acts.map(a => a.d).concat(data.days.map(d => d.d)).sort();
      return { from: ds.length ? ds[0] : t, to: t, prev: null, n: ds.length ? diffDays(ds[0], t) + 1 : 1 };
    }
    const n = Number(p), from = addD(t, -(n - 1));
    return { from, to: t, prev: { from: addD(from, -n), to: addD(from, -1) }, n };
  }
  const inR = (d, r) => d >= r.from && d <= r.to;
  const agg = l => ({ n: l.length, min: sum(l, a => a.min), km: sum(l, a => a.m) / 1000, hm: sum(l, a => a.hm), kcal: sum(l, a => a.kcal), load: sum(l, a => a.load) });

  function buckets(w, p) {
    const out = [];
    if (p === "7") {
      for (let i = 0; i < 7; i++) { const d = addD(w.from, i); out.push({ label: WDN[wd(d)], from: d, to: d }); }
    } else if (p === "30" || p === "90") {
      const n = Math.ceil(w.n / 7);
      for (let i = 0; i < n; i++) {
        const f = addD(w.from, i * 7), t = addD(f, 6);
        out.push({ label: dm(f), from: f, to: t > w.to ? w.to : t });
      }
    } else {
      let y = Number(w.from.slice(0, 4)), m = Number(w.from.slice(5, 7));
      const ey = Number(w.to.slice(0, 4)), em = Number(w.to.slice(5, 7));
      while (y < ey || (y === ey && m <= em)) {
        const key = y + "-" + String(m).padStart(2, "0");
        out.push({ label: MON[m - 1], from: key + "-01", to: key + "-31" });
        m++; if (m > 12) { m = 1; y++; }
      }
      if (out.length > 12) out.splice(0, out.length - 12);
    }
    return out;
  }

  // ---------- Karten bauen ----------
  function buildSlides() {
    const data = getData(), w = windowOf(data, period);
    const acts = data.acts.filter(a => inR(a.d, w));
    const days = data.days.filter(d => inR(d.d, w));
    const S = [];
    const first = data.acts.map(a => a.d).concat(data.days.map(d => d.d)).sort()[0];
    const label = PNAME[period];

    if (!acts.length) {
      return [{ type: "hero", theme: "theme-ocean", kicker: "RÜCKBLICK", emoji: "🌱", title: "Noch nichts da",
        subtitle: "Für " + label + " gibt es keine Aktivitäten. Wähle einen längeren Zeitraum oder warte auf den nächsten Garmin-Sync." }];
    }

    const A = agg(acts);
    const sub1 = fmt(A.n) + " Sessions · " + dmy(period === "all" ? acts.map(a => a.d).sort()[0] : w.from) + " – " + dmy(w.to) +
      ((first && first > w.from && period !== "all") ? " (Daten ab " + dmy(first) + ")" : "");

    // 1 Gesamtbilanz
    S.push({ type: "stats_grid", theme: "theme-ocean", kicker: "GARMIN WRAPPED", title: "Dein Sport in Zahlen", subtitle: sub1,
      stats: [{ value: hh(A.min), label: "Trainingszeit" }, { value: fmt(A.km, 1) + " km", label: "Gesamtdistanz" },
        { value: fmt(A.hm) + " m", label: "Höhenmeter" }, { value: fmt(A.kcal), label: "Aktiv-Kalorien" }] });

    // 2 Vergleich zur Vorperiode
    if (w.prev) {
      const P = agg(data.acts.filter(a => inR(a.d, w.prev)));
      if (P.n > 0 && P.min > 0) {
        const dp = (A.min - P.min) / P.min * 100;
        S.push({ type: "hero", theme: dp >= 0 ? "theme-emerald" : "theme-sunset", kicker: "VERGLEICH", emoji: dp >= 0 ? "📈" : "📉",
          title: dp >= 0 ? "Mehr als zuvor" : "Etwas ruhiger als zuvor",
          highlight: (dp >= 0 ? "+" : "−") + fmt(Math.abs(dp), 0) + " %",
          subtitle: "Trainingszeit gegenüber der Vorperiode: " + hh(A.min) + " statt " + hh(P.min) + " (" + fmt(A.n) + " statt " + fmt(P.n) + " Sessions)." });
      }
    }

    // 3 Disziplinen
    const sp = {};
    acts.forEach(a => { const k = SPORT[a.sport] ? a.sport : "other"; (sp[k] = sp[k] || { n: 0, km: 0, min: 0 }); sp[k].n++; sp[k].km += a.m / 1000; sp[k].min += a.min; });
    S.push({ type: "top_list", theme: "theme-purple", kicker: "DISZIPLIN-SPLIT", title: "Deine Top-Sportarten", subtitle: "Sortiert nach Trainingszeit",
      items: Object.keys(sp).sort((a, b) => sp[b].min - sp[a].min).slice(0, 4).map((k, i) => ({
        badge: "#" + (i + 1), title: SPORT[k], sub: sp[k].n + "x · " + hh(sp[k].min) + " · " + fmt(sp[k].km, 1) + " km" })) });

    // 4 Verlauf
    const bk = buckets(w, period).map(b => {
      const m = sum(acts.filter(a => a.d >= b.from && a.d <= b.to), a => a.min);
      return { label: b.label, value: Math.round(m / 6) / 10, display: fmt(m / 60, m >= 600 ? 0 : 1) + "h" };
    });
    if (bk.length > 1) {
      const best = bk.reduce((x, y) => y.value > x.value ? y : x, bk[0]);
      S.push({ type: "bars", theme: "theme-sunset", kicker: "VERLAUF", title: "Stärkster Abschnitt: " + best.label + " (" + best.display + ")",
        subtitle: "Trainingsstunden " + (period === "7" ? "pro Tag" : (period === "30" || period === "90") ? "pro Woche (Start-Datum)" : "pro Monat"), bars: bk });
    }

    // 5 Strecke
    if (A.km > 0) {
      S.push({ type: "stats_grid", theme: "theme-ocean", kicker: "STRECKE", title: fmt(A.km, 0) + " km auf der Karte", subtitle: "Deine Distanz umgerechnet in bekannte Strecken",
        stats: [{ value: fmt(A.km / 278, 1) + "x", label: "Zürich – Genf (278 km)" }, { value: fmt(A.km / 305, 1) + "x", label: "Basel – Chiasso (305 km)" },
          { value: fmt(A.km / 220, 1) + "x", label: "Alpenquerung (220 km)" }, { value: fmt(A.km / Math.max(A.n, 1), 1) + " km", label: "Ø pro Session" }] });
      // 6 Erde & Mond
      S.push({ type: "stats_grid", theme: "theme-gold", kicker: "ERDE & MOND", title: "Dein kosmischer Fortschritt", subtitle: "Mit " + fmt(A.km, 1) + " km in " + label,
        stats: [{ value: fmt(A.km / 40075 * 100, 2) + " %", label: "einer Erdumrundung" }, { value: fmt(A.km / 384400 * 100, 3) + " %", label: "bis zum Mond" },
          { value: fmt(A.km / Math.max(w.n, 1), 1) + " km", label: "Schnitt pro Kalendertag" }, { value: fmt(Math.max(40075 - A.km, 0)) + " km", label: "Rest bis Weltumrundung" }] });
    }

    // 7 Hoehenmeter
    if (A.hm > 0) {
      const ref = [["Rigi", 1798], ["Pilatus", 2128], ["Säntis", 2502], ["Everest", 8848]];
      S.push({ type: "bars", theme: "theme-emerald", kicker: "HÖHENMETER", title: fmt(A.hm) + " Höhenmeter erklommen", subtitle: "Entspricht " + fmt(A.hm / 8848, 2) + "x dem Mount Everest",
        bars: ref.map(r => ({ label: r[0], value: Math.round(A.hm / r[1] * 100) / 100, display: fmt(A.hm / r[1], r[1] > 8000 ? 2 : 1) + "x" })) });
    }

    // 8 Kalorien
    if (A.kcal > 0) {
      S.push({ type: "stats_grid", theme: "theme-sunset", kicker: "KALORIEN-SPEISEKARTE", title: fmt(A.kcal) + " kcal verbrannt", subtitle: "Was deine Trainings-Energie auf dem Teller bedeutet",
        stats: [{ value: fmt(A.kcal / 850) + "x", label: "Pizza Margherita" }, { value: fmt(A.kcal / 950) + "x", label: "Portion Käsefondue" },
          { value: fmt(A.kcal / 550) + "x", label: "Cheeseburger" }, { value: fmt(A.kcal / 240) + "x", label: "Buttergipfeli" }] });
    }

    // 9 Power
    const pa = acts.filter(a => a.pw > 0);
    if (pa.length) {
      const maxNp = Math.max.apply(null, acts.map(a => a.np || 0));
      S.push({ type: "stats_grid", theme: "theme-purple", kicker: "POWER-KRAFTWERK", title: "Deine Energie", subtitle: pa.length + " Sessions mit Wattmesser-Daten",
        stats: [{ value: fmt(A.kcal * 4.184 / 3600, 1) + " kWh", label: "Verbrauchte Energie" }, { value: fmt(avgOf(pa.map(a => a.pw))) + " W", label: "Ø Leistung" },
          { value: maxNp > 0 ? fmt(maxNp) + " W" : "–", label: "Beste Norm. Power" }, { value: fmt(A.load), label: "Gesamt-Load" }] });
    }

    // 10 Tageszeit (nur wenn Startzeiten im Export vorhanden sind)
    const timed = acts.filter(a => a.start && a.start.length >= 13 && /^\d\d$/.test(a.start.slice(11, 13)));
    if (timed.length >= 3) {
      const sl = [0, 0, 0, 0];
      timed.forEach(a => { const h = Number(a.start.slice(11, 13)); sl[(h >= 5 && h < 11) ? 0 : (h >= 11 && h < 14) ? 1 : (h >= 14 && h < 17) ? 2 : 3] += a.min / 60; });
      const nm = ["Morgen", "Mittag", "Nachm.", "Abend"], top = sl.indexOf(Math.max.apply(null, sl));
      S.push({ type: "bars", theme: "theme-ocean", kicker: "TAGESZEIT-SIGNATUR", title: "Lieblingszeit: " + nm[top], subtitle: "Trainingsstunden nach Tageszeit",
        bars: nm.map((n, i) => ({ label: n, value: Math.round(sl[i] * 10) / 10, display: fmt(sl[i], 1) + "h" })) });
    }

    // 11 Wochentage
    const wdm = [0, 0, 0, 0, 0, 0, 0];
    acts.forEach(a => { wdm[wd(a.d)] += a.min / 60; });
    if (A.n >= 3) {
      const full = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"], top = wdm.indexOf(Math.max.apply(null, wdm));
      S.push({ type: "bars", theme: "theme-pink", kicker: "WOCHENTAGS-DNA", title: "Dein Tag ist der " + full[top], subtitle: "Trainingsstunden pro Wochentag",
        bars: WDN.map((n, i) => ({ label: n, value: Math.round(wdm[i] * 10) / 10, display: fmt(wdm[i], 1) + "h" })) });
    }

    // 12 Streak & Heatmap
    const act = {};
    acts.forEach(a => { act[a.d] = (act[a.d] || 0) + a.min; });
    const dayList = []; for (let i = 0; i < w.n; i++) dayList.push(addD(w.from, i));
    let best = 0, run = 0;
    dayList.forEach(d => { if (act[d] > 0) { run++; if (run > best) best = run; } else run = 0; });
    let streak = 0, e = w.to; if (!(act[e] > 0)) e = addD(e, -1);
    while (act[e] > 0 && e >= w.from) { streak++; e = addD(e, -1); }
    const hmDays = dayList.slice(-182);
    const lvl = m => m > 0 ? (m < 45 ? 1 : m < 90 ? 2 : 3) : 0;
    S.push({ type: "heatmap", theme: "theme-emerald", kicker: "STREAK & KONSTANZ", title: Object.keys(act).length + " aktive Tage",
      subtitle: "Längste Serie: " + best + " Tage · aktuell: " + streak + " Tage", lead: wd(hmDays[0]), days: hmDays.map(d => lvl(act[d] || 0)) });

    // 13 Pulszonen
    const zt = [0, 0, 0, 0, 0];
    acts.forEach(a => { if (a.z && a.z.length >= 5) for (let i = 0; i < 5; i++) zt[i] += (a.z[i] || 0) / 60; });
    const ztot = zt.reduce((a, b) => a + b, 0);
    if (ztot > 0) {
      S.push({ type: "bars", theme: "theme-sunset", kicker: "HERZFREQUENZ-FOKUS", title: fmt((zt[0] + zt[1]) / ztot * 100) + " % locker, " + fmt((zt[3] + zt[4]) / ztot * 100) + " % hart",
        subtitle: "Minuten pro Pulszone (Z1–Z5)", bars: zt.map((v, i) => ({ label: "Z" + (i + 1), value: Math.round(v), display: fmt(v) + "′" })) });
    }

    // 14 Rekorde
    const longest = acts.reduce((x, y) => y.min > x.min ? y : x, acts[0]);
    const byDay = {}; acts.forEach(a => { byDay[a.d] = (byDay[a.d] || 0) + a.min; });
    const bd = Object.keys(byDay).sort((a, b) => byDay[b] - byDay[a])[0];
    const far = acts.reduce((x, y) => y.m > x.m ? y : x, acts[0]);
    const items = [{ badge: "⏱️", title: "Längste Session: " + hh(longest.min), sub: dmy(longest.d) + (longest.name ? " · " + longest.name : "") },
      { badge: "🔥", title: "Härtester Tag: " + hh(byDay[bd]), sub: dmy(bd) }];
    if (far.m > 0) items.push({ badge: "📏", title: "Weitester Ausflug: " + fmt(far.m / 1000, 1) + " km", sub: dmy(far.d) + (far.name ? " · " + far.name : "") });
    S.push({ type: "top_list", theme: "theme-gold", kicker: "REKORDE", title: "Deine Highlights", subtitle: "Bestmarken im Zeitraum", items });

    // 15 Schritte
    const st = days.filter(d => d.steps != null && d.steps > 0);
    if (st.length) {
      const bs = st.reduce((x, y) => y.steps > x.steps ? y : x, st[0]);
      S.push({ type: "stats_grid", theme: "theme-purple", kicker: "SCHRITTE & ALLTAG", title: fmt(sum(st, d => d.steps)) + " Schritte", subtitle: st.length + " Tage mit Schrittdaten",
        stats: [{ value: fmt(avgOf(st.map(d => d.steps))), label: "Ø pro Tag" }, { value: fmt(bs.steps), label: "Bester Tag (" + dm(bs.d) + ")" },
          { value: fmt(sum(st, d => d.steps) * 0.75 / 1000, 0) + " km", label: "ca. gelaufen (Alltag)" }, { value: fmt(st.filter(d => d.steps >= 10000).length), label: "Tage über 10’000" }] });
    }

    // 16 Schlaf & Erholung
    const vals = k => days.map(d => d[k]).filter(v => v != null);
    const sl = vals("sleep"), hv = vals("hrv"), rh = vals("rhr"), ss = vals("stress");
    if (sl.length || hv.length) {
      S.push({ type: "stats_grid", theme: "theme-ocean", kicker: "SCHLAF & ERHOLUNG", title: "Wie du dich erholst", subtitle: days.length + " Tage mit Tagesdaten",
        stats: [{ value: sl.length ? fmt(avgOf(sl), 1) + " h" : "–", label: "Ø Schlaf" }, { value: hv.length ? fmt(avgOf(hv)) + " ms" : "–", label: "Ø HRV" },
          { value: rh.length ? fmt(avgOf(rh)) + " bpm" : "–", label: "Ø Ruhepuls" }, { value: ss.length ? fmt(avgOf(ss)) : "–", label: "Ø Stress" }] });
    }

    // 17 Leistungsjournal
    const jitems = [];
    Object.keys(JTYPES).forEach(t => {
      const pts = data.jr.filter(e => e.type === t && e.date >= w.from && e.date <= w.to).sort((a, b) => a.date < b.date ? -1 : 1);
      if (!pts.length) return;
      const meta = JTYPES[t], f = pts[0].value, l = pts[pts.length - 1].value;
      const sv = v => meta[2] === -1 ? (Math.floor(v / 60) + ":" + String(Math.round(v % 60)).padStart(2, "0")) : fmt(v, meta[2]);
      const dl = pts.length > 1 ? l - f : null;
      const good = dl == null ? null : (t === "lthr" || t === "weight") ? null : (t === "css" ? dl < 0 : dl > 0);
      jitems.push({ badge: good == null ? "•" : good ? "▲" : "▼", title: meta[0] + ": " + sv(l) + " " + meta[1],
        sub: dl == null ? "Eintrag am " + dmy(pts[0].date) : "Start " + sv(f) + " → jetzt " + sv(l) + " (" + (dl > 0 ? "+" : dl < 0 ? "−" : "±") + (meta[2] === -1 ? Math.abs(Math.round(dl)) + " s" : fmt(Math.abs(dl), meta[2])) + ")" });
    });
    if (jitems.length) S.push({ type: "top_list", theme: "theme-gold", kicker: "LEISTUNGSJOURNAL", title: "Deine Entwicklung", subtitle: "Erster bis letzter Eintrag im Zeitraum", items: jitems.slice(0, 5) });

    // 18 Archetyp
    const hmkm = A.km > 0 ? A.hm / A.km : 0;
    let rated = 0, intense = 0;
    acts.forEach(a => { if (a.z && a.z.length >= 5) { const s = a.z.reduce((x, y) => x + (y || 0), 0); if (s > 0) { rated++; if (((a.z[3] || 0) + (a.z[4] || 0)) / s >= 0.3) intense++; } } });
    const ew = acts.filter(a => wd(a.d) >= 5 || (a.start && a.start.length >= 13 && Number(a.start.slice(11, 13)) >= 17)).length;
    let arch;
    if (hmkm >= 14) arch = ["🏔️", "Der Höhenmeter-Jäger", "Flach kann jeder – dich zieht es nach oben, Meter für Meter."];
    else if (rated >= 10 && intense / rated >= 0.45) arch = ["🔥", "Der Tempo- & Power-Jäger", "Kurz, knackig, intensiv: Wenn du loslegst, wird es selten gemütlich."];
    else if (A.n >= 10 && ew / A.n >= 0.55) arch = ["🌆", "Der Feierabend- & Weekend-Warrior", "Wenn der Alltag Platz macht, gehörst du der Strecke."];
    else arch = ["⚡", "Der Ausdauer-Motor", "Konstanz schlägt Hektik: Du baust Kilometer und Stunden auf."];
    S.push({ type: "hero", theme: "theme-gold", kicker: "DEIN SPORT-ARCHETYP", emoji: arch[0], title: arch[1], subtitle: arch[2] });

    S.forEach((s, i) => { s.kicker = String(i + 1).padStart(2, "0") + " / " + String(S.length).padStart(2, "0") + " · " + s.kicker; });
    return S;
  }

  // ---------- Story-Overlay ----------
  function injectCss() {
    if (document.getElementById("rb-css")) return;
    const st = document.createElement("style");
    st.id = "rb-css";
    st.textContent = `
#rb-ov{position:fixed;inset:0;z-index:60;background:rgba(0,0,0,.88);display:flex;align-items:center;justify-content:center}
#rb-ov.hidden{display:none}
.rb-story{position:relative;width:100vw;height:100dvh;max-width:440px;max-height:860px;border-radius:24px;overflow:hidden;display:flex;flex-direction:column;color:#fff;background:#141418;box-shadow:0 25px 60px rgba(0,0,0,.8);user-select:none}
@media(max-width:480px){.rb-story{max-width:100vw;max-height:100dvh;border-radius:0}}
.rb-prog{display:flex;gap:4px;padding:14px 16px 8px;z-index:20}
.rb-seg{flex:1;height:3px;background:rgba(255,255,255,.25);border-radius:2px;overflow:hidden}
.rb-seg.on>i{display:block;height:100%;width:100%;background:#fff}
.rb-x{position:absolute;top:22px;right:14px;z-index:30;font-size:1.3rem;line-height:1;padding:6px 10px;color:rgba(255,255,255,.85);cursor:pointer;background:none;border:0}
.rb-tap{position:absolute;top:56px;bottom:0;z-index:15;cursor:pointer}
.rb-tl{left:0;width:35%}.rb-tr{right:0;width:65%}
.rb-slide{flex:1;padding:18px 26px 40px;display:flex;flex-direction:column;justify-content:center;overflow:auto;animation:rbUp .45s cubic-bezier(.16,1,.3,1)}
@keyframes rbUp{from{opacity:0;transform:translateY(22px) scale(.98)}to{opacity:1;transform:none}}
.rb-k{text-transform:uppercase;letter-spacing:2px;font-size:.74rem;font-weight:700;color:rgba(255,255,255,.72);margin-bottom:12px}
.rb-story h1{font-size:2.3rem;line-height:1.1;font-weight:900;margin-bottom:14px}
.rb-story h2{font-size:1.7rem;line-height:1.15;font-weight:800;margin-bottom:12px}
.rb-sub{font-size:1rem;line-height:1.45;color:rgba(255,255,255,.72)}
.rb-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:20px}
.rb-box{background:rgba(255,255,255,.12);padding:15px;border-radius:16px}
.rb-val{font-size:1.45rem;font-weight:800;margin-bottom:4px}
.rb-lbl{font-size:.8rem;color:rgba(255,255,255,.72)}
.rb-list{display:flex;flex-direction:column;gap:11px;margin-top:18px}
.rb-it{display:flex;align-items:center;gap:14px;background:rgba(255,255,255,.12);padding:13px 15px;border-radius:16px}
.rb-rank{font-size:1.3rem;font-weight:900;opacity:.75;width:34px;text-align:center}
.rb-t{font-weight:700;font-size:1.03rem}.rb-s{font-size:.82rem;color:rgba(255,255,255,.72);margin-top:2px}
.rb-emo{font-size:4rem;margin-bottom:12px}
.rb-hl{font-size:3.2rem;font-weight:900;line-height:1.05;margin:10px 0}
.rb-bars{display:flex;align-items:flex-end;justify-content:space-between;height:190px;gap:5px;margin-top:26px;padding-top:18px}
.rb-bc{flex:1;min-width:0;display:flex;flex-direction:column;align-items:center;height:100%;justify-content:flex-end}
.rb-bf{width:100%;background:#fff;border-radius:6px 6px 2px 2px;min-height:4px}
.rb-bl{font-size:.66rem;margin-top:8px;color:rgba(255,255,255,.72);font-weight:600;white-space:nowrap}
.rb-bv{font-size:.64rem;margin-bottom:4px;font-weight:700;white-space:nowrap}
.rb-dense .rb-bl,.rb-dense .rb-bv{font-size:.55rem}
.rb-heat{display:grid;grid-template-rows:repeat(7,1fr);grid-auto-flow:column;gap:3px;margin-top:22px;background:rgba(255,255,255,.12);padding:12px;border-radius:16px}
.rb-d{aspect-ratio:1;border-radius:3px;background:rgba(255,255,255,.12)}
.rb-d.l1{background:rgba(255,255,255,.45)}.rb-d.l2{background:rgba(255,255,255,.75)}.rb-d.l3{background:#fff;box-shadow:0 0 6px rgba(255,255,255,.6)}
.rb-d.e{background:transparent}
.theme-emerald{background:linear-gradient(145deg,#064e3b,#022c22)}.theme-sunset{background:linear-gradient(145deg,#9a3412,#450a0a)}
.theme-ocean{background:linear-gradient(145deg,#1e3a8a,#0f172a)}.theme-purple{background:linear-gradient(145deg,#581c87,#1e1b4b)}
.theme-gold{background:linear-gradient(145deg,#854d0e,#27272a)}.theme-pink{background:linear-gradient(145deg,#831843,#1f122b)}
`;
    document.head.appendChild(st);
  }

  function ensureOverlay() {
    let ov = document.getElementById("rb-ov");
    if (ov) return ov;
    injectCss();
    ov = document.createElement("div");
    ov.id = "rb-ov"; ov.className = "hidden";
    ov.innerHTML = '<div class="rb-story" id="rb-story"><div class="rb-prog" id="rb-prog"></div>' +
      '<button class="rb-x" data-rb-close aria-label="Schliessen">✕</button>' +
      '<div class="rb-tap rb-tl" data-rb-prev></div><div class="rb-tap rb-tr" data-rb-next></div><div id="rb-root" style="display:flex;flex:1;min-height:0"></div></div>';
    document.body.appendChild(ov);
    return ov;
  }

  function slideHtml(s) {
    let h = '<div class="rb-slide">';
    if (s.kicker) h += '<div class="rb-k">' + esc(s.kicker) + "</div>";
    if (s.type === "hero") {
      if (s.emoji) h += '<div class="rb-emo">' + s.emoji + "</div>";
      h += "<h1>" + esc(s.title) + "</h1>";
      if (s.highlight) h += '<div class="rb-hl">' + esc(s.highlight) + "</div>";
      if (s.subtitle) h += '<p class="rb-sub">' + esc(s.subtitle) + "</p>";
    } else {
      h += "<h2>" + esc(s.title) + "</h2>";
      if (s.subtitle) h += '<p class="rb-sub">' + esc(s.subtitle) + "</p>";
      if (s.type === "stats_grid") {
        h += '<div class="rb-grid">' + s.stats.map(x => '<div class="rb-box"><div class="rb-val">' + esc(x.value) + '</div><div class="rb-lbl">' + esc(x.label) + "</div></div>").join("") + "</div>";
      } else if (s.type === "top_list") {
        h += '<div class="rb-list">' + s.items.map(x => '<div class="rb-it"><div class="rb-rank">' + esc(x.badge) + '</div><div><div class="rb-t">' + esc(x.title) + '</div><div class="rb-s">' + esc(x.sub) + "</div></div></div>").join("") + "</div>";
      } else if (s.type === "bars") {
        const mx = Math.max.apply(null, s.bars.map(b => b.value).concat([0.0001]));
        h += '<div class="rb-bars' + (s.bars.length > 8 ? " rb-dense" : "") + '">' + s.bars.map(b =>
          '<div class="rb-bc"><div class="rb-bv">' + esc(b.display) + '</div><div class="rb-bf" style="height:' + Math.max(Math.round(b.value / mx * 100), 2) + '%"></div><div class="rb-bl">' + esc(b.label) + "</div></div>").join("") + "</div>";
      } else if (s.type === "heatmap") {
        h += '<div class="rb-heat">' + '<div class="rb-d e"></div>'.repeat(s.lead || 0) + s.days.map(l => '<div class="rb-d l' + l + '"></div>').join("") + "</div>";
      }
    }
    return h + "</div>";
  }

  function renderSlide() {
    const s = slides[cur]; if (!s) return;
    document.getElementById("rb-story").className = "rb-story " + (s.theme || "theme-ocean");
    document.getElementById("rb-prog").innerHTML = slides.map((_, i) => '<div class="rb-seg' + (i <= cur ? " on" : "") + '"><i></i></div>').join("");
    document.getElementById("rb-root").innerHTML = slideHtml(s);
  }
  function go(n) {
    if (n < 0) return;
    if (n >= slides.length) { closeStory(); return; }
    cur = n; renderSlide();
  }
  function openStory() {
    slides = buildSlides(); cur = 0;
    const ov = ensureOverlay();
    ov.classList.remove("hidden"); isOpen = true;
    document.body.style.overflow = "hidden";
    renderSlide();
  }
  function closeStory() {
    const ov = document.getElementById("rb-ov");
    if (ov) ov.classList.add("hidden");
    isOpen = false; document.body.style.overflow = "";
  }

  // ---------- Karte im Insights-Tab ----------
  function renderHost() {
    const app = document.getElementById("app");
    if (!app) return;
    let h = document.getElementById("rb-host");
    if (!h) { h = document.createElement("div"); h.id = "rb-host"; app.insertBefore(h, app.firstChild); }
    const data = getData(), w = windowOf(data, period);
    const acts = data.acts.filter(a => inR(a.d, w)), A = agg(acts);
    const chips = PERIODS.map(p => '<button type="button" data-rb-period="' + p[0] + '" class="px-3.5 py-1.5 rounded-lg text-sm ' +
      (period === p[0] ? "bg-teal-600 text-white font-medium" : "bg-slate-800 text-slate-300 hover:bg-slate-700") + '">' + p[1] + "</button>").join("");
    const tile = (v, l) => '<div class="rounded-xl bg-slate-900/70 border border-slate-800 p-3"><div class="text-lg font-semibold tabular-nums">' + v + '</div><div class="text-xs text-slate-400">' + l + "</div></div>";
    h.innerHTML = '<div class="fd-card space-y-4 mb-6">' +
      '<div class="flex items-center justify-between gap-3 flex-wrap"><h2 class="text-base font-semibold">Rückblick</h2><div class="flex gap-1.5 flex-wrap">' + chips + "</div></div>" +
      '<div class="grid grid-cols-2 md:grid-cols-4 gap-3">' + tile(hh(A.min), "Trainingszeit") + tile(fmt(A.km, 0) + " km", "Distanz") + tile(fmt(A.hm) + " m", "Höhenmeter") + tile(fmt(A.n), "Sessions") + "</div>" +
      '<button type="button" data-rb-start class="w-full md:w-auto px-5 py-2.5 rounded-xl bg-teal-600 hover:bg-teal-500 text-white font-medium">▶ Story starten</button></div>';
  }

  document.addEventListener("click", ev => {
    const q = s => ev.target.closest && ev.target.closest(s);
    let b;
    if ((b = q("[data-rb-period]"))) { period = b.dataset.rbPeriod; renderHost(); }
    else if (q("[data-rb-start]")) openStory();
    else if (q("[data-rb-close]")) closeStory();
    else if (q("[data-rb-next]")) go(cur + 1);
    else if (q("[data-rb-prev]")) go(cur - 1);
  });
  document.addEventListener("keydown", ev => {
    if (!isOpen) return;
    if (ev.key === "ArrowRight" || ev.key === " ") { ev.preventDefault(); go(cur + 1); }
    else if (ev.key === "ArrowLeft") go(cur - 1);
    else if (ev.key === "Escape") closeStory();
  });

  // Nach jedem renderView im Insights-Tab die Rückblick-Karte oben einfügen
  const prevRenderView = renderView;
  renderView = async function () {
    await prevRenderView.apply(this, arguments);
    if (activeTab === "insights") renderHost();
  };
})();
</script>
<!-- RUECKBLICK_V1_END -->
'''


def main() -> None:
    pfad = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("index.html")
    if not pfad.exists():
        sys.exit(f"Datei nicht gefunden: {pfad}")

    # newline="" erhält die vorhandenen Zeilenenden (index.html nutzt CRLF)
    with open(pfad, encoding="utf-8", newline="") as f:
        src = f.read()
    eol = "\r\n" if "\r\n" in src else "\n"
    block = BLOCK.replace("\r\n", "\n").replace("\n", eol)

    shutil.copyfile(pfad, str(pfad) + ".bak")

    if START in src and END in src:
        pat = re.compile(re.escape(START) + r".*?" + re.escape(END) + r"(\r?\n)?", re.S)
        out = pat.sub(lambda m: block, src, count=1)
        print("Rückblick-Block aktualisiert.")
    else:
        i = src.rfind("</body>")
        if i < 0:
            sys.exit("</body> nicht gefunden – Abbruch, nichts verändert.")
        out = src[:i] + block + src[i:]
        print("Rückblick-Block eingefügt.")

    with open(pfad, "w", encoding="utf-8", newline="") as f:
        f.write(out)
    print(f"OK: {pfad} ({len(src)} -> {len(out)} Zeichen), Backup: {pfad}.bak")


if __name__ == "__main__":
    main()
