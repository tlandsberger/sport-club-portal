import { chromium, type FullConfig } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { ADMIN, ADMIN_STATE, acceptInvitation, invitationLink, loginWithPassword, setPassword } from "./helpers";

/**
 * Vor allen Tests: Demo-Daten anlegen (`manage.py seed_demo --force`), dann nimmt der erste Administrator seine
 * Einladung an (PORTAL_INITIAL_ADMIN_EMAIL) und setzt ein Passwort.
 *
 * Die Demo-Daten legt `docker exec <container> python manage.py seed_demo --force` an (e2e/README.md, CI), weil der
 * Playwright-Container kein Docker hat. Läuft Playwright dort, wo es Docker gibt, erledigt das dieser Schritt selbst,
 * wenn PORTAL_CONTAINER den Namen des Portal-Containers nennt. Ein zweiter Lauf von seed_demo ändert nichts.
 * Ist die Einladung schon angenommen (zweiter Lauf auf demselben Container), meldet sich der Administrator mit
 * seinem Passwort an.
 */
export default async function globalSetup(config: FullConfig) {
  const container = process.env.PORTAL_CONTAINER;
  if (container) {
    execFileSync("docker", ["exec", container, "python", "manage.py", "seed_demo", "--force"], { stdio: "inherit" });
  }
  const baseURL = config.projects[0].use.baseURL;
  const browser = await chromium.launch();
  const page = await browser.newPage({ baseURL, locale: "de-DE", ignoreHTTPSErrors: !!process.env.IGNORE_HTTPS_ERRORS });
  await page.goto("/anmeldung/login/");
  if (!(await page.getByText("TSV Musterstadt").count())) {
    await browser.close();
    throw new Error("Keine Demo-Daten: erst `docker exec <container> python manage.py seed_demo --force` (e2e/README.md).");
  }
  await page.goto(invitationLink(ADMIN.email));
  if (await page.getByRole("button", { name: "Einladung annehmen" }).count()) {
    await acceptInvitation(page, ADMIN.email);
    await setPassword(page, ADMIN.password);
  } else {
    await loginWithPassword(page, ADMIN.email, ADMIN.password);
  }
  await page.context().storageState({ path: ADMIN_STATE });
  await browser.close();
}
