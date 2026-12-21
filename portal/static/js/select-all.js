// Import-Vorschau: „Alle auswählen“ und „Keine auswählen“ für die Kästchen der Zeilen. Ohne JavaScript bleiben die
// Knöpfe versteckt, die Kästchen lassen sich einzeln setzen.
(() => {
  for (const form of document.querySelectorAll("form[data-selection]")) {
    const buttons = form.querySelector("[data-selection-buttons]");
    if (!buttons) continue;
    buttons.hidden = false;
    buttons.addEventListener("click", (event) => {
      const button = event.target.closest("[data-select]");
      if (!button) return;
      const checked = button.dataset.select === "all";
      for (const box of form.querySelectorAll('input[type=checkbox][name="row"]')) box.checked = checked;
    });
  }
})();
