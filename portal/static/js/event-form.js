// Formulare für Veranstaltungen und Zeitpläne: zeigt nur die Felder der gewählten Termin-Variante und des Rhythmus
// und bietet nur die Arten des gewählten Veranstalters an. Ohne JavaScript bleiben alle Felder sichtbar.
(() => {
  for (const form of document.querySelectorAll("form[data-event-form]")) {
    const toggle = (attribute, value) => {
      for (const element of form.querySelectorAll(`[${attribute}]`)) {
        element.hidden = !element.getAttribute(attribute).split(" ").includes(value);
      }
    };
    const organizer = form.querySelector('select[name="organizer"]');
    const type = form.querySelector('select[name="event_type"]');
    const update = () => {
      const mode = form.querySelector('input[name="dates_mode"]:checked');
      if (mode) toggle("data-dates-mode", mode.value);
      const repeat = form.querySelector('select[name="repeat"]');
      if (repeat) toggle("data-repeat", repeat.value);
      if (!organizer || !type) return;
      let found = false;
      for (const option of type.options) {
        if (!option.dataset.organizer) continue;
        const fits = option.dataset.organizer === organizer.value;
        option.hidden = !fits;
        option.disabled = !fits;
        if (!fits && option.selected) type.value = "";
        found = found || fits;
      }
      const field = form.querySelector("[data-type-field]");
      if (field) field.hidden = !found;
    };
    form.addEventListener("change", update);
    update();
  }
})();
