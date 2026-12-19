#!/usr/bin/env python3
"""
Patch: Offline-Faehigkeit fuer die Life-Dashboard-App.

Benutzung (im Ordner mit index.html und sw.js):
    python3 patch_offline.py                 # patcht ./index.html und ./sw.js
    python3 patch_offline.py pfad/index.html # sw.js wird im selben Ordner gesucht

Was der Patch macht
- sw.js: neuer Service Worker. Die drei CDN-Skripte (Tailwind, Chart.js, Supabase) werden mit
  zwischengespeichert (bisher gingen sie offline verloren), Seiten laden auch bei schlechtem Netz.
- index.html: Aenderungen, die offline oder ohne Cloud-Login gemacht werden, werden vorgemerkt
  und beim naechsten Mal online automatisch in Supabase gespeichert.
  Der Start der App haengt nicht mehr an Supabase (Zeitlimit 3,5 s, Fehler werden abgefangen).
  Das Status-Abzeichen oben zeigt "Offline" und die Zahl offener Aenderungen.
- legt .bak-Dateien an; erneutes Ausfuehren ersetzt den Block (keine Duplikate).
"""
import re
import shutil
import sys
from pathlib import Path

START = "/* OFFLINE_V1_START */"
END = "/* OFFLINE_V1_END */"

BLOCK = r'''/* OFFLINE_V1_START */
    // Offline-Faehigkeit: Aenderungen vormerken ("dirty"), bei Verbindung in Supabase speichern.
    const OfflineSync = (function () {
      const DIRTY_KEY = "lifeosmeta_dirty";
      const SERVER_KEYS = ["body", "calendar"];   // werden von den Sync-Skripten geschrieben, nie vom Browser
      const PASS_KEYS = ["supabase_config", "test"].concat(SERVER_KEYS);
      const AMBER = "text-xs px-2.5 py-1 rounded-full bg-amber-950 text-amber-300 border border-amber-700/60";
      const SKY = "text-xs px-2.5 py-1 rounded-full bg-sky-950 text-sky-300 border border-sky-700/60";
      let attached = false, syncing = false, notice = "", noticeTimer = null;

      const online = () => navigator.onLine !== false;
      const ready = () => !!(sbClient && currentUser);
      const readDirty = () => {
        try { const d = JSON.parse(localStorage.getItem(DIRTY_KEY) || "[]"); return Array.isArray(d) ? d : []; } catch (e) { return []; }
      };
      const saveDirty = l => { try { localStorage.setItem(DIRTY_KEY, JSON.stringify(l)); } catch (e) {} };
      const markDirty = k => { const d = readDirty(); if (!d.includes(k)) { d.push(k); saveDirty(d); } };
      const clearDirty = k => saveDirty(readDirty().filter(x => x !== k));
      const cfgOk = () => { try { const c = readLocal("supabase_config", null); return !!(c && c.url && c.anonKey); } catch (e) { return false; } };

      function say(msg) {
        notice = msg;
        if (noticeTimer) clearTimeout(noticeTimer);
        noticeTimer = setTimeout(() => { notice = ""; updateStatusBadge(); }, 9000);
        updateStatusBadge();
      }

      // Status-Abzeichen oben: Offline / Synchronisiere / offene Aenderungen
      const baseBadge = updateStatusBadge;
      updateStatusBadge = function () {
        baseBadge();
        const el = document.getElementById("sync-status");
        if (!el) return;
        const n = cfgOk() ? readDirty().length : 0;
        el.onclick = null; el.style.cursor = "";
        if (!online()) { el.textContent = "Offline" + (n ? " \u00b7 " + n + " offen" : ""); el.className = AMBER; }
        else if (syncing) { el.textContent = "Synchronisiere \u2026"; el.className = SKY; }
        else if (notice) { el.textContent = notice; el.className = AMBER; }
        else if (n) { el.textContent = n + " \u00c4nderung" + (n > 1 ? "en" : "") + " offen \u2013 tippen"; el.className = AMBER; el.style.cursor = "pointer"; el.onclick = () => syncNow(); }
      };

      // Speichern: lokal sofort, Cloud wenn moeglich, sonst vormerken
      const origSet = Store.set.bind(Store);
      Store.set = async function (key, value) {
        if (PASS_KEYS.includes(key)) return origSet(key, value);
        const ts = new Date().toISOString();
        writeLocal(key, value, ts);
        if (!cfgOk()) return;
        markDirty(key);
        updateStatusBadge();
        if (!ready() || !online()) return;
        try {
          const r = await sbClient.from("user_state").upsert(
            { user_id: currentUser.id, module_key: key, payload: value, updated_at: ts },
            { onConflict: "user_id,module_key" });
          if (r && r.error) { console.error("Supabase Sync-Fehler:", r.error.message); markDirty(key); }
          else clearDirty(key);
        } catch (e) { console.warn("Sync nicht moeglich:", e && e.message); markDirty(key); }
        updateStatusBadge();
      };

      // Lesen: Module mit offenen Aenderungen nie mit dem alten Cloud-Stand ueberschreiben
      const origGet = Store.get.bind(Store);
      Store.get = async function (key, fallback) {
        if (fallback === undefined) fallback = null;
        const local = () => { const v = readLocal(key, undefined); return v !== undefined ? v : fallback; };
        if (readDirty().includes(key)) return local();
        try { return await origGet(key, fallback); } catch (e) { return local(); }
      };

      // Offene Aenderungen hochladen. Ist die Cloud-Version inzwischen neuer, gewinnt sie
      // und die lokale Kopie wird unter lifeosmeta_conflict_<modul> gesichert.
      async function flush() {
        const keys = readDirty();
        const out = { pending: keys.length, conflicts: [] };
        if (!keys.length || !ready() || !online()) return out;
        const tsMap = readTs();
        for (const key of keys) {
          const raw = localStorage.getItem("lifeos_" + key);
          let value;
          try { value = raw === null ? undefined : JSON.parse(raw); } catch (e) { value = undefined; }
          if (value === undefined) { clearDirty(key); continue; }
          const lts = tsMap[key] || new Date().toISOString();
          try {
            const q = await sbClient.from("user_state").select("updated_at")
              .eq("user_id", currentUser.id).eq("module_key", key).maybeSingle();
            if (q.error) throw new Error(q.error.message);
            if (q.data && Date.parse(q.data.updated_at) > Date.parse(lts)) {
              try { localStorage.setItem("lifeosmeta_conflict_" + key, JSON.stringify({ at: new Date().toISOString(), local_ts: lts, value })); } catch (e) {}
              out.conflicts.push(key); clearDirty(key); continue;
            }
            const up = await sbClient.from("user_state").upsert(
              { user_id: currentUser.id, module_key: key, payload: value, updated_at: lts },
              { onConflict: "user_id,module_key" });
            if (up.error) throw new Error(up.error.message);
            clearDirty(key);
          } catch (e) { out.error = e.message; break; }
        }
        out.pending = readDirty().length;
        return out;
      }

      // Pull: erst offene Aenderungen hochladen, dann Cloud-Stand holen
      const origPull = Store.pullCloudToLocal.bind(Store);
      Store.pullCloudToLocal = async function (force) {
        if (!ready() || !online()) return { changed: 0 };
        const f = await flush();
        if (f.conflicts.length) { console.warn("Offline-Konflikt, lokale Kopie gesichert:", f.conflicts.join(", ")); say("Konflikt: " + f.conflicts.join(", ")); }
        if (readDirty().length) return { changed: 0, error: "Es warten noch Aenderungen auf den Upload." };
        return origPull(force);
      };

      async function syncNow() {
        if (syncing || !online() || !sbClient) return;
        syncing = true; updateStatusBadge();
        try {
          if (!currentUser) {
            try { const s = await sbClient.auth.getSession(); currentUser = (s && s.data && s.data.session && s.data.session.user) || null; } catch (e) {}
          }
          if (currentUser) {
            const r = await Store.pullCloudToLocal();
            if (r && r.changed) renderView();
          }
        } catch (e) { console.warn("Sync-Fehler:", e && e.message); }
        syncing = false; updateStatusBadge();
      }

      function attach() {
        if (attached || !sbClient) return;
        attached = true;
        sbClient.auth.onAuthStateChange((ev, session) => {
          if (session && session.user && !currentUser) { currentUser = session.user; updateStatusBadge(); setTimeout(syncNow, 0); }
        });
      }

      // Start: nie an Supabase haengen bleiben (3,5 s Zeitlimit, Fehler abfangen)
      async function boot() {
        let done = false, late = false;
        const initP = Promise.resolve().then(() => initSupabase())
          .catch(e => console.warn("Supabase-Init:", e && e.message))
          .then(() => { done = true; });
        await Promise.race([initP, new Promise(r => setTimeout(r, 3500))]);
        if (!done) late = true;
        try { await renderView(); } catch (e) { console.error("renderView:", e); }
        initP.then(() => {
          attach(); updateStatusBadge();
          if (late) renderView();
          if (readDirty().length || (sbClient && !currentUser)) syncNow();
        });
      }

      window.addEventListener("online", () => { updateStatusBadge(); setTimeout(syncNow, 800); });
      window.addEventListener("offline", () => updateStatusBadge());
      document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "visible" && online() && (readDirty().length || (sbClient && !currentUser))) syncNow();
      });
      return { boot, syncNow, flush, pending: () => readDirty().length };
    })();
    /* OFFLINE_V1_END */
'''

SW = r'''// Service Worker (OFFLINE_V1): Seite und Skripte auch ohne Netz laden.
const CACHE = 'lifeos-v3';
const SHELL = ['./', './index.html', './manifest.webmanifest', './icon-192.png', './icon-512.png'];
// Fremd-Skripte der App. Sie kommen ohne CORS und sind "opaque": nur so werden sie auch gespeichert.
const CDN = [
  'https://cdn.tailwindcss.com/3.4.17',
  'https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js',
  'https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2'
];
const NO_CACHE_HOSTS = ['supabase.co', 'api.groq.com'];
const TIMEOUT_MS = 4000;

self.addEventListener('install', e => {
  e.waitUntil(
    caches.open(CACHE).then(c => Promise.allSettled([
      ...SHELL.map(u => c.add(u)),
      ...CDN.map(u => fetch(u, { mode: 'no-cors' }).then(r => c.put(u, r)))
    ]))
  );
  self.skipWaiting();
});

self.addEventListener('activate', e => {
  e.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k))))
  );
  self.clients.claim();
});

function networkFirst(req) {
  const nav = req.mode === 'navigate';
  const timeout = new Promise((_, rej) => setTimeout(() => rej(new Error('timeout')), TIMEOUT_MS));
  return Promise.race([fetch(req), timeout])
    .then(res => {
      if (res && (res.ok || res.type === 'opaque')) {
        const copy = res.clone();
        caches.open(CACHE).then(c => c.put(req, copy));
      }
      return res;
    })
    .catch(async () => {
      const hit = await caches.match(req, { ignoreSearch: nav });
      if (hit) return hit;
      if (nav) {
        const idx = (await caches.match('./index.html')) || (await caches.match('./'));
        if (idx) return idx;
      }
      return Response.error();
    });
}

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const host = new URL(req.url).hostname;
  if (NO_CACHE_HOSTS.some(h => host.endsWith(h))) return; // API nie cachen
  e.respondWith(networkFirst(req));
});
'''


def main() -> None:
    pfad = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("index.html")
    if not pfad.exists():
        sys.exit(f"Datei nicht gefunden: {pfad}")

    with open(pfad, encoding="utf-8", newline="") as f:
        src = f.read()
    eol = "\r\n" if "\r\n" in src else "\n"
    block = BLOCK.replace("\r\n", "\n").replace("\n", eol)

    # 1) Block einfuegen oder ersetzen (alles vor dem Schreiben pruefen)
    if START in src and END in src:
        pat = re.compile(re.escape(START) + r".*?" + re.escape(END), re.S)
        out = pat.sub(lambda m: block.rstrip("\r\n"), src, count=1)
        print("Offline-Block aktualisiert.")
    else:
        m = re.search(r"^[ \t]*function createMoneyModule\(hostEl\)\s*\{", src, re.M)
        if not m:
            sys.exit("Anker 'function createMoneyModule(hostEl)' nicht gefunden - nichts veraendert.")
        out = src[:m.start()] + "    " + block + eol + src[m.start():]
        print("Offline-Block eingefuegt.")

    # 2) Start der App: robust und mit Zeitlimit
    if "OfflineSync.boot()" in out:
        print("Start-Code war schon angepasst.")
    else:
        boot = re.compile(r"await initSupabase\(\);(\s*)await renderView\(\);")
        if len(boot.findall(out)) != 1:
            sys.exit("Start-Code ('await initSupabase(); await renderView();') nicht eindeutig gefunden - nichts veraendert.")
        out = boot.sub("await OfflineSync.boot();", out, count=1)
        print("Start-Code angepasst.")

    shutil.copyfile(pfad, str(pfad) + ".bak")
    with open(pfad, "w", encoding="utf-8", newline="") as f:
        f.write(out)
    print(f"OK: {pfad} ({len(src)} -> {len(out)} Zeichen), Backup: {pfad}.bak")

    # 3) Service Worker
    sw = pfad.parent / "sw.js"
    if sw.exists():
        shutil.copyfile(sw, str(sw) + ".bak")
    with open(sw, "w", encoding="utf-8", newline="\n") as f:
        f.write(SW)
    print(f"OK: {sw} geschrieben (Cache lifeos-v3).")


if __name__ == "__main__":
    main()
