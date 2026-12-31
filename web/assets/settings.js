/* Einstellungs-Seite im Dashboard (Admin- und Dev-Panel).
 * Baut sich komplett aus /api/settings. Neue Einstellungen trägt man in utils/settings_schema.py ein.
 * Namen von Channels und Rollen kommen immer über textContent rein, nie über innerHTML.
 */
(() => {
  const EMPTY = { text: "— aus —", voice: "— aus —", category: "— aus —", role: "— keine —" };
  const PREFIX = { text: "# ", voice: "🔊 ", category: "📁 ", role: "@" };
  let box, bar, state, saveButton;
  let inputs = {};       // Feld-ID → Eingabe
  let toggles = {};      // Modul (oder "automod") → Schalter
  let start = {};        // Werte beim Laden, um nur Änderungen zu schicken

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function buildSelect(field, options) {
    const select = el("select", "set-input");
    select.append(new Option(EMPTY[field.type], ""));
    const groups = {};
    options.forEach(o => {
      const option = new Option(PREFIX[field.type] + o.name, o.id);
      if (!o.group) return select.append(option);
      if (!groups[o.group]) {
        groups[o.group] = el("optgroup");
        groups[o.group].label = o.group;
        select.append(groups[o.group]);
      }
      groups[o.group].append(option);
    });
    // Gespeichert, aber auf Discord gelöscht: anzeigen statt still auf "aus" springen
    if (field.value && !options.some(o => o.id === field.value)) {
      select.append(new Option("⚠️ gibt es nicht mehr", field.value));
    }
    select.value = field.value;
    return select;
  }

  function buildField(field, data) {
    const row = el("div", "set-field");
    const label = el("label", "set-label", field.label);
    let input;
    if (field.type === "lines") {
      input = el("textarea", "set-input set-lines");
      input.rows = 7;
      input.value = field.value;
      input.placeholder = field.placeholder;
    } else if (field.type === "string" || field.type === "positions") {
      input = el("input", "set-input");
      input.type = "text";
      input.value = field.value;
      input.placeholder = field.type === "positions" ? "z. B. Supporter, Moderator" : "z. B. captinchaot";
    } else {
      input = buildSelect(field, data.options[field.type]);
    }
    input.id = "set-" + field.id;
    label.htmlFor = input.id;
    input.disabled = !data.can_edit;
    input.addEventListener("input", refreshBar);
    inputs[field.id] = input;
    start[field.id] = input.value;
    row.append(label, input, el("p", "set-error"));
    if (field.hint) row.append(el("p", "set-warn", field.hint));
    return row;
  }

  function buildToggle(key, name, hint, on, canEdit) {
    const row = el("label", "set-toggle");
    const text = el("span");
    text.append(el("span", "set-toggle-name", name), el("span", "set-hint", hint));
    const input = el("input");
    input.type = "checkbox";
    input.checked = on;
    input.disabled = !canEdit;
    input.addEventListener("change", refreshBar);
    toggles[key] = input;
    start["toggle:" + key] = on;
    row.append(text, input, el("span", "set-switch"));
    return row;
  }

  function card(title, hint) {
    const node = el("div", "set-card");
    node.append(el("h3", "set-title", title));
    if (hint) node.append(el("p", "set-hint", hint));
    return node;
  }

  function changes() {
    const result = { changes: {}, modules: {} };
    Object.entries(inputs).forEach(([id, input]) => {
      if (input.value.trim() !== start[id]) result.changes[id] = input.value.trim();
    });
    Object.entries(toggles).forEach(([key, input]) => {
      if (input.checked === start["toggle:" + key]) return;
      if (key.startsWith("automod")) result[key] = input.checked;
      else result.modules[key] = input.checked;
    });
    return result;
  }

  function count() {
    const c = changes();
    return Object.keys(c.changes).length + Object.keys(c.modules).length + ("automod" in c) + ("automod_invites" in c);
  }

  function refreshBar() {
    const n = count();
    bar.classList.toggle("set-bar-open", n > 0);
    if (n > 0) say(n === 1 ? "1 Änderung" : n + " Änderungen", "");
    // Einstellungen von ausgeschalteten Modulen blass anzeigen
    box.querySelectorAll("[data-module]").forEach(node => {
      node.classList.toggle("set-off", !toggles[node.dataset.module]?.checked);
    });
  }

  function say(text, kind) {
    state.textContent = text;
    state.className = "set-state " + kind;
  }

  async function save() {
    saveButton.disabled = true;
    say("Speichert …", "");
    box.querySelectorAll(".set-error").forEach(node => { node.textContent = ""; });
    try {
      const res = await fetch("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(changes()),
        credentials: "include",
      });
      const data = await res.json();
      if (data.ok) {
        await load();
        bar.classList.add("set-bar-open");
        say("✅ " + data.message, "set-good");
        setTimeout(() => { if (count() === 0) bar.classList.remove("set-bar-open"); }, 2500);
      } else {
        Object.entries(data.errors || {}).forEach(([id, text]) => {
          if (inputs[id]) inputs[id].parentNode.querySelector(".set-error").textContent = text;
        });
        box.querySelector(".set-error:not(:empty)")?.parentNode.scrollIntoView({ block: "center", behavior: "smooth" });
        say(data.message || data.detail || "Fehler", "set-bad");
      }
    } catch (e) {
      say("Keine Verbindung. Bitte nochmal versuchen.", "set-bad");
    }
    saveButton.disabled = false;
  }

  async function load() {
    const res = await fetch("/api/settings", { credentials: "include" });
    if (!res.ok) {
      box.replaceChildren(el("p", "set-hint", "Die Einstellungen konnten nicht geladen werden."));
      return;
    }
    const data = await res.json();
    inputs = {}; toggles = {}; start = {};
    const cards = [];

    if (!data.can_edit) {
      cards.push(el("p", "set-note", "Nur Ansicht: Ändern dürfen das nur der Inhaber und Leute mit Discord-Administrator. Auf dem Hauptserver nur Owner."));
    }

    const mods = card("Module", "Ausgeschaltete Module und ihre Befehle sind auf deinem Server komplett weg. Gespeichertes bleibt erhalten.");
    data.modules.forEach(m => mods.append(buildToggle(m.key, m.label, m.commands.join(", "), m.on, data.can_edit)));
    if (data.automod !== null) {
      mods.append(buildToggle("automod", "AutoMod", "Löscht Spam, Beleidigungen und Nachrichten in GROSSBUCHSTABEN.", data.automod, data.can_edit));
    }
    mods.append(buildToggle("automod_invites", "AutoMod: fremde Einladungen",
      "Löscht Links zu anderen Discord-Servern und verwarnt. Links zu deinem Server bleiben. Läuft nur, wenn AutoMod an ist.",
      data.automod_invites, data.can_edit));
    cards.push(mods);

    data.groups.forEach(g => {
      const node = card(g.title, g.hint);
      if (g.module) node.dataset.module = g.module;
      const grid = el("div", "set-grid");
      g.fields.forEach(f => grid.append(buildField(f, data)));
      node.append(grid);
      cards.push(node);
    });
    box.replaceChildren(...cards);
    refreshBar();
  }

  document.addEventListener("DOMContentLoaded", () => {
    const section = document.getElementById("sec-settings");
    if (!section) return;
    box = el("div", "set-list");
    box.append(el("p", "set-hint", "Lädt …"));
    bar = el("div", "set-bar");
    state = el("span", "set-state");
    state.setAttribute("role", "status");
    const reset = el("button", "set-button", "Verwerfen");
    reset.addEventListener("click", load);
    saveButton = el("button", "set-button set-primary", "Speichern");
    saveButton.addEventListener("click", save);
    bar.append(state, reset, saveButton);
    section.replaceChildren(box, bar);
    load();
    window.addEventListener("beforeunload", event => { if (count() > 0) event.preventDefault(); });
  });
})();
