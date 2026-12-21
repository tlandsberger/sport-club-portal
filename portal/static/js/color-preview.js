// Farben im Erscheinungsbild: blendet zu jedem Farbfeld (data-color-role) einen Farbwähler ein, hält beide gleich und
// zeigt die Farben sofort in der Vorschau (data-color-preview="light|dark"). Leere Felder nutzen den Platzhalter.
// Die Variablen setzt CSSOM (style.setProperty), das erlaubt die CSP auch ohne Inline-Styles.
(() => {
  const HEX = /^#[0-9a-fA-F]{6}$/;
  const CONTENT_ROLES = ["primary", "secondary", "accent", "neutral"];

  // Relative Leuchtdichte nach WCAG 2.1, wie branding.content_color auf dem Server.
  const luminance = (hex) => {
    const [r, g, b] = [1, 3, 5].map((i) => {
      const c = parseInt(hex.slice(i, i + 2), 16) / 255;
      return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const contentColor = (hex) => {
    const l = luminance(hex);
    return (l + 0.05) / 0.05 >= 1.05 / (l + 0.05) ? "#000000" : "#ffffff";
  };

  const modeOf = (input) => input.name.split("-")[0];

  for (const form of document.querySelectorAll("[data-color-form]")) {
    const inputs = [...form.querySelectorAll("input[data-color-role]")];

    const update = (input) => {
      const preview = form.querySelector(`[data-color-preview="${modeOf(input)}"]`);
      if (!preview) return;
      const value = input.value.trim();
      const color = HEX.test(value) ? value : input.dataset.default;
      if (!HEX.test(color)) return;
      const role = input.dataset.colorRole;
      preview.style.setProperty(`--color-${role}`, color);
      if (CONTENT_ROLES.includes(role)) preview.style.setProperty(`--color-${role}-content`, contentColor(color));
    };

    for (const input of inputs) {
      const picker = form.querySelector(`input[data-color-picker-for="${input.id}"]`);
      if (picker) {
        picker.hidden = false;
        picker.addEventListener("input", () => {
          input.value = picker.value;
          update(input);
        });
      }
      input.addEventListener("input", () => {
        const value = input.value.trim();
        if (picker) picker.value = HEX.test(value) ? value.toLowerCase() : input.dataset.default;
        update(input);
      });
      update(input);
    }
  }
})();
