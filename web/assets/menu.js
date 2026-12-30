/* Aufklappbares Menü für die Handy-Ansicht (Aussehen: layout.css).
   Am PC sind Leiste und Abdunklung per CSS ausgeblendet. */
document.addEventListener("DOMContentLoaded", () => {
  const aside = document.querySelector("body > aside");
  if (!aside) return;
  aside.id = aside.id || "sidebar";

  const bar = document.createElement("div");
  bar.className = "menu-bar";

  const button = document.createElement("button");
  button.type = "button";
  button.textContent = "☰";
  button.setAttribute("aria-label", "Menü öffnen");
  button.setAttribute("aria-controls", aside.id);
  button.setAttribute("aria-expanded", "false");

  const title = document.createElement("span");
  title.textContent = "ChaosBot";
  bar.append(button, title);

  const overlay = document.createElement("div");
  overlay.className = "menu-overlay";

  function setOpen(open) {
    document.body.classList.toggle("menu-open", open);
    button.setAttribute("aria-expanded", String(open));
  }

  button.addEventListener("click", () => setOpen(true));
  overlay.addEventListener("click", () => setOpen(false));
  document.addEventListener("keydown", event => {
    if (event.key === "Escape") setOpen(false);
  });
  // Nach Auswahl eines Menüpunkts direkt den Inhalt zeigen
  aside.querySelectorAll("nav button").forEach(item => item.addEventListener("click", () => setOpen(false)));

  // Gewählten Server auch bei geschlossenem Menü anzeigen
  const serverName = document.getElementById("serverName");
  const showServer = () => {
    const select = document.getElementById("guildSelect");
    const name = select?.selectedOptions[0]?.textContent || serverName?.textContent;
    if (name && name !== "—") title.textContent = name;
  };
  new MutationObserver(showServer).observe(aside, { childList: true, subtree: true, characterData: true });

  document.body.prepend(bar);
  document.body.append(overlay);
});
