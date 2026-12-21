import { expect, test, type Page } from "@playwright/test";
import {
  ADMIN_STATE,
  DEMO,
  DEMO_PASSWORD,
  departmentId,
  expectNoA11yViolations,
  freshNotificationPermission,
  loginWithPassword,
  openMoreActions,
  personPath,
  uploadPersonsCsv,
} from "./helpers";

type Entry = { path: string; heading: string | RegExp };

/** Seiten mit Primärschlüsseln aus den Demo-Daten (Mia Meyer, Abteilung Turnen und ihr Feld „Riege“). */
async function adminPages(page: Page): Promise<Entry[]> {
  const person = await personPath(page, DEMO.child.name);
  await page.goto(person);
  const leave = await page.getByRole("link", { name: "Austritt", exact: true }).getAttribute("href");
  const turnen = await departmentId(page, "Turnen");
  await page.goto(`/abteilungen/${turnen}/felder/`);
  const field = await page.getByRole("link", { name: "Riege", exact: true }).getAttribute("href");
  return [
    { path: "/", heading: /^Hallo/ },
    { path: "/bausteine/", heading: "Bausteine" },
    { path: "/zugang/anmeldung/", heading: "Meine Anmeldung" },
    { path: "/meine-daten/", heading: "Meine Daten" },
    { path: "/personen/", heading: "Personen" },
    { path: "/personen/neu/", heading: "Person anlegen" },
    { path: "/personen/import/", heading: "Personen importieren" },
    { path: person, heading: DEMO.child.name },
    { path: `${person}bearbeiten/`, heading: `${DEMO.child.name} bearbeiten` },
    { path: `${person}verein/`, heading: "Vereinsmitgliedschaft" },
    { path: `${person}abteilungen/neu/`, heading: "Abteilungseintritt" },
    { path: leave!, heading: "Austritt aus Turnen" },
    { path: `${person}rollen/neu/`, heading: "Rolle vergeben" },
    { path: `${person}vertreter/neu/`, heading: "Vertreter zuordnen" },
    { path: `${person}einladen/`, heading: `${DEMO.child.name} einladen` },
    { path: `${person}felder/${turnen}/`, heading: "Eigene Felder – Turnen" },
    { path: `/abteilungen/${turnen}/felder/`, heading: "Eigene Felder – Turnen" },
    { path: `/abteilungen/${turnen}/felder/neu/`, heading: "Feld anlegen" },
    { path: field!, heading: "Feld „Riege“" },
    { path: `${field!.replace(/bearbeiten\/$/, "")}auswahlwerte/`, heading: "Auswahlwerte für „Riege“" },
    { path: "/verein/", heading: "Verein" },
    { path: "/verein/erscheinungsbild/", heading: "Verein" },
    { path: "/verein/e-mail/", heading: "Verein" },
    { path: "/verein/abteilungen/", heading: "Verein" },
    { path: "/verein/abteilungen/neu/", heading: "Abteilung anlegen" },
    { path: `/verein/abteilungen/${turnen}/bearbeiten/`, heading: "Abteilung „Turnen“" },
    { path: `/verein/abteilungen/${turnen}/erscheinungsbild/`, heading: "Erscheinungsbild – Turnen" },
    { path: "/verein/piktogramme/", heading: "Verein" },
    { path: "/hilfe/", heading: "Hilfe" },
    { path: "/hilfe/erste-schritte/", heading: "Erste Schritte" },
    { path: "/hilfe/personen/", heading: "Personen verwalten" },
    { path: "/hilfe/verein/", heading: "Verein einrichten" },
  ];
}

for (const scheme of ["light", "dark"] as const) {
  test.describe(`Barrierefreiheit (${scheme === "light" ? "hell" : "dunkel"})`, () => {
    test.use({ colorScheme: scheme });

    test("Anmeldeseite und öffentliche Hilfe", async ({ page }) => {
      await page.goto("/anmeldung/login/");
      await expectNoA11yViolations(page);
      await page.getByRole("link", { name: "Hilfe zur Anmeldung" }).click();
      await expect(page.getByRole("heading", { level: 1, name: "Erste Schritte" })).toBeVisible();
      await expectNoA11yViolations(page);
    });

    test("Seiten der Verwaltung (Vereinsadministrator)", async ({ browser }) => {
      const context = await browser.newContext({ storageState: ADMIN_STATE, colorScheme: scheme });
      await freshNotificationPermission(context);
      const page = await context.newPage();
      for (const { path, heading } of await adminPages(page)) {
        await test.step(path, async () => {
          await page.goto(path);
          await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
          await expectNoA11yViolations(page);
        });
      }
      await context.close();
    });

    test("Menü „Weitere Aktionen“ auf der Seite einer Person", async ({ browser }) => {
      const context = await browser.newContext({ storageState: ADMIN_STATE, colorScheme: scheme });
      const page = await context.newPage();
      await page.goto(await personPath(page, DEMO.child.name));
      await openMoreActions(page);
      await expectNoA11yViolations(page);
      await context.close();
    });

    test("Import: Zuordnung und Vorschau", async ({ browser }) => {
      const context = await browser.newContext({ storageState: ADMIN_STATE, colorScheme: scheme });
      const page = await context.newPage();
      await uploadPersonsCsv(page);
      await expectNoA11yViolations(page);
      await page.getByRole("button", { name: "Weiter zur Vorschau" }).click();
      await expect(page.getByText("Schritt 3 von 3")).toBeVisible();
      await expectNoA11yViolations(page);
      // Nichts übernehmen: die Personen legt erst personen.spec.ts an
      await page.getByRole("button", { name: "Abbrechen" }).click();
      await expect(page.getByText("Schritt 1 von 3")).toBeVisible();
      await context.close();
    });

    test("Seiten aus Sicht von Abteilungsadministratorin, Abteilungsleiter und Elternteil", async ({ browser }) => {
      const cases = [
        { user: DEMO.turnenAdmin, pages: [{ path: "/verein/abteilungen/", heading: "Abteilungen" }, { path: "/personen/", heading: "Personen" }] },
        { user: DEMO.turnenHead, pages: [{ path: "/personen/", heading: "Personen" }, { path: "/hilfe/", heading: "Hilfe" }] },
        { user: DEMO.parent, pages: [{ path: "/", heading: "Hallo Petra" }, { path: "/meine-daten/", heading: "Meine Daten" }] },
      ];
      for (const { user, pages } of cases) {
        const context = await browser.newContext({ colorScheme: scheme });
        const page = await context.newPage();
        await loginWithPassword(page, user.email, DEMO_PASSWORD);
        for (const { path, heading } of pages) {
          await test.step(`${user.name}: ${path}`, async () => {
            await page.goto(path);
            await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
            await expectNoA11yViolations(page);
          });
        }
        await context.close();
      }
    });
  });
}

test("Klick auf den eigenen Benutzer in der Seitenleiste öffnet „Meine Anmeldung“", async ({ browser }) => {
  const context = await browser.newContext({ storageState: ADMIN_STATE });
  const page = await context.newPage();
  await page.goto("/");
  await page.getByRole("link", { name: /^Meine Anmeldung: .*admin@test\.local/ }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Meine Anmeldung" })).toBeVisible();
  await expect(page.getByRole("link", { name: /Meine Anmeldung:/ })).toHaveAttribute("aria-current", "page");
  // Kontext-Hilfe neben der Überschrift
  await page.getByRole("link", { name: "Hilfe: Mein Zugang" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Mein Zugang" })).toBeVisible();
  await expect(page.getByRole("complementary").getByRole("link", { name: "Hilfe", exact: true })).toHaveAttribute(
    "aria-current",
    "page",
  );
  await context.close();
});

test("Umschalter zwischen hellem und dunklem Design merkt sich die Wahl", async ({ page }) => {
  await page.goto("/anmeldung/login/");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "portal-light");
  const toggle = page.getByRole("checkbox", { name: "Dunkles Design" });
  await page.locator("label:has(input.theme-controller)").click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "portal-dark");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "portal-dark");
  await expect(toggle).toBeChecked();
});

test("Seitenleiste am Handy: öffnet über das Menü und schließt mit Escape", async ({ browser }) => {
  const context = await browser.newContext({ storageState: ADMIN_STATE, viewport: { width: 390, height: 844 } });
  const page = await context.newPage();
  await page.goto("/");
  const navigation = page.getByRole("navigation", { name: "Hauptnavigation" });
  await expect(navigation).toBeHidden();
  await page.getByRole("button", { name: "Navigation öffnen" }).click();
  await expect(navigation.getByRole("link", { name: "Personen" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(navigation).toBeHidden();
  await context.close();
});

test("Hauptaktion am Handy verdeckt den Footer nicht", async ({ browser }) => {
  const context = await browser.newContext({ storageState: ADMIN_STATE, viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  const page = await context.newPage();
  await page.goto("/personen/");
  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
  const footerBox = await page.locator("footer").boundingBox();
  const barBox = await page.locator(".action-bar").boundingBox();
  expect(footerBox && barBox).toBeTruthy();
  expect(footerBox!.y + footerBox!.height).toBeLessThanOrEqual(barBox!.y + 1);
  await context.close();
});

test("Portal ist als App installierbar (Manifest und Service Worker)", async ({ page, request }) => {
  const manifest = await (await request.get("/manifest.webmanifest")).json();
  expect(manifest.name).toBe("TSV Musterstadt");
  expect(manifest.display).toBe("standalone");
  await page.goto("/anmeldung/login/");
  const registered = await page.evaluate(async () => {
    await navigator.serviceWorker.ready;
    return (await navigator.serviceWorker.getRegistrations()).length;
  });
  expect(registered).toBe(1);
});
