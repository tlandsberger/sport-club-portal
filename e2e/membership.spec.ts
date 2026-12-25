import { expect, test } from "@playwright/test";
import {
  applyUntilMandate,
  DEMO,
  DEMO_PASSWORD,
  expectNoA11yViolationsInBothSchemes,
  fillApplicant,
  fillMandate,
  invitationLink,
  lastMailTo,
  loginWithPassword,
  setPassword,
  submitApplication,
} from "./helpers";

// Mitgliedschaft. Die Demo-Daten bringen Tarife, Kündigungsregeln (Verein: 3 Monate zum Jahresende) und zwei offene
// Mitgliedsanträge mit; diese Spec stellt einen eigenen Antrag und lässt die Demo-Daten unberührt.

/** Austrittsdatum, wenn heute erklärt wird: Jahresende des Jahres, in dem die Frist von drei Monaten abläuft. */
function leaveDate(): string {
  const today = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Berlin" }).format(new Date());
  const [year, month] = today.split("-").map(Number);
  return `31.12.${month + 3 > 12 ? year + 1 : year}`;
}

test("Mitglied werden, Antrag annehmen, Zugang einrichten und austreten", async ({ browser }) => {
  test.setTimeout(120_000);
  // Je Lauf eine neue Person: So lässt sich die Spec auf demselben Container wiederholen
  const stamp = Date.now().toString(36);
  const person = { firstName: "Maja", lastName: `Antrag ${stamp}`, email: `maja.${stamp}@musterstadt.example` };
  const name = `${person.firstName} ${person.lastName}`;

  const applicant = await browser.newContext();
  const form = await applicant.newPage();
  await form.goto("/mitglied-werden/");
  await expect(form.getByRole("heading", { level: 1, name: "Mitglied werden" })).toBeVisible();
  await fillApplicant(form, person);
  await applyUntilMandate(form);
  await fillMandate(form, name);
  const confirm = await submitApplication(form, person.email);
  await form.goto(confirm);
  await form.getByRole("button", { name: "Antrag bestätigen" }).click();
  await expect(form.getByRole("heading", { level: 1, name: "Dein Mitgliedsantrag ist eingegangen" })).toBeVisible();
  await expectNoA11yViolationsInBothSchemes(form);
  await applicant.close();

  const head = await browser.newContext();
  const review = await head.newPage();
  await loginWithPassword(review, DEMO.clubHead.email, DEMO_PASSWORD);
  await review.goto("/verein/mitgliedschaft/");
  await review.getByRole("link", { name, exact: true }).click();
  await expect(review.getByRole("heading", { level: 1, name: `Mitgliedsantrag ${name}` })).toBeVisible();
  await review.getByRole("button", { name: "Entscheidung speichern" }).click();
  await expect(review.getByText(`Mitgliedsantrag für ${name} entschieden: angenommen.`)).toBeVisible();
  // Seite des entschiedenen Antrags
  await review.goto("/verein/mitgliedschaft/?stand=entschieden");
  await review.getByRole("link", { name, exact: true }).click();
  await expect(review.getByRole("heading", { level: 1, name: `Mitgliedsantrag ${name}` })).toBeVisible();
  await expectNoA11yViolationsInBothSchemes(review);
  await head.close();

  const member = await browser.newContext();
  const page = await member.newPage();
  await page.goto(invitationLink(person.email));
  await expect(page.getByRole("heading", { level: 1, name: `Willkommen, ${person.firstName}!` })).toBeVisible();
  await page.getByRole("button", { name: "Einladung annehmen" }).click();
  await expect(page.getByRole("heading", { name: "Wie möchtest du dich anmelden?" })).toBeVisible();
  await setPassword(page, "Sicher-Maja-2468");

  await page.goto("/mitgliedschaft/");
  await page.getByRole("link", { name: /^Austritt erklären/ }).click();
  const leave = page.getByRole("region", { name: "Austritt aus dem Verein" });
  await expect(leave).toContainText(`endet die Mitgliedschaft nach den Kündigungsregeln am ${leaveDate()}`);
  await leave.getByRole("button", { name: "Austritt erklären" }).click();
  await expect(page.getByText(`${name} tritt zum ${leaveDate()} aus dem Verein aus.`)).toBeVisible();
  await expect(page.getByText(`Austritt zum ${leaveDate()}`)).toBeVisible();
  expect(lastMailTo(person.email)).toContain(leaveDate());
  await member.close();
});
