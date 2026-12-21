import { expect, test } from "@playwright/test";
import { ADMIN_STATE, DEMO, freshNotificationPermission, personPath } from "./helpers";

// Visuelle Regressionstests: fangen ungewollte Änderungen am Erscheinungsbild ab (z. B. durch Updates).
// Neue Referenzbilder: siehe e2e/README.md (--update-snapshots im Playwright-Container).
// Die Daten kommen aus seed_demo; Specs, die gezeigte Daten ändern, stellen sie wieder her (z. B. meine-daten.spec.ts).
// „handy“ mit Touch-Emulation: Die feste Aktionsleiste unten gilt nur für schmale Touch-Geräte.
const viewports = {
  desktop: { viewport: { width: 1280, height: 900 } },
  handy: { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true },
};

for (const scheme of ["light", "dark"] as const) {
  for (const [device, emulation] of Object.entries(viewports)) {
    const name = `${device}-${scheme === "light" ? "hell" : "dunkel"}`;
    test.describe(name, () => {
      test.use({ colorScheme: scheme, ...emulation });

      test("Anmeldeseite", async ({ page }) => {
        await page.goto("/anmeldung/login/");
        await page.evaluate(() => document.fonts.ready);
        await expect(page).toHaveScreenshot(`anmeldung-${name}.png`, { fullPage: true });
      });

      test("Startseite", async ({ browser }) => {
        const context = await browser.newContext({ storageState: ADMIN_STATE, colorScheme: scheme, ...emulation });
        await freshNotificationPermission(context);
        const page = await context.newPage();
        await page.goto("/");
        // Der Hinweis auf Push-Benachrichtigungen erscheint per JavaScript, sobald der Service Worker bereit ist
        await expect(page.getByRole("heading", { name: "Benachrichtigungen aufs Handy?" })).toBeVisible();
        await page.evaluate(() => document.fonts.ready);
        await expect(page).toHaveScreenshot(`start-${name}.png`, { fullPage: true });
        await context.close();
      });

      test("Personenliste", async ({ browser }) => {
        const context = await browser.newContext({ storageState: ADMIN_STATE, colorScheme: scheme, ...emulation });
        const page = await context.newPage();
        // Nur Turnen: Die Specs davor legen Personen in der Leichtathletik an
        await page.goto("/personen/");
        await page.getByLabel("Abteilung").selectOption({ label: "Turnen" });
        await page.getByRole("button", { name: "Anzeigen" }).click();
        await expect(page.getByRole("link", { name: "Meyer, Mia", exact: true })).toBeVisible();
        await page.evaluate(() => document.fonts.ready);
        await expect(page).toHaveScreenshot(`personen-${name}.png`, { fullPage: true });
        await context.close();
      });

      test("Person", async ({ browser }) => {
        const context = await browser.newContext({ storageState: ADMIN_STATE, colorScheme: scheme, ...emulation });
        const page = await context.newPage();
        await page.goto(await personPath(page, DEMO.child.name));
        await expect(page.getByRole("heading", { level: 1, name: DEMO.child.name })).toBeVisible();
        await page.evaluate(() => document.fonts.ready);
        // Die letzten Änderungen tragen Uhrzeiten des Testlaufs, und ihre Zahl hängt davon ab, welche Specs vorher
        // liefen: Der Abschnitt wird vor dem Referenzbild entfernt (ein Stylesheet ließe die CSP nicht zu).
        const changes = page.getByRole("region", { name: "Letzte Änderungen" });
        await expect(changes).toBeVisible();
        await changes.evaluate((section) => section.remove());
        await expect(page).toHaveScreenshot(`person-${name}.png`, { fullPage: true });
        await context.close();
      });

      test("Verein – Erscheinungsbild", async ({ browser }) => {
        const context = await browser.newContext({ storageState: ADMIN_STATE, colorScheme: scheme, ...emulation });
        const page = await context.newPage();
        await page.goto("/verein/erscheinungsbild/");
        await expect(page.getByRole("heading", { name: "Farben" })).toBeVisible();
        await page.evaluate(() => document.fonts.ready);
        await expect(page).toHaveScreenshot(`verein-erscheinungsbild-${name}.png`, { fullPage: true });
        await context.close();
      });
    });
  }
}
