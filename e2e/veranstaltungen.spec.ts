import { expect, test } from "@playwright/test";
import { DEMO, moreAction, signedIn } from "./helpers";

test("Abteilungsleiterin legt eine wiederkehrende Veranstaltung an und sagt einen Termin ab", async ({ browser }) => {
  const { context, page } = await signedIn(browser, DEMO.athleticsHead);
  await page.goto("/veranstaltungen/");
  await page.getByRole("link", { name: "Veranstaltung anlegen" }).click();
  await page.getByLabel("Name", { exact: true }).fill("Zirkeltraining");
  await page.getByRole("radio", { name: "Wiederkehrend" }).check();
  await page.getByRole("checkbox", { name: "Montag" }).check();
  await page.getByLabel("Von", { exact: true }).fill("19:00");
  await page.getByLabel("Bis", { exact: true }).fill("20:00");
  await page.getByRole("button", { name: "Anlegen", exact: true }).click();
  await expect(page.getByText("Veranstaltung „Zirkeltraining“ angelegt.")).toBeVisible();
  await expect(page.getByRole("region", { name: "Zeitpläne" }).getByText("Jede Woche Montag, 19:00–20:00")).toBeVisible();

  const upcoming = page.getByRole("region", { name: "Kommende Termine" });
  await upcoming.getByRole("link", { name: /^Absagen:/ }).first().click();
  await expect(page.getByRole("heading", { level: 1, name: "Termin absagen" })).toBeVisible();
  await page.getByLabel("Grund").fill("Halle belegt");
  await page.getByRole("button", { name: "Absagen", exact: true }).click();
  await expect(page.getByText("Termin abgesagt.", { exact: true })).toBeVisible();
  const cancelled = upcoming.getByRole("listitem").filter({ hasText: "Halle belegt" });
  await expect(cancelled.getByText("abgesagt", { exact: true })).toBeVisible();
  await context.close();
});

test("Abteilungsleiterin legt Ferien an und importiert einen Kalender", async ({ browser }) => {
  const { context, page } = await signedIn(browser, DEMO.athleticsHead);
  await page.goto("/veranstaltungen/");
  await moreAction(page, "link", "Ferien und Feiertage");
  await expect(page.getByRole("heading", { level: 1, name: "Ferien und Feiertage – Leichtathletik" })).toBeVisible();
  await page.getByLabel("Eintrag", { exact: true }).fill("Wintersperre");
  await page.getByLabel("Bezeichnung").fill("Sportplatz gesperrt");
  await page.getByLabel("Von", { exact: true }).fill("2030-01-07");
  await page.getByLabel("Bis", { exact: true }).fill("2030-01-20");
  await page.getByRole("button", { name: "Zeitraum anlegen" }).click();
  await expect(page.getByText("Zeitraum „Sportplatz gesperrt“ angelegt.")).toBeVisible();

  await page.getByRole("link", { name: "Kalender importieren" }).click();
  await page.getByLabel("Kalenderdatei (.ics, höchstens 1 MB)").setInputFiles("e2e/fixtures/ferien.ics");
  await page.getByRole("button", { name: "Hochladen" }).click();
  await expect(page.getByRole("heading", { name: "Neu (2)" })).toBeVisible();
  await page.getByRole("button", { name: "Importieren" }).click();
  await expect(page.getByText("2 Zeiträume übernommen.")).toBeVisible();
  await expect(page.getByRole("heading", { level: 2, name: "Sommerferien", exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { level: 2, name: "Feiertage", exact: true })).toBeVisible();
  await context.close();
});
