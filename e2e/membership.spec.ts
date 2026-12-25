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
  moreAction,
  personPath,
  setPassword,
  signedIn,
  submitApplication,
  TEST_IBAN,
} from "./helpers";

// Mitgliedschaft. Die Demo-Daten bringen Tarife, Kündigungsregeln (Verein: 3 Monate zum Jahresende) und zwei offene
// Mitgliedsanträge mit; diese Spec stellt eigene Anträge und lässt die Demo-Daten unberührt. Über das öffentliche
// Formular gehen höchstens 5 Anträge je Stunde von einem Anschluss, hier zwei je Lauf.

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

test("Eigener Antrag der einzigen Vereinsleiterin bleibt liegen", async ({ browser }) => {
  test.setTimeout(120_000); // drei Anmeldungen und das Antragsformular
  // Antrag über das Formular mit ihrer E-Mail-Adresse: eine eigene Sache. Damit er nicht offen liegen bleibt, macht
  // der Vereinsadministrator am Ende kurz eine zweite Vereinsleiterin, die ihn ablehnt.
  const person = { firstName: "Nele", lastName: `Eigen ${Date.now().toString(36)}`, email: DEMO.clubHead.email };
  const name = `${person.firstName} ${person.lastName}`;
  const applicant = await browser.newContext();
  const form = await applicant.newPage();
  await form.goto("/mitglied-werden/");
  await fillApplicant(form, person);
  await applyUntilMandate(form);
  await fillMandate(form, name);
  await form.goto(await submitApplication(form, person.email));
  await form.getByRole("button", { name: "Antrag bestätigen" }).click();
  await expect(form.getByRole("heading", { level: 1, name: "Dein Mitgliedsantrag ist eingegangen" })).toBeVisible();
  await applicant.close();

  const head = await signedIn(browser, DEMO.clubHead);
  await head.page.goto("/verein/mitgliedschaft/");
  await head.page.getByRole("link", { name, exact: true }).click();
  const hint = head.page.getByRole("alert").filter({ hasText: "Das ist eine eigene Sache" });
  await expect(hint).toContainText("Zurzeit gibt es keinen anderen Vereinsleiter.");
  await expect(head.page.getByRole("button", { name: "Entscheidung speichern" })).toHaveCount(0);
  await expectNoA11yViolationsInBothSchemes(head.page);

  const admin = await signedIn(browser, DEMO.clubAdmin);
  const second = await personPath(admin.page, DEMO.athleticsHead.name);
  await admin.page.goto(second);
  await moreAction(admin.page, "link", "Rolle vergeben");
  await admin.page.getByRole("radio", { name: "Vereinsleiter", exact: true }).check();
  await admin.page.getByRole("button", { name: "Rolle vergeben" }).click();
  await expect(admin.page.getByText("Rolle Vereinsleiter vergeben.")).toBeVisible();

  // Mit einer zweiten Vereinsleiterin entfällt der Zusatz
  await head.page.reload();
  await expect(hint).not.toContainText("Zurzeit gibt es keinen anderen Vereinsleiter.");
  await head.context.close();

  const other = await signedIn(browser, DEMO.athleticsHead);
  await other.page.goto("/verein/mitgliedschaft/");
  await other.page.getByRole("link", { name, exact: true }).click();
  await other.page.getByRole("radio", { name: "Ablehnen" }).check();
  await other.page.getByLabel("Begründung", { exact: true }).fill("Die Adresse gehört der Vereinsleitung.");
  await other.page.getByRole("button", { name: "Entscheidung speichern" }).click();
  await expect(other.page.getByText(`Mitgliedsantrag für ${name} entschieden: abgelehnt.`)).toBeVisible();
  await other.context.close();

  await admin.page.goto(second);
  await admin.page.getByRole("button", { name: "Rolle Vereinsleiter entziehen" }).click();
  await expect(admin.page.getByText("Rolle Vereinsleiter entzogen.")).toBeVisible();
  await admin.context.close();
});

test("Hinweis, wenn mit der Annahme kein SEPA-Mandat liefe", async ({ browser }) => {
  test.setTimeout(120_000);
  const stamp = Date.now().toString(36);
  const person = { firstName: "Ole", lastName: `Mandat ${stamp}`, email: `ole.${stamp}@musterstadt.example` };
  const name = `${person.firstName} ${person.lastName}`;

  // Bestandsmitglied seit 2020 mit einem SEPA-Mandat von Papier aus dem Jahr 2020: Nur ein so altes Mandat kann
  // schon vor heute enden.
  const head = await signedIn(browser, DEMO.clubHead);
  const admin = head.page;
  await admin.goto("/personen/neu/");
  await admin.getByLabel("Vorname").fill(person.firstName);
  await admin.getByLabel("Nachname").fill(person.lastName);
  await admin.getByLabel("Geburtsdatum").fill("1990-05-17");
  await admin.getByRole("button", { name: "Anlegen" }).click();
  await expect(admin.getByRole("heading", { level: 1, name })).toBeVisible();
  const detail = new URL(admin.url()).pathname;
  await moreAction(admin, "link", "Vereinsmitgliedschaft");
  await admin.getByRole("textbox", { name: "Eintritt" }).fill("2020-01-01");
  await admin.getByRole("button", { name: "Eintritt eintragen" }).click();
  await expect(admin.getByText("Vereinsmitglied seit 01.01.2020")).toBeVisible();
  await moreAction(admin, "link", "Einladen");
  await admin.getByLabel("E-Mail-Adresse").fill(person.email);
  await admin.getByRole("button", { name: "Einladung schicken" }).click();
  await expect(admin.getByText(`Einladung an ${person.email} verschickt.`)).toBeVisible();
  await admin.goto(`${detail}?bereich=verein`);
  await admin.getByRole("link", { name: "SEPA-Mandat von Papier erfassen" }).click();
  await admin.getByLabel("Kontoinhaber", { exact: true }).fill(name);
  await admin.getByLabel("IBAN", { exact: true }).fill(TEST_IBAN);
  await admin.getByLabel("Erteilt am", { exact: true }).fill("2020-01-02");
  await admin.getByRole("button", { name: "Speichern" }).click();
  await expect(admin.getByRole("region", { name: "Tarif und SEPA-Mandat" })).toContainText("M-");

  // Antrag unter „Ich“ für eine Abteilung: Das laufende Mandat gilt weiter, es gibt keinen Schritt „SEPA-Mandat“
  const member = await browser.newContext();
  const page = await member.newPage();
  await page.goto(invitationLink(person.email));
  await page.getByRole("button", { name: "Einladung annehmen" }).click();
  await expect(page.getByRole("heading", { name: "Wie möchtest du dich anmelden?" })).toBeVisible();
  await setPassword(page, "Sicher-Ole-2468");
  await page.goto("/mitgliedschaft/beantragen/");
  await page.getByLabel("für mich", { exact: true }).check();
  await page.getByRole("button", { name: "Weiter" }).click();
  await page.getByRole("group", { name: "Turnen", exact: true }).getByRole("radio").last().check();
  await page.getByRole("button", { name: "Weiter" }).click();
  await expect(page.getByRole("heading", { level: 2, name: "Zusammenfassung" })).toBeVisible();
  await page.getByRole("checkbox", { name: /^Ich habe die Kündigungsregeln und die Datenschutzerklärung gelesen/ }).check();
  await page.getByRole("button", { name: "Antrag absenden" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Mitgliedschaft" })).toBeVisible();
  await member.close();

  // Austritt mit Eingang Anfang des Vorjahres: wirkt zum Ende des Vorjahres, das Mandat endet mit
  const lastYear = new Date().getFullYear() - 1;
  await admin.goto("/verein/mitgliedschaft/austritte/eintragen/");
  await admin.getByLabel("Person", { exact: true }).selectOption({ label: name });
  await admin.getByLabel("Eingang", { exact: true }).fill(`${lastYear}-01-15`);
  await admin.getByRole("button", { name: "Austritt eintragen" }).click();
  await expect(admin.getByText(`${name} tritt zum 31.12.${lastYear} aus dem Verein aus.`)).toBeVisible();

  await admin.goto("/verein/mitgliedschaft/");
  await admin.getByRole("link", { name, exact: true }).click();
  await expect(
    admin.getByRole("alert").filter({ hasText: "keine Mitgliedschaft mit laufendem SEPA-Mandat" }),
  ).toBeVisible();
  await expectNoA11yViolationsInBothSchemes(admin);
  // Ablehnen, damit „Zu tun“ der Vereinsleiterin wieder wie in den Demo-Daten ist
  await admin.getByRole("radio", { name: "Ablehnen" }).check();
  await admin.getByLabel("Begründung", { exact: true }).fill("Die Person ist ausgetreten.");
  await admin.getByRole("button", { name: "Entscheidung speichern" }).click();
  await expect(admin.getByText(`Mitgliedsantrag für ${name} entschieden: abgelehnt.`)).toBeVisible();
  await head.context.close();
});
