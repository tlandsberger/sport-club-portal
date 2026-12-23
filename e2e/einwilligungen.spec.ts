import { expect, test, type Page } from "@playwright/test";
import {
  DEMO,
  expectNoA11yViolationsInBothSchemes,
  GUESTS,
  guestPagePath,
  guestSignupPath,
  localDateTime,
  signedIn,
  signUpAsGuest,
} from "./helpers";

// Einwilligungen mit eigener Vorlage der Abteilung Turnen (eindeutiger Name, unabhängig von den Demo-Daten und der
// Reihenfolge der Specs). Die Tests bauen aufeinander auf; der letzte deaktiviert die Vorlage wieder, damit Übersicht,
// „Meine Daten“ und Gast-Seite in den übrigen Specs nur die Demo-Vorlage abfragen.
test.describe.configure({ mode: "serial" });

const template = `Trainingsfotos ${Date.now()}`;
const member = DEMO.turnenTrainer;
const paperPerson = DEMO.turnenAdmin;

/** Karte bzw. Zeile der eigenen Vorlage auf einer Seite mit dem Abschnitt „Einwilligungen“. */
function consentItem(page: Page) {
  return page.getByRole("region", { name: "Einwilligungen" }).getByRole("listitem").filter({ hasText: template });
}

/** „Meine Daten“ öffnen und die eigene Einwilligung wählen. */
async function openConsent(page: Page) {
  await page.goto("/meine-daten/");
  await consentItem(page).getByRole("link", { name: /^Lesen und entscheiden/ }).click();
  await expect(page.getByRole("heading", { level: 1, name: template })).toBeVisible();
}

test("Abteilungsleiter legt eine Vorlage für eine Einwilligung an", async ({ browser }) => {
  const { context, page } = await signedIn(browser, DEMO.turnenHead);
  await page.goto("/vorlagen/");
  await page.getByRole("link", { name: "Vorlage anlegen" }).click();
  await page.getByLabel("Art").selectOption("consent");
  await page.getByLabel("Name").fill(template);
  await page.getByLabel("Abteilungsmitglieder").check();
  await page.getByLabel("Gäste").check();
  await page.getByRole("button", { name: "Anlegen", exact: true }).click();
  await expect(page.getByText(`Vorlage „${template}“ angelegt.`, { exact: false })).toBeVisible();
  await page.getByRole("link", { name: "Neue Version" }).click();
  await page.getByLabel("Text").fill("Beispieltext – vom Verein zu ersetzen.");
  await page.getByRole("button", { name: "Anlegen", exact: true }).click();
  await expect(page.getByText("Version 1 angelegt.")).toBeVisible();
  await context.close();
});

test("Mitglied willigt unter „Meine Daten“ ein und widerruft mit Rückfrage", async ({ browser }) => {
  const { context, page } = await signedIn(browser, member);
  await openConsent(page);
  await page.getByRole("button", { name: "Einwilligen", exact: true }).click();
  await expect(page.getByText(`Einwilligung „${template}“ erteilt.`)).toBeVisible();

  const dialog = page.getByRole("dialog", { name: `Einwilligung „${template}“ widerrufen?` });
  await page.getByRole("button", { name: "Widerrufen", exact: true }).click();
  await expect(dialog).toBeVisible();
  await expectNoA11yViolationsInBothSchemes(page);
  await dialog.getByRole("link", { name: "Abbrechen" }).click();
  await expect(dialog).toBeHidden();
  await page.getByRole("button", { name: "Widerrufen", exact: true }).click();
  await dialog.getByRole("button", { name: "Widerrufen", exact: true }).click();
  await expect(page.getByText(`Einwilligung „${template}“ widerrufen.`)).toBeVisible();

  const history = page.getByRole("region", { name: "Verlauf" }).getByRole("listitem");
  await expect(history).toHaveCount(2);
  await page.goto("/meine-daten/");
  await expect(consentItem(page).getByText("widerrufen", { exact: true })).toBeVisible();
  await context.close();
});

test("Abteilungsleiter erfasst eine Einwilligung auf Papier", async ({ browser }) => {
  const { context, page } = await signedIn(browser, DEMO.turnenHead);
  await page.goto("/nachweise/uebersicht/");
  const card = page.getByRole("region", { name: template, exact: true });
  await card.locator("summary").click();
  // Link mit unsichtbarem Zusatz „: Vorlage (Person)“
  await card
    .getByRole("link", { name: new RegExp(`^Auf Papier erfassen\\s?: ${template} \\(${paperPerson.name}\\)$`) })
    .click();
  await expect(page.getByRole("heading", { level: 1, name: template })).toBeVisible();
  await page.getByLabel("Ja, eingewilligt").check();
  await page.getByLabel("Unterschrieben am").fill(localDateTime(-3, "00:00").slice(0, 10));
  await page.getByRole("button", { name: "Erfassen", exact: true }).click();
  await expect(page.getByText(`Einwilligung „${template}“ für ${paperPerson.name} erfasst.`)).toBeVisible();
  await expect(page.getByRole("region", { name: "Verlauf" }).getByText(`erfasst von ${DEMO.turnenHead.name}`)).toBeVisible();
  await expectNoA11yViolationsInBothSchemes(page);
  await context.close();
});

test("Gast-Seite: minderjährige Gäste nur mit Namen der erziehungsberechtigten Person", async ({ browser }) => {
  const path = await guestSignupPath(browser);
  const guest = { firstName: "Gina", lastName: `Einwilligtest${Date.now()}`, email: `gast-einw-${Date.now()}@gast.example` };
  const context = await browser.newContext();
  const page = await context.newPage();
  // Geburtsdatum 2012: minderjährig (``signUpAsGuest``)
  await signUpAsGuest(page, path, guest);
  await page.goto(guestPagePath(guest.email));
  await page.getByRole("button", { name: "Anmeldung bestätigen" }).click();
  await expect(page.getByText(/^Danke, deine Anmeldung ist bestätigt\./)).toBeVisible();

  const item = consentItem(page);
  const guardian = item.getByLabel("Name der erziehungsberechtigten Person");
  const agree = item.getByRole("button", { name: /^Einwilligen/ });
  await expect(guardian).toHaveAttribute("required", "");
  // Leer hält schon der Browser an, nur Leerzeichen lehnt der Server ab
  await agree.click();
  expect(await guardian.evaluate((input: HTMLInputElement) => input.validity.valueMissing)).toBe(true);
  await guardian.fill("   ");
  await agree.click();
  await expect(page.getByText("Gib den Namen der erziehungsberechtigten Person an.")).toBeVisible();
  await expect(consentItem(page).getByText("offen", { exact: true })).toBeVisible();

  await guardian.fill("Gerd Gast");
  await agree.click();
  await expect(page.getByText(`Einwilligung „${template}“ erteilt.`)).toBeVisible();
  await expect(consentItem(page).getByText("eingewilligt", { exact: true })).toBeVisible();
  await expectNoA11yViolationsInBothSchemes(page);

  // Absagen: Nur angemeldete Gäste stehen in der Personenliste von Turnen (visual.spec.ts)
  await page.getByRole("button", { name: new RegExp(`^Absagen: ${GUESTS.event}`) }).click();
  await expect(page.getByText(/^Du hast für .* abgesagt\.$/)).toBeVisible();
  await context.close();
});

test("Abteilungsleiter deaktiviert die Vorlage wieder", async ({ browser }) => {
  const { context, page } = await signedIn(browser, DEMO.turnenHead);
  await page.goto("/vorlagen/");
  await page.getByRole("link", { name: template, exact: true }).click();
  await page.getByLabel("Aktiv").uncheck();
  await page.getByRole("button", { name: "Speichern" }).click();
  await expect(page.getByText(`Vorlage „${template}“ gespeichert.`)).toBeVisible();
  await context.close();
});
