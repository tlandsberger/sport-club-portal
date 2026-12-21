import { expect, test, type Page } from "@playwright/test";
import { ADMIN_STATE, cssColor, departmentId, freshNotificationPermission, rgb } from "./helpers";

// Standard-Leitfarbe des hellen Themes (portal/assets/app.css, portal/club/branding.py DEFAULT_COLORS)
const DEFAULT_PRIMARY = "#1d4ed8";

test.use({ storageState: ADMIN_STATE, colorScheme: "light" });

async function saveClubPrimary(page: Page, color: string) {
  await page.goto("/verein/erscheinungsbild/");
  await page.locator("#id_light-primary").fill(color);
  await page.getByRole("button", { name: "Speichern" }).click();
  await expect(page.getByText("Erscheinungsbild gespeichert.")).toBeVisible();
}

async function setDepartmentBranding(page: Page, allowed: boolean) {
  await page.goto("/verein/erscheinungsbild/");
  await page.getByLabel("Abteilungen dürfen ein eigenes Erscheinungsbild verwenden").setChecked(allowed);
  await page.getByRole("button", { name: "Speichern" }).click();
  await expect(page.getByText("Erscheinungsbild gespeichert.")).toBeVisible();
}

test("Neue Leitfarbe des Vereins gilt sofort auf der Startseite", async ({ browser }) => {
  const color = "#b91c1c";
  const context = await browser.newContext({ storageState: ADMIN_STATE, colorScheme: "light" });
  await freshNotificationPermission(context);
  const page = await context.newPage();
  try {
    await saveClubPrimary(page, color);
    await page.goto("/");
    // Der Hinweis auf Push-Benachrichtigungen erscheint per JavaScript, sobald der Service Worker bereit ist
    const button = page.getByRole("button", { name: "Einschalten" });
    await expect(button).toBeVisible();
    expect(await cssColor(button)).toBe(rgb(color));
  } finally {
    await saveClubPrimary(page, "");
  }
  await page.goto("/");
  expect(await cssColor(page.getByRole("button", { name: "Einschalten" }))).toBe(rgb(DEFAULT_PRIMARY));
  await context.close();
});

test("Abteilungsbranding abgeschaltet: Abteilungsseite zeigt die Vereinsfarbe", async ({ page }) => {
  const color = "#047857";
  const path = `/verein/abteilungen/${await departmentId(page, "Turnen")}/erscheinungsbild/`;
  const save = page.getByRole("button", { name: "Speichern" });
  try {
    await page.goto(path);
    await page.locator("#id_light-primary").fill(color);
    await save.click();
    await expect(page.getByRole("heading", { level: 1, name: "Erscheinungsbild – Turnen" })).toBeVisible();
    expect(await cssColor(save)).toBe(rgb(color));

    await setDepartmentBranding(page, false);
    await page.goto(path);
    await expect(page.getByText("Der Verein hat das eigene Erscheinungsbild der Abteilungen ausgeschaltet.")).toBeVisible();
    expect(await cssColor(save)).toBe(rgb(DEFAULT_PRIMARY));
    // Die Farbe der Abteilung bleibt gespeichert
    await expect(page.locator("#id_light-primary")).toHaveValue(color);

    await setDepartmentBranding(page, true);
    await page.goto(path);
    expect(await cssColor(save)).toBe(rgb(color));
  } finally {
    await setDepartmentBranding(page, true);
    await page.goto(path);
    await page.locator("#id_light-primary").fill("");
    await save.click();
    await expect(page.getByRole("heading", { level: 1, name: "Erscheinungsbild – Turnen" })).toBeVisible();
  }
});
