import { expect, test, type Page } from "@playwright/test";
import { DEMO, expectNoA11yViolationsInBothSchemes, hrefOf, localDateTime, signedIn } from "./helpers";

// Erklärungen und Nachweise: Die Demo-Daten bringen „Ehrenkodex“, „Erweitertes Führungszeugnis“ (zwei Prüfungen) und
// den „Erste-Hilfe-Kurs“ der Leichtathletik mit. Die Tests bauen aufeinander auf; Ulfs eingereichter Erste-Hilfe-Nachweis
// bleibt ungeprüft, damit die Prüfliste auch in pages.spec.ts gefüllt ist.
test.describe.configure({ mode: "serial" });

const template = "Jugendschutz-Schulung";
const police = "Erweitertes Führungszeugnis";
const athlete = DEMO.athleticsTrainer;
const trainer = DEMO.turnenTrainer;

/** Datum vor n Tagen für Felder vom Typ date. */
function daysAgo(days: number): string {
  return localDateTime(-days, "00:00").slice(0, 10);
}

/** Link mit unsichtbarem Zusatz „: Vorlage (Person)“; im zugänglichen Namen steht davor ein Leerzeichen. */
function actionLink(page: Page, action: string, name: string, person: string) {
  return page.getByRole("link", { name: new RegExp(`^${action}\\s?: ${name} \\(${person}\\)$`) });
}

/** „Meine Nachweise“ öffnen und die Aktion zu einer Vorlage wählen. */
async function openRecord(page: Page, action: string, name: string, person: string) {
  await page.goto("/nachweise/");
  await actionLink(page, action, name, person).click();
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
}

/** Prüfliste öffnen und den Nachweis einer Person wählen. */
async function openReview(page: Page, name: string, person: string) {
  await page.goto("/nachweise/pruefen/");
  await actionLink(page, "Prüfen", name, person).click();
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
}

/** Führungszeugnis-Vermerk ausfüllen und bestätigen. */
async function confirmPolice(page: Page) {
  await page.getByLabel("Eingesehen am").fill(daysAgo(0));
  await page.getByLabel("Kein einschlägiger Eintrag").check();
  await page.getByRole("button", { name: "Bestätigen", exact: true }).click();
}

/** Stand einer Person in der Übersicht des Veranstalters. */
async function expectValid(page: Page, name: string, person: string) {
  await page.goto("/nachweise/uebersicht/");
  const card = page.getByRole("region", { name, exact: true });
  await card.locator("summary").click();
  await expect(card.getByRole("listitem").filter({ hasText: person }).getByText("gültig", { exact: true })).toBeVisible();
}

test("Abteilungsleiterin legt eine Vorlage für einen Nachweis an", async ({ browser }) => {
  const { context, page } = await signedIn(browser, DEMO.athleticsHead);
  await page.goto("/vorlagen/");
  await page.getByRole("link", { name: "Vorlage anlegen" }).click();
  await page.getByLabel("Art").selectOption("proof");
  await page.getByLabel("Name").fill(template);
  await page.getByLabel("Gültigkeit in Monaten").fill("36");
  await page.getByLabel("Anhang erlaubt").check();
  await page.getByRole("button", { name: "Anlegen", exact: true }).click();
  await expect(page.getByText(`Vorlage „${template}“ angelegt.`, { exact: false })).toBeVisible();
  await page.getByRole("link", { name: "Neue Version" }).click();
  await page.getByLabel("Text").fill("Beispieltext – vom Verein zu ersetzen.");
  await page.getByRole("button", { name: "Anlegen", exact: true }).click();
  await expect(page.getByText("Version 1 angelegt.")).toBeVisible();
  await context.close();
});

test("Übungsleiterin gibt eine Erklärung ab", async ({ browser }) => {
  const { context, page } = await signedIn(browser, trainer);
  await openRecord(page, "Lesen und abgeben", "Ehrenkodex", trainer.name);
  await page.getByRole("button", { name: "Erklärung abgeben" }).click();
  await expect(page.getByText("Erklärung „Ehrenkodex“ abgegeben.")).toBeVisible();
  await expect(page.getByText(new RegExp(`Abgegeben am .+ von ${trainer.name}\\.`))).toBeVisible();
  await page.goto("/nachweise/");
  await expect(actionLink(page, "Ansehen", "Ehrenkodex", trainer.name)).toBeVisible();
  await context.close();
});

test("Übungsleiter reicht einen Nachweis mit Anhang ein", async ({ browser }) => {
  const { context, page } = await signedIn(browser, athlete);
  await openRecord(page, "Einreichen", template, athlete.name);
  await page.getByLabel("Ausgestellt am").fill(daysAgo(7));
  await page.getByLabel("Datei").setInputFiles({
    name: "bescheinigung.pdf",
    mimeType: "application/pdf",
    buffer: Buffer.from("%PDF-1.4\n%%EOF\n"),
  });
  await page.getByRole("button", { name: "Einreichen", exact: true }).click();
  await expect(page.getByText(`Nachweis „${template}“ für ${athlete.name} eingereicht.`)).toBeVisible();
  await expect(page.getByText("Ein eingereichter Nachweis wird gerade geprüft.")).toBeVisible();
  await context.close();
});

test("Abteilungsleiterin prüft den Nachweis und nimmt ihn an", async ({ browser }) => {
  const { context, page } = await signedIn(browser, DEMO.athleticsHead);
  await openReview(page, template, athlete.name);
  const file = await page.request.get(await hrefOf(page.getByRole("link", { name: "bescheinigung.pdf" })));
  expect(file.status()).toBe(200);
  expect(file.headers()["content-type"]).toContain("application/pdf");
  await page.getByRole("button", { name: "Annehmen", exact: true }).click();
  await expect(page.getByText(`Nachweis „${template}“ von ${athlete.name} angenommen.`)).toBeVisible();
  await expectValid(page, template, athlete.name);
  await context.close();
});

test("Übungsleiterin meldet ihr Führungszeugnis", async ({ browser }) => {
  const { context, page } = await signedIn(browser, trainer);
  await openRecord(page, "Vorlage melden", police, trainer.name);
  await expect(page.getByLabel("Datei")).toHaveCount(0);
  await page.getByLabel("Ausgestellt am").fill(daysAgo(10));
  await page.getByRole("button", { name: "Vorlage melden", exact: true }).click();
  await expect(page.getByText(`Nachweis „${police}“ für ${trainer.name} eingereicht.`)).toBeVisible();
  await context.close();
});

test("Vereinsleiterin prüft das Führungszeugnis zuerst", async ({ browser }) => {
  const { context, page } = await signedIn(browser, DEMO.clubHead);
  await openReview(page, police, trainer.name);
  await expectNoA11yViolationsInBothSchemes(page);
  await confirmPolice(page);
  await expect(page.getByText("Deine Prüfung ist vermerkt (1 von 2 Prüfungen). Es braucht eine zweite Person.")).toBeVisible();
  await context.close();
});

test("Abteilungsleiter bestätigt das Führungszeugnis als zweite Person", async ({ browser }) => {
  const { context, page } = await signedIn(browser, DEMO.turnenHead);
  await openReview(page, police, trainer.name);
  await confirmPolice(page);
  await expect(page.getByText(`Nachweis „${police}“ von ${trainer.name} bestätigt.`)).toBeVisible();
  await expectValid(page, police, trainer.name);
  await context.close();
});
