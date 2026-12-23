import { readFileSync } from "node:fs";
import { expect, test, type Page } from "@playwright/test";
import {
  ADMIN_STATE,
  DEMO,
  expectNoA11yViolationsInBothSchemes,
  moreAction,
  signedIn,
} from "./helpers";

// Vorgemerkte Personen aus den Demo-Daten (portal/privacy/demo.py): Doris ohne, Otto mit Löschsperre.
const SCHEDULED = { name: "Dorn, Doris", held: "Ortmann, Otto" };

/** Alle Schlüssel eines JSON-Werts, auch die verschachtelten. */
function keys(value: unknown): string[] {
  if (Array.isArray(value)) return value.flatMap(keys);
  if (value === null || typeof value !== "object") return [];
  return Object.entries(value).flatMap(([key, child]) => [key, ...keys(child)]);
}

/** Klick, der eine Datei lädt: Dateiname und Inhalt. */
async function download(page: Page, click: () => Promise<void>) {
  const [file] = await Promise.all([page.waitForEvent("download"), click()]);
  return { name: file.suggestedFilename(), content: readFileSync(await file.path()) };
}

test("Elternteil lädt die Auskunft des Kindes als PDF und JSON herunter", async ({ browser }) => {
  const { context, page } = await signedIn(browser, DEMO.parent);
  await page.goto("/meine-daten/");
  await page.getByRole("navigation", { name: "Person wählen" }).getByRole("link", { name: "Mia", exact: true }).click();
  const section = page.getByRole("region", { name: "Auskunft" });
  // Der Name der Person steht nur für Screenreader im Link; Chromium setzt davor ein Leerzeichen
  await section.getByRole("link", { name: new RegExp(`^Auskunft ansehen ?: ${DEMO.child.name}$`) }).click();
  await expect(page.getByRole("heading", { level: 1, name: `Auskunft für ${DEMO.child.name}` })).toBeVisible();
  await expectNoA11yViolationsInBothSchemes(page);

  const pdf = await download(page, () => page.getByRole("link", { name: "Als PDF", exact: true }).click());
  expect(pdf.name).toMatch(/^auskunft-meyer-\d{4}-\d{2}-\d{2}\.pdf$/);
  expect(pdf.content.subarray(0, 5).toString()).toBe("%PDF-");

  const json = await download(page, () => moreAction(page, "link", "Als JSON"));
  expect(json.name).toMatch(/^auskunft-meyer-\d{4}-\d{2}-\d{2}\.json$/);
  const data: unknown = JSON.parse(json.content.toString("utf-8"));
  const found = keys(data);
  expect(found.length).toBeGreaterThan(0);
  expect(found.filter((key) => /token/i.test(key))).toEqual([]);
  await context.close();
});

test.describe("Verwaltung", () => {
  test.use({ storageState: ADMIN_STATE });

  test("Vereinsadministrator löscht eine Person", async ({ page }) => {
    // Eigene Person je Lauf: unabhängig von Demo-Daten und anderen Specs
    const last = `Loeschtest${Date.now()}`;
    const name = `Delia ${last}`;
    await page.goto("/personen/neu/");
    await page.getByLabel("Vorname").fill("Delia");
    await page.getByLabel("Nachname").fill(last);
    await page.getByLabel("Geburtsdatum").fill("1990-05-05");
    await page.getByRole("button", { name: "Anlegen" }).click();
    await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();

    await moreAction(page, "link", "Person löschen");
    await expect(page.getByRole("heading", { level: 1, name: `${name} löschen` })).toBeVisible();
    const confirm = page.getByLabel("Ich habe verstanden, dass das nicht rückgängig zu machen ist.");
    const remove = page.getByRole("button", { name: "Person löschen" });
    // Ohne Häkchen hält der Browser das Formular an
    await remove.click();
    expect(await confirm.evaluate((input: HTMLInputElement) => input.validity.valueMissing)).toBe(true);
    await expect(page.getByRole("heading", { level: 1, name: `${name} löschen` })).toBeVisible();
    await confirm.check();
    await remove.click();
    await expect(page.getByText(`${name} wurde gelöscht.`)).toBeVisible();

    await page.goto(`/personen/?q=${last}`);
    await expect(page.getByText("Keine Personen gefunden.")).toBeVisible();
  });

  test("Personenliste filtert „Löschung vorgemerkt“", async ({ page }) => {
    await page.goto("/personen/");
    await page.getByLabel("Löschung vorgemerkt").check();
    await page.getByRole("button", { name: "Anzeigen" }).click();
    const departed = page.getByRole("row").filter({ has: page.getByRole("link", { name: SCHEDULED.name, exact: true }) });
    await expect(departed.getByText(/^Löschung am \d{2}\.\d{2}\.\d{4}$/)).toBeVisible();
    const held = page.getByRole("row").filter({ has: page.getByRole("link", { name: SCHEDULED.held, exact: true }) });
    await expect(held.getByText("Löschung wartet auf Freigabe einer Abrechnung")).toBeVisible();
    await expect(page.getByRole("link", { name: "Meyer, Mia", exact: true })).toHaveCount(0);
    await expectNoA11yViolationsInBothSchemes(page);
  });
});
