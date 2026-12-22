import { expect, test, type Page } from "@playwright/test";
import { DEMO, expectNoA11yViolations, hrefOf, moreAction, signedIn } from "./helpers";

// Abrechnung von Paula Peters (Turnen): Die Demo-Daten haben einen abgelaufenen Monat mit einem bestätigten und einem
// offenen Einsatz. Die Tests bauen aufeinander auf; die Abrechnungen der Leichtathletik bleiben unberührt.
test.describe.configure({ mode: "serial" });

const trainer = DEMO.turnenTrainer;
const feedback = "Bitte prüfe die Minuten.";

/** Die Karte des Monats, den Paula bei Turnen abrechnet. */
function monthCard(page: Page) {
  return page.getByRole("region", { name: /· Turnen$/ });
}

async function confirmOpen(page: Page) {
  const open = page.getByRole("region", { name: "Noch bestätigen" });
  await open.getByRole("button", { name: "Bestätigen", exact: true }).first().click();
  await expect(page.getByText("Stunden bestätigt.", { exact: true })).toBeVisible();
}

async function submit(page: Page) {
  await monthCard(page).getByRole("button", { name: "Einreichen" }).click();
  await expect(page.getByText(/^Abrechnung für .+ von Paula Peters eingereicht\.$/)).toBeVisible();
  await expect(monthCard(page).getByText("eingereicht", { exact: true })).toBeVisible();
}

/** Prüfansicht des Monats mit Paulas Abrechnung (Abteilungsleiter Turnen). */
async function openReview(page: Page) {
  await page.goto("/abrechnungen/");
  await expect(page.getByRole("heading", { level: 1, name: "Abrechnungen – Turnen" })).toBeVisible();
  await page.getByRole("link", { name: /^Prüfansicht / }).first().click();
  await expect(page.getByRole("heading", { level: 1, name: /^Prüfansicht / })).toBeVisible();
}

test("Abteilungsleiterin legt einen Stundensatz an", async ({ browser }) => {
  const { context, page } = await signedIn(browser, DEMO.athleticsHead);
  await page.goto("/stundensaetze/");
  await expect(page.getByRole("heading", { level: 1, name: "Stundensätze – Leichtathletik" })).toBeVisible();
  // Gültig erst ab nächstem Jahr: ändert keinen Betrag der Demo-Daten
  const year = new Date().getFullYear() + 1;
  const form = page.getByRole("region", { name: "Satz hinzufügen" });
  await form.getByLabel("Übungsleiter").selectOption({ label: DEMO.athleticsTrainer.name });
  await form.getByLabel("Funktion").selectOption({ label: "Co-Trainer" });
  await form.getByLabel("Gültig ab").fill(`${year}-01-01`);
  await form.getByLabel("Betrag je Stunde (€)").fill("11,00");
  await form.getByRole("button", { name: "Hinzufügen" }).click();
  await expect(page.getByText(`Satz für ${DEMO.athleticsTrainer.name} als Co-Trainer ab 01.01.${year} angelegt.`)).toBeVisible();
  await context.close();
});

test("Übungsleiterin bestätigt Stunden und reicht die Abrechnung ein", async ({ browser }) => {
  const { context, page } = await signedIn(browser, trainer);
  await page.goto("/abrechnung/");
  await confirmOpen(page);
  await submit(page);
  await context.close();
});

test("Abteilungsleiter gibt die Abrechnung mit Rückmeldung zurück", async ({ browser }) => {
  const { context, page } = await signedIn(browser, DEMO.turnenHead);
  await openReview(page);
  await page.getByRole("link", { name: trainer.name, exact: true }).first().click();
  await expect(page.getByRole("heading", { level: 1, name: /^Abrechnung / })).toBeVisible();
  await moreAction(page, "button", "Zurückgeben");
  const dialog = page.getByRole("dialog", { name: "Abrechnung zurückgeben" });
  await dialog.getByLabel("Rückmeldung").fill(feedback);
  await dialog.getByRole("button", { name: "Zurückgeben", exact: true }).click();
  await expect(page.getByText(/^Abrechnung von Paula Peters für .+ zurückgegeben\.$/)).toBeVisible();
  await context.close();
});

test("Übungsleiterin sieht die Rückmeldung, kann zurückziehen und reicht erneut ein", async ({ browser }) => {
  const { context, page } = await signedIn(browser, trainer);
  await page.goto("/abrechnung/");
  const card = monthCard(page);
  await expect(card.getByText(`Rückmeldung: ${feedback}`)).toBeVisible();

  // Ohne bestätigte Stunden bietet die Seite „Zurückziehen“ an: Rückfrage zeigen und abbrechen.
  for (const count of [2, 1]) {
    await card.getByText(`Einsätze (${count})`, { exact: true }).click();
    await card.getByRole("button", { name: "Zurücknehmen", exact: true }).first().click();
    await expect(page.getByText("Bestätigung zurückgenommen.", { exact: true })).toBeVisible();
  }
  await card.getByRole("button", { name: /^Zurückziehen/ }).click();
  const dialog = page.getByRole("dialog", { name: /zurückziehen\?$/ });
  await expect(dialog).toBeVisible();
  await expectNoA11yViolations(page);
  await dialog.getByRole("link", { name: "Abbrechen" }).click();
  await expect(dialog).toBeHidden();

  await confirmOpen(page);
  await confirmOpen(page);
  await submit(page);
  await context.close();
});

test("Abteilungsleiter gibt frei und lädt PDF und CSV herunter", async ({ browser }) => {
  const { context, page } = await signedIn(browser, DEMO.turnenHead);
  await openReview(page);
  await page.getByRole("button", { name: `Abrechnung von ${trainer.name} freigeben` }).click();
  await expect(page.getByText(/^Abrechnung von Paula Peters für .+ freigegeben\.$/)).toBeVisible();

  // „CSV“ und „PDF“ stehen im Menü „Weitere Aktionen“; die Links genügen für den Abruf mit der Anmeldung
  const csv = await page.request.get(await hrefOf(page.locator('a[href$="/csv/"]')));
  expect(csv.status()).toBe(200);
  expect(csv.headers()["content-type"]).toContain("text/csv");
  expect(await csv.text()).toContain("Peters");

  await page.getByRole("link", { name: trainer.name, exact: true }).first().click();
  await expect(page.getByRole("heading", { level: 1, name: /^Abrechnung / })).toBeVisible();
  const pdf = await page.request.get(await hrefOf(page.locator('a[href$="/pdf/"]')));
  expect(pdf.status()).toBe(200);
  expect(pdf.headers()["content-type"]).toContain("application/pdf");
  expect((await pdf.body()).subarray(0, 5).toString()).toBe("%PDF-");
  await context.close();
});
