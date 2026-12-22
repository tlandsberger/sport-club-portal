import { expect, test } from "@playwright/test";
import {
  DEMO,
  GUESTS,
  guestPagePath,
  guestSignupPath,
  hrefOf,
  lastMailTo,
  moreAction,
  openMoreActions,
  signedIn,
  signUpAsGuest,
} from "./helpers";

// Gäste und Extras. Die Demo-Daten bringen „Schnupperturnen“ (Turnen, „Gäste willkommen“) mit einem Termin, einem
// öffentlichen Anhang und dem Gast Jonas Jung; Paula Peters ist dort Übungsleiterin.
// Gäste, die hier entstehen, sagen am Ende ab: Nur angemeldete Gäste stehen in der Personenliste von Turnen, die
// visual.spec.ts als Bild festhält.

test("Gast meldet sich über den Anmeldelink an, bestätigt und sagt ab", async ({ browser }) => {
  const path = await guestSignupPath(browser);
  const guest = { firstName: "Gesa", lastName: `Linktest${Date.now()}`, email: `gast-${Date.now()}@gast.example` };
  const context = await browser.newContext();
  const page = await context.newPage();
  await signUpAsGuest(page, path, guest);

  await page.goto(guestPagePath(guest.email));
  await expect(page.getByRole("heading", { level: 1, name: `Hallo ${guest.firstName}` })).toBeVisible();
  await expect(page.getByText("Bitte bestätige deine Anmeldung", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Anmeldung bestätigen" }).click();
  await expect(page.getByText(/^Danke, deine Anmeldung ist bestätigt\./)).toBeVisible();
  expect(lastMailTo(guest.email)).toContain("text/calendar");

  const attachment = await hrefOf(page.getByRole("link", { name: GUESTS.attachment, exact: true }));
  const file = await page.request.get(attachment);
  expect(file.status()).toBe(200);
  expect(file.headers()["content-type"]).toBe("application/pdf");

  await page.getByRole("button", { name: new RegExp(`^Absagen: ${GUESTS.event}`) }).click();
  await expect(page.getByText(/^Du hast für .* abgesagt\.$/)).toBeVisible();
  await expect(page.getByRole("button", { name: new RegExp(`^Absagen: ${GUESTS.event}`) })).toHaveCount(0);
  await context.close();
});

test("Übungsleiterin trägt einen Gast ein", async ({ browser }) => {
  const guest = { firstName: "Gustav", lastName: `Hallentest${Date.now()}`, email: `gast-halle-${Date.now()}@gast.example` };
  const name = `${guest.firstName} ${guest.lastName}`;
  const { context, page } = await signedIn(browser, DEMO.turnenTrainer);
  await page.goto("/termine/");
  await page.getByRole("link", { name: GUESTS.event, exact: true }).click();
  await moreAction(page, "link", "Gast eintragen");
  await expect(page.getByRole("heading", { level: 1, name: "Gast eintragen" })).toBeVisible();
  await page.getByLabel("Vorname").fill(guest.firstName);
  await page.getByLabel("Nachname").fill(guest.lastName);
  await page.getByLabel("Geburtsdatum").fill("2011-06-07");
  await page.getByLabel("E-Mail", { exact: true }).fill(guest.email);
  await page.getByLabel("Der Gast ist mit dem Datenschutzhinweis einverstanden").check();
  await page.getByRole("button", { name: "Eintragen", exact: true }).click();
  await expect(page.getByText(`${name} ist als Gast eingetragen.`)).toBeVisible();
  const row = page.getByRole("row").filter({ hasText: name });
  await expect(row.getByText("Gast", { exact: true })).toBeVisible();
  expect(guestPagePath(guest.email)).toMatch(/^\/gast\//);

  await page.getByRole("button", { name: `${name} abmelden` }).click();
  await expect(page.getByRole("button", { name: `${name} abmelden` })).toHaveCount(0);
  await context.close();
});

test("Schnellzugang per Code auf „Termine“", async ({ browser }) => {
  const trainer = await signedIn(browser, DEMO.athleticsTrainer);
  await trainer.page.goto("/termine/");
  const occurrence = await hrefOf(trainer.page.getByRole("link", { name: "Lauftraining", exact: true }));
  await trainer.page.goto(occurrence);
  const code = await trainer.page.getByRole("region", { name: "Schnellzugang" }).locator(".font-mono").innerText();
  await trainer.context.close();

  const { context, page } = await signedIn(browser, DEMO.athlete);
  await page.goto("/termine/");
  const form = page.getByRole("form", { name: "Schnellzugang" });
  // Kleinschreibung und Bindestrich sind egal
  await form.getByLabel("Code").fill(`${code.slice(0, 3)}-${code.slice(3)}`.toLowerCase());
  await form.getByRole("button", { name: "Öffnen" }).click();
  await expect(page).toHaveURL(new RegExp(`${occurrence}$`));
  await expect(page.getByRole("heading", { level: 1, name: "Lauftraining" })).toBeVisible();
  await context.close();
});

test("Mitglied abonniert den Kalender", async ({ browser, request }) => {
  const { context, page } = await signedIn(browser, DEMO.athlete);
  await page.goto("/termine/");
  await moreAction(page, "link", "Kalender abonnieren");
  await expect(page.getByRole("heading", { level: 1, name: "Kalender abonnieren" })).toBeVisible();
  const subscribe = page.getByRole("link", { name: `Im Kalender abonnieren (${DEMO.athlete.name})` });
  await expect(subscribe).toHaveAttribute("href", /^webcal:\/\/.+\.ics$/);
  const link = await page.getByRole("textbox", { name: `Link für ${DEMO.athlete.name}` }).inputValue();
  const feed = await request.get(new URL(link).pathname);
  expect(feed.status()).toBe(200);
  expect(feed.headers()["content-type"]).toContain("text/calendar");
  expect(await feed.text()).toContain("BEGIN:VCALENDAR");
  await context.close();
});

test("Abteilungsadministratorin lädt einen Anhang hoch und wieder herunter", async ({ browser }) => {
  const { context, page } = await signedIn(browser, DEMO.athleticsAdmin);
  await page.goto("/veranstaltungen/");
  await page.getByRole("link", { name: "Lauftraining", exact: true }).click();
  await page.getByRole("link", { name: "Anhang hochladen" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Anhang hochladen" })).toBeVisible();
  // Geprüft werden Endung und Größe, nicht der Inhalt
  const content = Buffer.from("Ausschreibung für den TSV Musterstadt");
  const mimeType = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
  await page.getByLabel(/^Datei \(/).setInputFiles({ name: "ausschreibung.docx", mimeType, buffer: content });
  await page.getByLabel("Bezeichnung").fill("Ausschreibung");
  await page.getByRole("button", { name: "Hochladen" }).click();
  await expect(page.getByText("Anhang „Ausschreibung“ hochgeladen.")).toBeVisible();

  const link = page.getByRole("region", { name: "Anhänge" }).getByRole("link", { name: "Ausschreibung", exact: true });
  const file = await page.request.get(await hrefOf(link));
  expect(file.headers()["content-type"]).toBe(mimeType);
  expect(await file.body()).toEqual(content);
  const downloading = page.waitForEvent("download");
  await link.click();
  expect((await downloading).suggestedFilename()).toBe("ausschreibung.docx");

  // Wieder löschen: Die Bilder der Hilfe zeigen diese Veranstaltung
  await page.getByRole("button", { name: "„Ausschreibung“ löschen" }).click();
  await page.getByRole("button", { name: "Löschen", exact: true }).click();
  await expect(page.getByText("Anhang „Ausschreibung“ gelöscht.")).toBeVisible();
  await context.close();
});

test("Excel-Export für Veranstaltung und Termin", async ({ browser }) => {
  const xlsx = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";
  const { context, page } = await signedIn(browser, DEMO.athleticsAdmin);
  await page.goto("/veranstaltungen/");
  await page.getByRole("link", { name: "Lauftraining", exact: true }).click();
  const occurrence = await hrefOf(
    page.getByRole("region", { name: "Kommende Termine" }).locator('a[href^="/termine/"]'),
  );
  await moreAction(page, "link", "Excel-Export");
  await expect(page.getByRole("heading", { level: 1, name: "Excel-Export" })).toBeVisible();
  const downloading = page.waitForEvent("download");
  await page.getByRole("button", { name: "Herunterladen" }).click();
  expect((await downloading).suggestedFilename()).toBe("veranstaltung-lauftraining.xlsx");

  await page.goto(occurrence);
  await openMoreActions(page);
  const file = await page.request.get(await hrefOf(page.getByRole("link", { name: "Excel-Export", exact: true })));
  expect(file.status()).toBe(200);
  expect(file.headers()["content-type"]).toBe(xlsx);
  expect(file.headers()["content-disposition"]).toMatch(/filename="teilnehmer-\d{4}-\d{2}-\d{2}-lauftraining\.xlsx"/);
  await context.close();
});
