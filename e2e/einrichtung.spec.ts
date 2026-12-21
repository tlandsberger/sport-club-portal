import { expect, test } from "@playwright/test";
import { ADMIN, expectNoA11yViolations, setPassword } from "./helpers";

/**
 * Erster Start: leeres Portal, Einrichtung mit dem Code aus dem Log (`manage.py setup_code`).
 * Läuft getrennt als Projekt `einrichtung` (e2e/README.md) und braucht PORTAL_SETUP_CODE.
 */
test.skip(!process.env.PORTAL_SETUP_CODE, "PORTAL_SETUP_CODE fehlt (Code aus `manage.py setup_code` eines leeren Portals)");

test("Portal beim ersten Start einrichten", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveURL(/\/einrichtung\/$/);
  await expect(page.getByRole("heading", { name: "Portal einrichten" })).toBeVisible();
  await expectNoA11yViolations(page);

  await page.getByLabel("Einrichtungscode").fill("AAAA-AAAA-AAAA");
  await page.getByRole("button", { name: "Weiter" }).click();
  await expect(page.getByText("Der Code stimmt nicht.")).toBeVisible();
  await expect(page.getByLabel("Name des Vereins")).toHaveCount(0);

  await page.getByLabel("Einrichtungscode").fill(process.env.PORTAL_SETUP_CODE!);
  await page.getByRole("button", { name: "Weiter" }).click();
  await expect(page.getByLabel("Name des Vereins")).toBeVisible();
  await page.getByLabel("Name des Vereins").fill("TSV Musterstadt");
  await page.getByLabel("Kurzname").fill("TSV");
  await page.getByLabel("Vorname").fill("Ada");
  await page.getByLabel("Nachname").fill("Admin");
  await page.getByLabel("E-Mail", { exact: true }).fill(ADMIN.email);
  await page.getByRole("button", { name: "Portal einrichten" }).click();

  await expect(page.getByRole("heading", { name: "Wie möchtest du dich anmelden?" })).toBeVisible();
  await setPassword(page, ADMIN.password);
  await page.getByRole("link", { name: "Weiter", exact: true }).click();
  await expect(page).toHaveURL(/\/verein\/e-mail\/$/);
  await expect(page.getByRole("heading", { name: "Verein" })).toBeVisible();
  await expectNoA11yViolations(page);

  // Die Einrichtung ist abgeschlossen: die Seite gibt es nicht mehr
  const response = await page.goto("/einrichtung/");
  expect(response?.status()).toBe(404);
});
