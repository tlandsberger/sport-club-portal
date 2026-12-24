import { expect, test } from "@playwright/test";
import { ADMIN_STATE, DEMO, DEMO_PASSWORD, expectNoA11yViolations, loginWithPassword, personPath } from "./helpers";

// Mia hat in den Demo-Daten die Nummer SEEDED; die Spec ändert sie und stellt sie am Ende wieder her, damit die
// Referenzbilder (visual.spec.ts) nicht von der Reihenfolge der Specs abhängen.
const SEEDED = "0170 1234567";

test("Elternteil ändert die Telefonnummer des Kindes", async ({ browser }) => {
  const phone = "0170 7654321";
  const context = await browser.newContext();
  const page = await context.newPage();
  await loginWithPassword(page, DEMO.parent.email, DEMO_PASSWORD);
  await page.goto("/meine-daten/");
  const persons = page.getByRole("navigation", { name: "Person wählen" });
  await persons.getByRole("link", { name: "Mia", exact: true }).click();
  await expect(persons.getByRole("link", { name: "Mia", exact: true })).toHaveAttribute("aria-current", "page");
  await expect(page.getByRole("heading", { level: 2, name: DEMO.child.name })).toBeVisible();
  await expectNoA11yViolations(page);
  await expect(page.getByLabel("Telefon")).toHaveValue(SEEDED);
  await page.getByLabel("Telefon").fill(phone);
  await page.getByRole("button", { name: "Kontaktdaten speichern" }).click();
  await expect(page.getByText("Kontaktdaten gespeichert.")).toBeVisible();
  await expect(page.getByLabel("Telefon")).toHaveValue(phone);
  // Die eigenen Kontaktdaten bleiben unverändert
  await persons.getByRole("link", { name: "Petra", exact: true }).click();
  await expect(page.getByLabel("Telefon")).toHaveValue("");
  await context.close();

  // Der Verein sieht die neue Nummer an der Person
  const admin = await browser.newContext({ storageState: ADMIN_STATE });
  const adminPage = await admin.newPage();
  await adminPage.goto(await personPath(adminPage, DEMO.child.name));
  await expect(adminPage.getByRole("region", { name: "Daten" }).getByText(phone)).toBeVisible();
  await admin.close();

  // Zurück auf die Nummer aus den Demo-Daten
  const restore = await browser.newContext();
  const restorePage = await restore.newPage();
  await loginWithPassword(restorePage, DEMO.parent.email, DEMO_PASSWORD);
  await restorePage.goto("/meine-daten/");
  await restorePage.getByRole("navigation", { name: "Person wählen" }).getByRole("link", { name: "Mia", exact: true }).click();
  await restorePage.getByLabel("Telefon").fill(SEEDED);
  await restorePage.getByRole("button", { name: "Kontaktdaten speichern" }).click();
  await expect(restorePage.getByText("Kontaktdaten gespeichert.")).toBeVisible();
  await restore.close();
});
