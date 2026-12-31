/* Vorschau auf der Startseite. Die Vorlagen kommen aus utils/server_layout.py (TEMPLATES),
 * eine neue Server-Art taucht hier also von selbst auf. Lädt sie nicht, bleibt der Bereich unsichtbar. */
(async () => {
  const section = document.getElementById("aufbau");
  const jump = document.querySelector('a[href="#aufbau"]');

  function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function show(template) {
    section.querySelector(".roles").replaceChildren(...template.roles.map(role => {
      const item = el("li", role.name);
      item.style.setProperty("--role", role.color);
      return item;
    }));
    const server = section.querySelector(".server");
    server.replaceChildren(...template.categories.flatMap(category => {
      const list = el("ul");
      category.channels.forEach(channel => {
        const item = el("li");
        item.append(el("span", channel.voice ? "🔊" : "#"), el("span", channel.name));
        if (channel.private) item.append(el("span", "nur Team", "lock"));
        list.append(item);
      });
      return category.channels.length ? [el("h4", category.name), list] : [el("h4", category.name)];
    }));
    server.scrollTop = 0;
  }

  try {
    const res = await fetch("/vorlagen.json");
    if (!res.ok) throw new Error(res.status);
    const templates = await res.json();
    const picker = section.querySelector(".picker");
    templates.forEach(template => {
      const button = el("button", template.label);
      button.type = "button";
      button.addEventListener("click", () => {
        picker.querySelectorAll("button").forEach(b => b.setAttribute("aria-pressed", b === button));
        show(template);
      });
      button.setAttribute("aria-pressed", "false");
      picker.append(button);
    });
    picker.firstElementChild.click();
    section.hidden = false;
  } catch (e) {
    jump.remove();
  }
})();
