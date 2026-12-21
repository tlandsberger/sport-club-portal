// Sortierbare Katalog-Listen (<ul data-sortable-url="…">): Ziehen am Griff (SortableJS) und die Pfeil-Knöpfe, ohne die
// Seite neu zu laden. Nach jeder Änderung geht die komplette neue Reihenfolge (order=<id>&order=<id> …) per POST an die
// URL; das ist idempotent, schnelles Mehrfachklicken schadet nicht. Schlägt es fehl, lädt die Seite neu und zeigt den
// echten Stand. Ohne JavaScript senden die Pfeile weiter ihr Formular (#reihenfolge).
(() => {
  const list = document.querySelector("[data-sortable-url]");
  const form = document.getElementById("reihenfolge");
  if (!list || !form) return;
  const url = list.dataset.sortableUrl;
  const token = form.querySelector("input[name=csrfmiddlewaretoken]");
  const status = document.getElementById("sort-status");
  const rows = () => Array.from(list.children).filter((row) => row.id.startsWith("sort-"));
  const pkOf = (row) => row.id.slice("sort-".length);
  const nameOf = (row) => row.querySelector(".list-col-grow a")?.textContent.trim() ?? "";

  // Die Pfeile am Rand sind abgeschaltet: oben kein „nach oben“, unten kein „nach unten“.
  const refresh = () => {
    const all = rows();
    all.forEach((row, index) => {
      const up = row.querySelector("button[name=up]");
      const down = row.querySelector("button[name=down]");
      if (up) up.disabled = index === 0;
      if (down) down.disabled = index === all.length - 1;
    });
  };

  // Eine Anfrage nach der anderen, damit eine ältere Reihenfolge nie die neuere überschreibt.
  let queue = Promise.resolve();
  const save = () => {
    const body = new URLSearchParams();
    body.append("csrfmiddlewaretoken", token ? token.value : "");
    rows().forEach((row) => body.append("order", pkOf(row)));
    queue = queue
      .then(() => fetch(url, { method: "POST", body, credentials: "same-origin", headers: { "X-CSRFToken": token ? token.value : "" } }))
      .then((response) => {
        if (!response.ok) throw new Error(String(response.status));
      })
      .catch(() => window.location.reload());
  };

  const announce = (row, before) => {
    if (!status) return;
    const direction = rows().indexOf(row) < before ? "oben" : "unten";
    status.textContent = `„${nameOf(row)}“ nach ${direction} verschoben.`;
  };

  const moved = (row, before) => {
    refresh();
    announce(row, before);
    save();
  };

  // Pfeile: Zeile sofort im DOM verschieben, Fokus bleibt auf dem Knopf (am Rand auf dem anderen Pfeil).
  list.addEventListener("click", (event) => {
    const button = event.target.closest("button[name=up], button[name=down]");
    if (!button || button.disabled) return;
    const row = button.closest("li");
    if (!row || !row.id.startsWith("sort-")) return;
    event.preventDefault();
    const before = rows().indexOf(row);
    if (button.name === "up" && row.previousElementSibling) {
      row.parentNode.insertBefore(row, row.previousElementSibling);
    } else if (button.name === "down" && row.nextElementSibling) {
      row.parentNode.insertBefore(row.nextElementSibling, row);
    } else {
      return;
    }
    moved(row, before);
    const other = row.querySelector(`button[name=${button.name === "up" ? "down" : "up"}]`);
    (button.disabled && other ? other : button).focus();
  });

  // Ziehen: Der Griff ist nur mit JavaScript sinnvoll und wird deshalb erst hier eingeblendet.
  if (typeof window.Sortable === "function") {
    for (const handle of list.querySelectorAll(".sort-handle")) handle.classList.remove("hidden");
    let start = 0;
    window.Sortable.create(list, {
      handle: ".sort-handle",
      draggable: "li[id^=sort-]",
      animation: 150,
      onStart: (event) => {
        start = event.oldIndex;
      },
      onEnd: (event) => {
        if (event.oldIndex === event.newIndex) return;
        moved(event.item, start);
      },
    });
  }
})();
