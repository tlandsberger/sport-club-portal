import { expect, test } from "@playwright/test";
import {
  ADMIN,
  ADMIN_STATE,
  DEMO,
  DEMO_PASSWORD,
  expectNoA11yViolationsInBothSchemes,
  invitationLink,
  lastMailTo,
  loginCode,
  loginWithPassword,
  logout,
  moreAction,
  setPassword,
} from "./helpers";

test("Einladung annehmen, Passwort setzen, abmelden und mit Code aus der Mail anmelden", async ({ browser }) => {
  // Je Lauf eine neue Person: So lässt sich die Spec auf demselben Container wiederholen
  const stamp = Date.now().toString(36);
  const email = `kai.${stamp}@musterstadt.example`;
  const admin = await browser.newContext({ storageState: ADMIN_STATE });
  const adminPage = await admin.newPage();
  await adminPage.goto("/personen/neu/");
  await adminPage.getByLabel("Vorname").fill("Kai");
  await adminPage.getByLabel("Nachname").fill(`Einladung ${stamp}`);
  await adminPage.getByLabel("E-Mail", { exact: true }).fill(email);
  await adminPage.getByRole("button", { name: "Anlegen" }).click();
  await expect(adminPage.getByRole("heading", { level: 1, name: `Kai Einladung ${stamp}` })).toBeVisible();
  await moreAction(adminPage, "link", "Einladen");
  await expect(adminPage.getByLabel("E-Mail-Adresse")).toHaveValue(email);
  await adminPage.getByRole("button", { name: "Einladung schicken" }).click();
  await expect(adminPage.getByText(`Einladung an ${email} verschickt.`)).toBeVisible();
  await admin.close();

  const context = await browser.newContext();
  const page = await context.newPage();
  // Annahmeseite und Einrichtung der Anmeldung, beide Designs
  await page.goto(invitationLink(email));
  await expect(page.getByRole("heading", { level: 1, name: "Willkommen, Kai!" })).toBeVisible();
  await expectNoA11yViolationsInBothSchemes(page);
  await page.getByRole("button", { name: "Einladung annehmen" }).click();
  await expect(page.getByRole("heading", { name: "Wie möchtest du dich anmelden?" })).toBeVisible();
  await expectNoA11yViolationsInBothSchemes(page);
  await setPassword(page, "Sicher-Kai-2468");
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1, name: "Hallo Kai" })).toBeVisible();
  await logout(page);

  await page.getByRole("link", { name: "Anmeldecode per E-Mail" }).click();
  await page.getByLabel("E-Mail-Adresse").fill(email);
  await page.getByRole("button", { name: "Code anfordern" }).click();
  await page.getByLabel("Code").fill(loginCode(email));
  await page.getByRole("button", { name: "Bestätigen" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Hallo Kai" })).toBeVisible();
  await context.close();
});

test("Anmelden mit Passwort aus den Demo-Daten; falsches Passwort wird abgelehnt", async ({ page }) => {
  await loginWithPassword(page, DEMO.clubHead.email, DEMO_PASSWORD);
  await expect(page.getByRole("heading", { level: 1, name: "Hallo Vera" })).toBeVisible();
  await logout(page);

  await page.getByLabel("E-Mail-Adresse").fill(ADMIN.email);
  await page.getByLabel("Passwort", { exact: true }).fill("falsch-falsch");
  await page.getByRole("button", { name: "Mit Passwort anmelden" }).click();
  await expect(page.getByText(/nicht korrekt|falsch/i)).toBeVisible();
});

test("Neue E-Mail-Adresse: Bestätigungsseite ist barrierefrei, die Änderung lässt sich verwerfen", async ({ page }) => {
  const newEmail = "ulf.neu@musterstadt.example";
  await loginWithPassword(page, DEMO.athleticsTrainer.email, DEMO_PASSWORD);
  await page.goto("/zugang/anmeldung/");
  await page.getByLabel("Neue E-Mail-Adresse").fill(newEmail);
  await page.getByRole("button", { name: "E-Mail-Adresse ändern" }).click();
  await expect(page.getByText(newEmail, { exact: true })).toBeVisible();
  const match = lastMailTo(newEmail).match(/https?:\/\/\S+\/zugang\/e-mail\/[\w-]+\//);
  expect(match).toBeTruthy();
  await page.goto(new URL(match![0]).pathname);
  await expect(page.getByRole("heading", { level: 1, name: "Neue E-Mail-Adresse bestätigen" })).toBeVisible();
  await expectNoA11yViolationsInBothSchemes(page);
  // Nicht bestätigen: Die Demo-Daten bleiben, wie sie sind
  await page.goto("/zugang/anmeldung/");
  await page.getByRole("button", { name: "Änderung verwerfen" }).click();
  await expect(page.getByRole("button", { name: "Änderung verwerfen" })).toHaveCount(0);
});
