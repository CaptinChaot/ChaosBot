/* Server-Auswahl fürs Dashboard. Wird in jedem Panel VOR dem eigentlichen Skript geladen.
 *
 * 1. Lädt von /api/guilds, welche Server der eingeloggte User öffnen darf.
 * 2. Hängt an jede /api/-Anfrage ?guild=<ID> an. Deshalb müssen die Panels selbst nichts davon wissen.
 * 3. Baut die Auswahl in die Sidebar ein.
 *
 * Die Auswahl liegt in sessionStorage, gilt also pro Tab: Zwei Tabs mit zwei Servern
 * kommen sich nicht in die Quere. Was erlaubt ist, entscheidet immer der Server (api/app.py).
 */
(() => {
  const KEY = "chaosbot_guild";
  const originalFetch = window.fetch.bind(window);

  function readChoice() {
    try { return sessionStorage.getItem(KEY); } catch (e) { return null; }
  }
  function saveChoice(id) {
    try { sessionStorage.setItem(KEY, id); } catch (e) { /* dann gilt der erste Server */ }
  }

  // Alle anderen /api/-Anfragen warten, bis feststeht, welcher Server gemeint ist
  const ready = (async () => {
    const res = await originalFetch("/api/guilds", { credentials: "include" });
    if (!res.ok) return { guilds: [], current: null };
    const data = await res.json();
    const current = data.guilds.find(g => g.id === readChoice()) || data.guilds[0] || null;
    return { ...data, current };
  })().catch(() => ({ guilds: [], current: null }));

  window.fetch = async (url, options) => {
    if (typeof url === "string" && url.startsWith("/api/")) {
      const { current } = await ready;
      if (current) url += (url.includes("?") ? "&" : "?") + "guild=" + encodeURIComponent(current.id);
    }
    return originalFetch(url, options);
  };

  function buildSelect({ guilds, current, bot_dev }) {
    const box = document.createElement("div");
    const label = document.createElement("label");
    label.className = "text-xs text-gray-500";
    label.textContent = "Server";
    label.htmlFor = "guildSelect";

    const select = document.createElement("select");
    select.id = "guildSelect";
    select.className = "mt-2 w-full bg-black/50 border border-gray-800 rounded-xl px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-chaosRed/60";
    guilds.forEach(g => {
      const option = document.createElement("option");
      option.value = g.id;
      option.textContent = g.name + (g.can_moderate ? "" : " (nur Ansicht)");
      option.selected = g.id === current.id;
      select.appendChild(option);
    });
    select.addEventListener("change", () => {
      const next = guilds.find(g => g.id === select.value);
      saveChoice(next.id);
      // Auf jedem Server kann man eine andere Rolle haben → passendes Panel öffnen.
      // Das Dev-Panel funktioniert für Bot-Devs mit jedem Server.
      const stay = bot_dev && location.pathname === "/dev";
      location.href = stay ? "/dev" : next.panel;
    });

    box.append(label, select);
    document.querySelector("aside > div").after(box);
  }

  function lockActions() {
    document.querySelectorAll("[data-action]").forEach(button => {
      button.disabled = true;
      button.style.opacity = "0.35";
      button.style.cursor = "not-allowed";
    });
    const state = document.getElementById("actionState");
    if (state) state.textContent = "Nur Ansicht: Auf diesem Server darfst du nicht moderieren.";
  }

  document.addEventListener("DOMContentLoaded", async () => {
    const data = await ready;
    if (!data.current) return;
    buildSelect(data);
    if (!data.current.can_moderate) lockActions();
  });
})();
