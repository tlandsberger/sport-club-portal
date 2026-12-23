import { expect, test, type Page } from "@playwright/test";
import { DEMO, departmentId, expectNoA11yViolations, signedIn } from "./helpers";

// Bereiche (Ich mit Familie, Abteilung, Verein). Demo-Daten: Petra hat kein Amt und vertritt Emil (Leichtathletik) und
// Mia (Turnen), Tom leitet Turnen, Vera den Verein. Die Spec ändert nichts.

/** Umschalter: Seitenleiste und Kopfzeile haben je einen, sichtbar ist der zur Breite passende. */
async function openSwitcher(page: Page) {
  await page.locator("details[data-area-switcher] > summary:visible").click();
  return page.locator("details[data-area-switcher][open] .dropdown-content");
}

test("Elternteil ohne Amt: kein Umschalter, Familienleiste und „Zu tun“", async ({ browser }) => {
  const { context, page } = await signedIn(browser, DEMO.parent);
  await page.goto("/");
  await expect(page.locator("details[data-area-switcher]")).toHaveCount(0);
  const todo = page.getByRole("region", { name: "Zu tun" });
  await expect(todo.getByRole("link", { name: "Einwilligung „Fotos und Veröffentlichung“ entscheiden" })).not.toHaveCount(0);

  await page.goto("/termine/");
  await expect(page.locator("details[data-area-switcher]")).toHaveCount(0);
  const persons = page.getByRole("navigation", { name: "Person wählen" });
  // Petra selbst ist weder Mitglied noch Übungsleiterin und fehlt
  await expect(persons.getByRole("link")).toHaveText(["Alle", "Emil", "Mia"]);

  const main = page.getByRole("main");
  // Zeilen je Person: Sterne und Knöpfe nennen die Person
  const rowsOf = (name: string) =>
    main.locator(`[aria-label^="Favorit für ${name} "], [aria-label^="${name} anmelden:"], [aria-label^="${name} abmelden:"]`);
  const event = (name: string) => main.getByRole("link", { name, exact: true });
  await expect(rowsOf("Emil")).not.toHaveCount(0);
  await expect(rowsOf("Mia")).not.toHaveCount(0);

  await persons.getByRole("link", { name: "Mia", exact: true }).click();
  await expect(persons.getByRole("link", { name: "Mia", exact: true })).toHaveAttribute("aria-current", "page");
  await expect(rowsOf("Mia")).not.toHaveCount(0);
  await expect(rowsOf("Emil")).toHaveCount(0);
  await expect(event("Kinderturnen")).not.toHaveCount(0);
  await expect(event("Lauftraining")).toHaveCount(0);

  await persons.getByRole("link", { name: "Emil", exact: true }).click();
  await expect(persons.getByRole("link", { name: "Emil", exact: true })).toHaveAttribute("aria-current", "page");
  await expect(rowsOf("Emil")).not.toHaveCount(0);
  await expect(rowsOf("Mia")).toHaveCount(0);
  await expect(event("Lauftraining")).not.toHaveCount(0);
  await expect(event("Kinderturnen")).toHaveCount(0);
  await context.close();
});

test("Abteilungsleitung wechselt von „Ich“ auf die Übersicht der Abteilung", async ({ browser }) => {
  const { context, page } = await signedIn(browser, DEMO.turnenHead);
  await page.goto("/");
  const list = await openSwitcher(page);
  await expect(list.getByRole("link")).toHaveText(["Ich", "Turnen"]);
  await list.getByRole("link", { name: "Turnen", exact: true }).click();
  await expect(page).toHaveURL(/\/uebersicht\/\d+\/$/);
  await expect(page.getByRole("heading", { level: 1, name: "Turnen · Übersicht" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Zu tun" })).toBeVisible();
  await expectNoA11yViolations(page);
  await context.close();
});

test("Vereinsleitung: Abteilungsadressen ohne Amt führen in den Verein mit Filter", async ({ browser }) => {
  const { context, page } = await signedIn(browser, DEMO.clubHead);
  await page.goto("/");
  const list = await openSwitcher(page);
  await expect(list.getByRole("link")).toHaveText(["Ich", "Verein"]);
  const turnen = await departmentId(page, "Turnen");
  for (const { path, target, heading } of [
    { path: `/uebersicht/${turnen}/`, target: "/uebersicht/verein/", heading: "Verein · Übersicht" },
    { path: `/abrechnungen/${turnen}/`, target: "/abrechnungen/verein/", heading: /Abrechnungen/ },
  ]) {
    await page.goto(path);
    await expect(page).toHaveURL(new RegExp(`${target}\\?abteilung=${turnen}$`));
    await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
    await expect(page.getByLabel("Abteilung", { exact: true })).toHaveValue(turnen);
  }
  await context.close();
});
