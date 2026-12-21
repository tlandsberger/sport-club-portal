import { expect, test } from "@playwright/test";
import { DEMO, signedIn } from "./helpers";

// Die Demo-Daten (seed_demo) bringen „Lauftraining“ (Leichtathletik), „Kinderturnen“ (Turnen) und das „Vereinsfest“
// mit zwei Plätzen: Vera und Tom sind angemeldet, Lena steht auf der Warteliste.

test("Mitglied meldet sich für einen Termin an und wieder ab", async ({ browser }) => {
  const { context, page } = await signedIn(browser, DEMO.athlete);
  await page.goto("/termine/");
  const register = page.getByRole("button", { name: `${DEMO.athlete.name} anmelden: Lauftraining` });
  const unregister = page.getByRole("button", { name: `${DEMO.athlete.name} abmelden: Lauftraining` });
  await register.first().click();
  await expect(page.getByText(`${DEMO.athlete.name} ist angemeldet.`)).toBeVisible();
  await unregister.first().click();
  await expect(page.getByText(`${DEMO.athlete.name} ist abgemeldet.`)).toBeVisible();
  await expect(unregister).toHaveCount(0);
  await context.close();
});

test("Volle Veranstaltung: Warteliste und Nachrücken", async ({ browser }) => {
  const athlete = await signedIn(browser, DEMO.athlete);
  await athlete.page.goto("/termine/");
  await athlete.page.getByRole("link", { name: `${DEMO.athlete.name} anmelden: Vereinsfest` }).click();
  await expect(athlete.page.getByRole("heading", { level: 1, name: "Anmelden" })).toBeVisible();
  await expect(athlete.page.getByText("Alle Plätze sind belegt.")).toBeVisible();
  await athlete.page.getByLabel("Was bringst du mit?").selectOption("Salat");
  await athlete.page.getByRole("button", { name: "Auf die Warteliste" }).click();
  await expect(athlete.page.getByText(`${DEMO.athlete.name} steht auf der Warteliste.`)).toBeVisible();

  // Tom meldet sich ab: Lena wartet am längsten und rückt nach
  const head = await signedIn(browser, DEMO.turnenHead);
  await head.page.goto("/termine/");
  await head.page.getByRole("button", { name: `${DEMO.turnenHead.name} abmelden: Vereinsfest` }).click();
  await expect(head.page.getByText(`${DEMO.turnenHead.name} ist abgemeldet.`)).toBeVisible();
  await head.context.close();

  const waiting = await signedIn(browser, DEMO.athleticsHead);
  await waiting.page.goto("/termine/");
  const entry = waiting.page
    .getByRole("listitem")
    .filter({ has: waiting.page.getByRole("link", { name: "Vereinsfest", exact: true }) });
  await expect(entry.getByText("angemeldet", { exact: true })).toBeVisible();
  await expect(entry.getByText("Warteliste", { exact: true })).toHaveCount(0);
  await waiting.context.close();

  await athlete.page.goto("/termine/");
  const stillWaiting = athlete.page
    .getByRole("listitem")
    .filter({ has: athlete.page.getByRole("link", { name: "Vereinsfest", exact: true }) });
  await expect(stillWaiting.getByText("Warteliste", { exact: true })).toBeVisible();
  await athlete.context.close();
});

test("Vertreterin meldet ein Kind an", async ({ browser }) => {
  const { context, page } = await signedIn(browser, DEMO.parent);
  await page.goto("/termine/");
  await page.getByRole("button", { name: `${DEMO.child.name} anmelden: Kinderturnen` }).first().click();
  await expect(page.getByText(`${DEMO.child.name} ist angemeldet.`)).toBeVisible();
  await expect(page.getByRole("button", { name: `${DEMO.child.name} abmelden: Kinderturnen` }).first()).toBeVisible();
  await context.close();
});

test("Favorit setzen", async ({ browser }) => {
  const { context, page } = await signedIn(browser, DEMO.athlete);
  await page.goto("/termine/?ansicht=favoriten");
  await expect(page.getByText("Keine kommenden Termine mit Favorit.")).toBeVisible();
  await page.goto("/termine/");
  const star = page.getByRole("button", { name: `Favorit für ${DEMO.athlete.name}: Lauftraining` }).first();
  await expect(star).toHaveAttribute("aria-pressed", "false");
  await star.click();
  await expect(star).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("link", { name: "Favoriten", exact: true }).click();
  await expect(page.getByRole("heading", { level: 2, name: "Favoriten" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Lauftraining", exact: true }).first()).toBeVisible();
  await expect(page.getByRole("link", { name: "Vereinsfest", exact: true })).toHaveCount(0);
  await context.close();
});
