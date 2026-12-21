import { expect, test } from "@playwright/test";
import {
  ADMIN_STATE,
  DEMO,
  DEMO_PASSWORD,
  expectNoA11yViolationsInBothSchemes,
  lastMailTo,
  loginWithPassword,
  moreAction,
  personPath,
  uploadPersonsCsv,
} from "./helpers";

test.describe("Personen", () => {
  test.use({ storageState: ADMIN_STATE });

  test("Vereinsadministrator legt eine Person an, trägt Mitgliedschaften und Rolle ein und lädt sie ein", async ({ page }) => {
    // Gleicher Name und gleiches Geburtsdatum: Hinweis auf die vorhandene Person statt einer Dublette
    await page.goto("/personen/neu/");
    await page.getByLabel("Vorname").fill("Ben");
    await page.getByLabel("Nachname").fill("Becker");
    await page.getByLabel("Geburtsdatum").fill("2001-04-17");
    await page.getByRole("button", { name: "Anlegen" }).click();
    await expect(page.getByText("Diese Person gibt es schon (gleicher Name und gleiches Geburtsdatum).")).toBeVisible();
    await expect(page.getByRole("link", { name: /Diese Person öffnen: Ben Becker/ })).toBeVisible();

    await page.goto("/personen/neu/");
    await page.getByLabel("Vorname").fill("Nils");
    await page.getByLabel("Nachname").fill("Neumann");
    await page.getByLabel("Geburtsdatum").fill("2005-06-01");
    await page.getByRole("button", { name: "Anlegen" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Nils Neumann" })).toBeVisible();

    await moreAction(page, "link", "Vereinsmitgliedschaft");
    await page.getByRole("textbox", { name: "Eintritt" }).fill("2024-01-01");
    await page.getByRole("button", { name: "Eintritt eintragen" }).click();
    await expect(page.getByText("Vereinsmitglied seit 01.01.2024")).toBeVisible();

    await moreAction(page, "link", "Abteilungseintritt");
    await page.getByLabel("Abteilung").selectOption({ label: "Leichtathletik" });
    await page.getByRole("textbox", { name: "Eintritt" }).fill("2024-02-01");
    await page.getByRole("button", { name: "Eintritt eintragen" }).click();
    await expect(page.getByText("Nils Neumann ist jetzt Mitglied in Leichtathletik.")).toBeVisible();

    await moreAction(page, "link", "Rolle vergeben");
    await page.getByLabel("Übungsleiter (Leichtathletik)").check();
    await page.getByRole("button", { name: "Rolle vergeben" }).click();
    await expect(page.getByText("Rolle Übungsleiter vergeben.")).toBeVisible();
    await expect(page.getByRole("region", { name: "Rollen" }).getByText("Übungsleiter (Leichtathletik)")).toBeVisible();

    const email = "nils.neumann@musterstadt.example";
    await moreAction(page, "link", "Einladen");
    await page.getByLabel("E-Mail-Adresse").fill(email);
    await page.getByRole("button", { name: "Einladung schicken" }).click();
    await expect(page.getByText(`Einladung an ${email} verschickt.`)).toBeVisible();
    await expect(page.getByRole("region", { name: "Zugang" }).getByText(`Einladung an ${email} offen`)).toBeVisible();
    expect(lastMailTo(email)).toMatch(/\/einladung\/[\w-]+\//);

    // Neuer Link ohne Mail: Seite mit dem Link, beide Designs
    await page.getByRole("button", { name: "Neuer Einladungslink" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Einladungslink" })).toBeVisible();
    await expect(page.getByLabel("Link", { exact: true })).toHaveValue(/\/einladung\/[\w-]+\/$/);
    await expectNoA11yViolationsInBothSchemes(page);
  });

  test("CSV-Import mit Zuordnung, Vorschau und zusammengeführter Dublette", async ({ page }) => {
    await uploadPersonsCsv(page);
    // Überschriften werden erkannt, auch das eigene Feld der Leichtathletik
    await expect(page.getByLabel("Zuordnung für Spalte Vorname")).toHaveValue("first_name");
    await expect(page.getByLabel("Zuordnung für Spalte Disziplin")).toHaveValue(/^field:\d+:disziplin$/);
    await page.getByRole("button", { name: "Weiter zur Vorschau" }).click();
    await expect(page.getByRole("heading", { name: "3 neue Personen" })).toBeVisible();
    await page.getByRole("button", { name: "Importieren" }).click();
    await expect(page.getByRole("heading", { name: "Import abgeschlossen" })).toBeVisible();
    await expect(page.getByText("3 Personen angelegt, 0 aktualisiert")).toBeVisible();
    await expectNoA11yViolationsInBothSchemes(page);

    await page.goto(await personPath(page, "Emma Engel"));
    await expect(page.getByText("Mitgliedsnummer LA-102")).toBeVisible();
    await expect(page.getByRole("region", { name: /Eigene Felder/ }).getByText("Wurf")).toBeVisible();
  });
});

test("Abteilungsleiter Turnen sieht Personen der Leichtathletik nicht", async ({ browser }) => {
  const admin = await browser.newContext({ storageState: ADMIN_STATE });
  const athletePath = await personPath(await admin.newPage(), DEMO.athlete.name);
  await admin.close();

  const context = await browser.newContext();
  const page = await context.newPage();
  await loginWithPassword(page, DEMO.turnenHead.email, DEMO_PASSWORD);
  await page.goto("/personen/");
  await expect(page.getByRole("heading", { level: 1, name: "Personen" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Meyer, Mia", exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "Becker, Ben", exact: true })).toHaveCount(0);
  const response = await page.goto(athletePath);
  expect(response?.status()).toBe(404);
  await context.close();
});
