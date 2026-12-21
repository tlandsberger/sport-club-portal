import { execFileSync } from "node:child_process";
import { expect, test as setup } from "@playwright/test";
import { ADMIN, ADMIN_STATE, loginWithPassword } from "./helpers";

/**
 * Vor allen Tests: Demo-Daten müssen da sein (`manage.py seed_demo --force`, nachdem das Projekt `einrichtung` den
 * Vereinsadministrator angelegt hat), dann meldet sich dieser mit seinem Passwort an und der Zustand wird gespeichert.
 *
 * Die Demo-Daten legt `docker exec <container> python manage.py seed_demo --force` an (e2e/README.md, CI), weil der
 * Playwright-Container kein Docker hat. Läuft Playwright dort, wo es Docker gibt, erledigt das dieser Schritt selbst,
 * wenn PORTAL_CONTAINER den Namen des Portal-Containers nennt. Ein zweiter Lauf von seed_demo ändert nichts.
 */
setup("Vereinsadministrator anmelden", async ({ page }) => {
  const container = process.env.PORTAL_CONTAINER;
  if (container) {
    execFileSync("docker", ["exec", container, "python", "manage.py", "seed_demo", "--force"], { stdio: "inherit" });
  }
  await page.goto("/anmeldung/login/");
  if (!(await page.getByText("TSV Musterstadt").count())) {
    throw new Error(
      "Keine Demo-Daten: erst `npx playwright test --project=einrichtung`, dann " +
        "`docker exec <container> python manage.py seed_demo --force` (e2e/README.md).",
    );
  }
  await loginWithPassword(page, ADMIN.email, ADMIN.password);
  await expect(page).toHaveURL(/\/$/);
  await page.context().storageState({ path: ADMIN_STATE });
});
