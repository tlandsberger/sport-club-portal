import { expect, test, type Page } from "@playwright/test";
import {
  ADMIN_STATE,
  applyUntilMandate,
  DEMO,
  DEMO_PASSWORD,
  departmentId,
  expectNoA11yViolations,
  expectNoA11yViolationsInBothSchemes,
  fillApplicant,
  fillMandate,
  freshNotificationPermission,
  gotoReauthenticated,
  guestPagePath,
  GUESTS,
  guestSignupPath,
  hrefOf,
  isoDate,
  loginWithPassword,
  openMoreActions,
  personPath,
  signedIn,
  signUpAsGuest,
  submitApplication,
  uploadPersonsCsv,
} from "./helpers";

type Entry = { path: string; heading: string | RegExp };

/** Ziel eines Links ohne Herkunft (``?bereich=``), damit sich Unterpfade wie „bearbeiten/“ anhängen lassen. */
const pathOf = async (locator: Locator) => (await hrefOf(locator)).split("?")[0];

/** Seiten mit Primärschlüsseln aus den Demo-Daten (Mia Meyer, Abteilung Turnen und ihr Feld „Riege“, dazu die zur
 * Löschung vorgemerkte Doris Dorn). */
async function adminPages(page: Page): Promise<Entry[]> {
  const scheduled = await personPath(page, "Doris Dorn");
  const person = await personPath(page, DEMO.child.name);
  await page.goto(person);
  const leave = await page.getByRole("link", { name: "Austritt", exact: true }).getAttribute("href");
  const turnen = await departmentId(page, "Turnen");
  await page.goto(`/abteilungen/${turnen}/felder/`);
  const field = await pathOf(page.getByRole("link", { name: "Riege", exact: true }));
  return [
    { path: "/", heading: /^Hallo/ },
    { path: "/bausteine/", heading: "Bausteine" },
    { path: "/zugang/anmeldung/", heading: "Meine Anmeldung" },
    { path: "/meine-daten/", heading: "Meine Daten" },
    { path: "/personen/", heading: "Personen" },
    { path: `/personen/bereich/verein/?abteilung=${turnen}`, heading: /Personen/ },
    { path: `/veranstalter/${turnen}/veranstaltungen/`, heading: /Veranstaltungen/ },
    { path: "/personen/?loeschung=1", heading: "Personen" },
    { path: scheduled, heading: "Doris Dorn" },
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
    { path: `${person}loeschen/`, heading: `${DEMO.child.name} löschen` },
    { path: person.replace("/personen/", "/auskunft/"), heading: `Auskunft für ${DEMO.child.name}` },
    { path: `${person}felder/${turnen}/`, heading: /Eigene Felder/ },
    { path: `/abteilungen/${turnen}/felder/`, heading: /Eigene Felder/ },
    { path: `/abteilungen/${turnen}/felder/neu/`, heading: "Feld anlegen" },
    { path: field, heading: "Feld „Riege“" },
    { path: `${field.replace(/bearbeiten\/$/, "")}auswahlwerte/`, heading: "Auswahlwerte für „Riege“" },
    { path: "/verein/", heading: "Verein" },
    { path: "/verein/erscheinungsbild/", heading: "Verein" },
    { path: "/verein/e-mail/", heading: "Verein" },
    { path: "/verein/abteilungen/", heading: "Verein" },
    { path: "/verein/abteilungen/neu/", heading: "Abteilung anlegen" },
    { path: `/verein/abteilungen/${turnen}/bearbeiten/`, heading: "Abteilung „Turnen“" },
    { path: `/verein/abteilungen/${turnen}/erscheinungsbild/`, heading: /Erscheinungsbild/ },
    { path: "/verein/piktogramme/", heading: "Verein" },
    { path: "/hilfe/", heading: "Hilfe" },
    { path: "/hilfe/erste-schritte/", heading: "Erste Schritte" },
    { path: "/hilfe/personen/", heading: "Personen verwalten" },
    { path: "/hilfe/verein/", heading: "Verein einrichten" },
    { path: "/hilfe/datenschutz/", heading: "Datenschutz" },
  ];
}

/** Verwaltung der Veranstaltungen aus Sicht der Abteilungsadministratorin Leichtathletik. */
async function eventAdminPages(page: Page): Promise<Entry[]> {
  await page.goto("/veranstaltungen/");
  const types = await hrefOf(page.locator('a[href$="/arten/"]'));
  const organizer = types.replace(/arten\/$/, "");
  const functions = `${organizer}funktionen/`;
  const templates = `${organizer}zielgruppen/`;
  const closures = `${organizer}ferien-und-feiertage/`;
  await page.goto(types);
  const type = await hrefOf(page.getByRole("link", { name: "Training", exact: true }));
  await page.goto(functions);
  const func = await hrefOf(page.getByRole("link", { name: "Trainer", exact: true }));
  await page.goto("/veranstaltungen/");
  const event = await pathOf(page.getByRole("link", { name: "Lauftraining", exact: true }));
  await page.goto(event);
  const upcoming = page.getByRole("region", { name: "Kommende Termine" });
  const occurrence = await pathOf(upcoming.locator('a[href^="/termine/"]'));
  const scheduleTrainers = await pathOf(page.locator('a[href*="/zeitplaene/"][href*="/uebungsleiter/"]'));
  const group = await pathOf(page.getByRole("link", { name: "Sprint und Mittelstrecke", exact: true }));
  await page.goto(`${occurrence}teilnehmer/eintragen/?suche=Ben`);
  const exception = await hrefOf(page.getByRole("link", { name: `${DEMO.athlete.name} eintragen` }));
  // Veranstaltung eines externen Ausrichters und ihr Termin
  await page.goto("/veranstaltungen/");
  const external = await pathOf(page.getByRole("link", { name: "Kreismeisterschaft", exact: true }));
  await page.goto(external);
  const externalOccurrence = await pathOf(upcoming.locator('a[href^="/termine/"]'));
  return [
    { path: "/veranstaltungen/", heading: "Veranstaltungen" },
    { path: types, heading: "Arten" },
    { path: `${types}neu/`, heading: /anlegen$/ },
    { path: type, heading: /„Training“$/ },
    { path: functions, heading: "Funktionen" },
    { path: `${functions}neu/`, heading: /anlegen$/ },
    { path: func, heading: /„Trainer“$/ },
    { path: "/veranstaltungen/neu/", heading: "Veranstaltung anlegen" },
    { path: event, heading: "Lauftraining" },
    { path: external, heading: "Kreismeisterschaft" },
    { path: externalOccurrence, heading: "Kreismeisterschaft" },
    { path: `${event}bearbeiten/`, heading: "Veranstaltung „Lauftraining“" },
    { path: `${event}absagen/`, heading: /absagen/i },
    { path: `${event}export/`, heading: "Excel-Export" },
    { path: `${event}zeitplaene/neu/`, heading: "Zeitplan anlegen" },
    { path: scheduleTrainers.replace(/uebungsleiter\/$/, ""), heading: "Zeitplan bearbeiten" },
    { path: scheduleTrainers, heading: "Fest eingeteilte Übungsleiter" },
    { path: `${event}termine/neu/`, heading: "Termin anlegen" },
    { path: occurrence, heading: "Lauftraining" },
    { path: `${occurrence}bearbeiten/`, heading: "Termin bearbeiten" },
    { path: `${occurrence}absagen/`, heading: "Termin absagen" },
    { path: templates, heading: /(^|· )Zielgruppen-Vorlagen/ },
    { path: `${templates}neu/`, heading: /Vorlage/ },
    { path: `${event}zielgruppen/neu/`, heading: /Zielgruppe/ },
    { path: group, heading: /Zielgruppe/ },
    { path: `${group}als-vorlage/`, heading: "Als Vorlage speichern" },
    { path: `${occurrence}zielgruppen/`, heading: /(^|· )Zielgruppen am/ },
    { path: `${event}angaben/`, heading: "Angaben bei der Anmeldung" },
    { path: `${event}angaben/neu/`, heading: "Frage anlegen" },
    { path: `${occurrence}teilnehmer/`, heading: "Teilnehmer" },
    { path: `${occurrence}teilnehmer/eintragen/`, heading: "Ausnahme eintragen" },
    { path: exception, heading: "Ausnahme eintragen" },
    { path: closures, heading: "Ferien und Feiertage" },
    { path: `${closures}import/`, heading: "Kalender importieren" },
    { path: "/hilfe/veranstaltungen/", heading: "Veranstaltungen verwalten" },
  ];
}

/** „Meine Nachweise“ mit offenen Punkten (Übungsleiterin aus den Demo-Daten): Erklärung abgeben und Führungszeugnis
 * melden. */
async function openRecordPages(page: Page): Promise<Entry[]> {
  await page.goto("/nachweise/");
  const declaration = await hrefOf(page.getByRole("link", { name: /^Lesen und abgeben\s?: Ehrenkodex/ }));
  const police = await hrefOf(page.getByRole("link", { name: /^Vorlage melden\s?: Erweitertes Führungszeugnis/ }));
  return [
    { path: "/nachweise/", heading: "Meine Nachweise" },
    { path: declaration, heading: "Ehrenkodex" },
    { path: police, heading: "Erweitertes Führungszeugnis" },
  ];
}

/** „Meine Nachweise“ mit abgegebener Erklärung und eingereichtem Nachweis (Demo-Übungsleiter). */
async function givenRecordPages(page: Page): Promise<Entry[]> {
  await page.goto("/nachweise/");
  const declaration = await hrefOf(page.getByRole("link", { name: /^Ansehen\s?: Ehrenkodex/ }));
  const proof = await hrefOf(page.getByRole("link", { name: /^Ansehen\s?: Erste-Hilfe-Kurs/ }));
  return [
    { path: "/nachweise/", heading: "Meine Nachweise" },
    { path: declaration, heading: "Ehrenkodex" },
    { path: proof, heading: "Erste-Hilfe-Kurs" },
  ];
}

/** Termine aus Sicht eines Übungsleiters: Übertragen, Austragen-Rückfrage, Meine Abrechnung, Tagesplan. */
async function trainerPages(page: Page): Promise<Entry[]> {
  await page.goto("/termine/");
  const occurrence = await hrefOf(page.getByRole("link", { name: "Lauftraining", exact: true }));
  await page.goto(occurrence);
  const day = await isoDate(page.getByRole("region", { name: "Termin", exact: true }));
  const name = DEMO.athleticsTrainer.name;
  const handOver = await hrefOf(page.getByRole("link", { name: `Funktion von ${name} übertragen` }));
  const withdraw = await hrefOf(page.getByRole("link", { name: `${name} austragen` }));
  await page.goto("/abrechnung/");
  const claim = await hrefOf(page.getByRole("link", { name: /^Abrechnung ansehen/ }));
  return [
    { path: "/termine/", heading: "Termine" },
    { path: "/termine/?ansicht=favoriten", heading: "Termine" },
    { path: occurrence, heading: "Lauftraining" },
    { path: handOver, heading: "Funktion übertragen" },
    { path: withdraw, heading: "Mich austragen" },
    { path: "/abrechnung/", heading: "Meine Abrechnung" },
    { path: claim, heading: /(^|· )Abrechnung / },
    { path: `/tagesplan/?tag=${day}`, heading: "Tagesplan" },
    { path: "/hilfe/uebungsleiter/", heading: "Übungsleiter" },
    ...(await givenRecordPages(page)),
  ];
}

/** Anmelden mit eigener Frage (Mitglied). */
async function memberPages(page: Page): Promise<Entry[]> {
  await page.goto("/termine/");
  const register = await hrefOf(page.getByRole("link", { name: `${DEMO.athlete.name} anmelden: Vereinsfest` }));
  // Widerrufene Einwilligung aus den Demo-Daten: erneut entscheiden, darunter der Verlauf
  await page.goto("/meine-daten/");
  const consent = await hrefOf(page.getByRole("link", { name: /^Lesen und entscheiden\s?: Fotos und Veröffentlichung/ }));
  return [
    { path: "/", heading: "Hallo Ben" },
    { path: "/termine/?ansicht=alle", heading: "Termine" },
    { path: "/termine/kalender/", heading: "Kalender abonnieren" },
    { path: register, heading: "Anmelden" },
    { path: "/meine-daten/", heading: "Meine Daten" },
    { path: consent, heading: "Fotos und Veröffentlichung" },
    { path: "/hilfe/termine/", heading: "Termine" },
  ];
}

/** Stundensätze, Abrechnungen, Prüfansicht (Monat mit eingereichter Abrechnung) und eine Abrechnung aus Sicht der
 * Abteilungsleiterin Leichtathletik (Menüpunkte führen zur eigenen Abteilung). */
async function ratePages(page: Page): Promise<Entry[]> {
  await page.goto("/abrechnungen/");
  const claims = new URL(page.url()).pathname;
  const submitted = page.getByRole("listitem").filter({ hasText: "eingereicht" });
  const review = await hrefOf(submitted.getByRole("link", { name: /^Prüfansicht / }));
  await page.goto(review);
  const claim = await hrefOf(page.getByRole("link", { name: DEMO.athleticsTrainer.name, exact: true }));
  return [
    { path: "/stundensaetze/", heading: "Stundensätze" },
    { path: claims, heading: "Abrechnungen" },
    { path: review, heading: /(^|· )Prüfansicht / },
    { path: claim, heading: /(^|· )Abrechnung / },
  ];
}

/** Vorlagen der Abteilung Leichtathletik: Liste, Anlegen, Vorlage mit Versionen und Versionsformulare. */
async function templatePages(page: Page): Promise<Entry[]> {
  await page.goto("/vorlagen/");
  const list = new URL(page.url()).pathname;
  const template = await pathOf(page.getByRole("link", { name: "Erste-Hilfe-Kurs", exact: true }));
  // Bearbeiten lässt sich nur eine unbeantwortete Version: eine inaktive Vorlage, die von niemandem etwas verlangt
  const link = page.getByRole("link", { name: "Hallenordnung", exact: true });
  if ((await link.count()) === 0) {
    await page.goto(`${list}neu/`);
    await page.getByLabel("Name").fill("Hallenordnung");
    await page.getByLabel("Aktiv").uncheck();
    await page.getByRole("button", { name: "Anlegen", exact: true }).click();
    await page.getByRole("link", { name: "Neue Version" }).click();
    await page.getByLabel("Text").fill("Beispieltext – vom Verein zu ersetzen.");
    await page.getByRole("button", { name: "Anlegen", exact: true }).click();
    await page.goto(list);
  }
  const unanswered = await pathOf(link);
  return [
    { path: list, heading: "Vorlagen" },
    { path: `${list}neu/`, heading: "Vorlage anlegen" },
    { path: template, heading: "Vorlage „Erste-Hilfe-Kurs“" },
    { path: `${template}version/`, heading: "Neue Version" },
    { path: `${unanswered}version/1/`, heading: "Version 1 bearbeiten" },
  ];
}

/** Einwilligungen aus Sicht des Elternteils (Demo: „Fotos und Veröffentlichung“, für das Kind erteilt): „Meine Daten“
 * des Kindes mit dem Abschnitt und die Seite mit Text, Widerruf und Verlauf. */
async function consentPages(page: Page): Promise<Entry[]> {
  await page.goto("/meine-daten/");
  const child = page.getByRole("navigation", { name: "Person wählen" }).getByRole("link", { name: "Mia", exact: true });
  const overview = await hrefOf(child);
  await child.click();
  await expect(page.getByRole("region", { name: "Einwilligungen" })).toBeVisible();
  const consent = await hrefOf(page.getByRole("link", { name: /^Lesen und entscheiden\s?: Fotos und Veröffentlichung/ }));
  return [
    { path: overview, heading: "Meine Daten" },
    { path: consent, heading: "Fotos und Veröffentlichung" },
  ];
}

/** Prüfliste mit Ulfs eingereichtem Nachweis, der Nachweis selbst, die Übersicht sowie das Erfassen auf Papier und
 * direkt (Abteilungsleiterin Leichtathletik). */
async function proofPages(page: Page): Promise<Entry[]> {
  await page.goto("/nachweise/pruefen/"); // alte Adresse: leitet in den Bereich der Abteilung weiter
  const review = new URL(page.url()).pathname;
  const name = DEMO.athleticsTrainer.name;
  const detail = await hrefOf(page.getByRole("link", { name: `${name}: Erste-Hilfe-Kurs`, exact: true }));
  await page.goto("/nachweise/uebersicht/");
  const overview = new URL(page.url()).pathname;
  // Die Links stehen in zugeklappten Listen, deshalb nicht über die Rolle suchen
  const open = DEMO.athleticsAdmin.name;
  const paper = await hrefOf(page.locator('a[href*="/papier/"]').filter({ hasText: `Ehrenkodex (${open})` }));
  const record = await hrefOf(page.locator("a").filter({ hasText: `Erweitertes Führungszeugnis (${open})` }));
  const consent = await hrefOf(
    page.locator('a[href*="/einwilligungen/papier/"]').filter({ hasText: "Fotos und Veröffentlichung" }).first(),
  );
  return [
    { path: consent, heading: "Fotos und Veröffentlichung" },
    { path: review, heading: "Nachweise prüfen" },
    { path: detail, heading: "Erste-Hilfe-Kurs" },
    { path: overview, heading: "Übersicht Nachweise" },
    { path: paper, heading: "Ehrenkodex" },
    { path: record, heading: "Erweitertes Führungszeugnis" },
  ];
}

/** Verein als Veranstalter: eine Frage bearbeiten und die Ferien des Vereins. */
async function clubPages(page: Page): Promise<Entry[]> {
  await page.goto("/vorlagen/verein/");
  const template = await hrefOf(page.getByRole("link", { name: "Erweitertes Führungszeugnis", exact: true }));
  await page.goto("/vorlagen/verein/");
  const consent = await hrefOf(page.getByRole("link", { name: "Fotos und Veröffentlichung", exact: true }));
  await page.goto("/veranstaltungen/");
  const event = await pathOf(page.getByRole("link", { name: "Vereinsfest", exact: true }));
  await page.goto(`${event}angaben/`);
  const question = await hrefOf(page.getByRole("link", { name: "Was bringst du mit?", exact: true }));
  return [
    { path: question, heading: "Frage „Was bringst du mit?“" },
    { path: "/veranstalter/verein/veranstaltungen/", heading: /Veranstaltungen/ },
    { path: "/nachweise/pruefen/verein/", heading: /Nachweise prüfen/ },
    { path: "/veranstalter/verein/ferien-und-feiertage/", heading: /(^|· )Ferien und Feiertage/ },
    { path: "/stundensaetze/verein/", heading: "Stundensätze" },
    { path: "/abrechnungen/verein/", heading: "Abrechnungen" },
    { path: "/vorlagen/verein/", heading: "Vorlagen" },
    { path: template, heading: "Vorlage „Erweitertes Führungszeugnis“" },
    { path: consent, heading: "Vorlage „Fotos und Veröffentlichung“" },
    { path: "/nachweise/uebersicht/verein/", heading: "Übersicht Nachweise" },
  ];
}

/** Verwaltung rund um Gäste: Anmeldelink, Schnellzugang und Anhänge der Veranstaltung, Anhang-Formular, Export. */
async function guestAdminPages(page: Page): Promise<Entry[]> {
  await page.goto("/veranstaltungen/");
  const event = await pathOf(page.getByRole("link", { name: GUESTS.event, exact: true }));
  return [
    { path: event, heading: GUESTS.event },
    { path: `${event}anhaenge/neu/`, heading: "Anhang hochladen" },
    { path: `${event}export/`, heading: "Excel-Export" },
  ];
}

/** Übungsleiterin: Termin mit Schnellzugang, Teilnehmer mit Gast, Gast eintragen und bearbeiten. */
async function guestTrainerPages(page: Page): Promise<Entry[]> {
  await page.goto("/termine/");
  const occurrence = await pathOf(page.getByRole("link", { name: GUESTS.event, exact: true }));
  await page.goto(`${occurrence}teilnehmer/`);
  const edit = await hrefOf(page.getByRole("link", { name: `Daten von ${GUESTS.guest.name} ändern` }));
  return [
    { path: occurrence, heading: GUESTS.event },
    { path: `${occurrence}teilnehmer/`, heading: "Teilnehmer" },
    { path: `${occurrence}gaeste/neu/`, heading: "Gast eintragen" },
    { path: edit, heading: "Daten des Gastes" },
  ];
}

/** Shop in „Ich“ für das Elternteil: Produkte und Runden, Formular der offenen Runde („Winter“, Bestellung für Mia),
 * Einzelbestellung für Emil (mit Adresse), seine Bestellungen. */
async function shopParentPages(page: Page): Promise<Entry[]> {
  await page.goto("/shop/");
  const round = await hrefOf(page.getByRole("link", { name: "Bestellung für Mia ändern" }));
  const single = await hrefOf(page.getByRole("link", { name: "Für Emil einzeln bestellen" }));
  await page.goto("/shop/bestellungen/");
  const order = await hrefOf(page.getByRole("main").getByRole("link", { name: /^Bestellung \d/ }));
  return [
    { path: "/shop/", heading: "Shop" },
    { path: round, heading: "Bestellrunde „Winter“" },
    { path: single, heading: "Einzelbestellung" },
    { path: "/shop/bestellungen/", heading: "Meine Bestellungen" },
    { path: order, heading: /^Bestellung \d/ },
    { path: "/hilfe/shop/", heading: "Shop" },
  ];
}

/** Mitglied ohne Adresse: Hinweis statt Formular der Einzelbestellung; dazu die bestätigte Bestellung aus
 * „Herbst“ mit Zahlungsinformationen. */
async function shopMemberPages(page: Page): Promise<Entry[]> {
  await page.goto("/shop/");
  const single = await hrefOf(page.getByRole("link", { name: "Für dich einzeln bestellen" }));
  await page.goto("/shop/bestellungen/");
  const confirmed = page.getByRole("main").getByRole("listitem").filter({ hasText: "Sammelbestellung „Herbst“" });
  const order = await hrefOf(confirmed.getByRole("link"));
  return [
    { path: single, heading: "Einzelbestellung" },
    { path: order, heading: /^Bestellung \d/ },
  ];
}

/** Verwaltung des Shops der Leichtathletik: Reiter, Produkt, geschlossene Runde „Herbst“, Bestellung, Anlegen. */
async function shopHeadPages(page: Page): Promise<Entry[]> {
  // Der Menüpunkt „Abrechnungen“ führt zur eigenen Abteilung
  await page.goto("/abrechnungen/");
  const shop = `/veranstalter/${new URL(page.url()).pathname.match(/\d+/)![0]}/shop/`;
  await page.goto(shop);
  const product = await pathOf(page.getByRole("link", { name: "T-Shirt", exact: true }));
  await page.goto(`${shop}bestellrunden/`);
  const round = await pathOf(page.getByRole("link", { name: "Herbst", exact: true }));
  await page.goto(round);
  const order = await pathOf(page.getByRole("link", { name: new RegExp(`^${DEMO.athlete.name} · `) }));
  const create = await hrefOf(page.locator('a[href*="?runde="]'));
  await page.goto(create);
  await page.getByLabel("Bestellen für").selectOption({ label: DEMO.athleticsHead.name });
  await page.getByRole("button", { name: "Weiter" }).click();
  await expect(page.getByRole("button", { name: "Anlegen", exact: true })).toBeVisible();
  const createForPerson = new URL(page.url()).pathname + new URL(page.url()).search;
  return [
    { path: shop, heading: /(^|· )Shop$/ },
    { path: `${shop}produkte/neu/`, heading: /Produkt anlegen/ },
    { path: product, heading: /Produkt „T-Shirt“/ },
    { path: `${shop}bestellrunden/`, heading: /(^|· )Shop$/ },
    { path: `${shop}bestellrunden/neu/`, heading: /Bestellrunde anlegen/ },
    { path: round, heading: /Bestellrunde „Herbst“/ },
    { path: round.replace(/bestellungen\/$/, ""), heading: /Bestellrunde „Herbst“/ },
    { path: order, heading: /Bestellung \d/ },
    { path: `${order}?stornieren=1`, heading: /Bestellung \d/ },
    { path: create, heading: /Bestellung anlegen/ },
    { path: createForPerson, heading: /Bestellung anlegen/ },
    { path: `${shop}einzelbestellungen/`, heading: /(^|· )Shop$/ },
    { path: `${shop}einstellungen/`, heading: /(^|· )Shop$/ },
  ];
}

/** Shop des Vereins: die offene Runde „Winter“ mit Bestellungen. */
async function shopClubPages(page: Page): Promise<Entry[]> {
  const rounds = "/veranstalter/verein/shop/bestellrunden/";
  await page.goto(rounds);
  const round = await pathOf(page.getByRole("link", { name: "Winter", exact: true }));
  return [
    { path: "/veranstalter/verein/shop/", heading: /(^|· )Shop$/ },
    { path: round, heading: /Bestellrunde „Winter“/ },
    { path: round.replace(/bestellungen\/$/, ""), heading: /Bestellrunde „Winter“/ },
  ];
}

/** „Ich“ → „Mitgliedschaft“ eines volljährigen Mitglieds mit SEPA-Mandat (Demo: Ben). */
async function membershipMemberPages(page: Page): Promise<Entry[]> {
  await page.goto("/mitgliedschaft/");
  const club = await hrefOf(page.getByRole("link", { name: /^Austritt erklären\s?: Verein/ }));
  const department = await hrefOf(page.getByRole("link", { name: /^Austritt erklären\s?: Leichtathletik/ }));
  const bank = await hrefOf(page.getByRole("link", { name: /^Bankverbindung ändern/ }));
  return [
    { path: "/mitgliedschaft/", heading: "Mitgliedschaft" },
    { path: club, heading: "Austritt erklären" },
    { path: department, heading: "Austritt erklären" },
    { path: bank, heading: "Bankverbindung ändern" },
  ];
}

/** „Verein“ → „Mitgliedschaft“ und der Abschnitt auf der Personenseite (Vereinsleiterin). */
async function membershipHeadPages(page: Page): Promise<Entry[]> {
  const base = "/verein/mitgliedschaft/";
  await page.goto(base);
  const adult = await hrefOf(page.getByRole("link", { name: "Hanna Hartmann", exact: true }));
  const child = await hrefOf(page.getByRole("link", { name: "Lotta Meyer", exact: true }));
  await page.goto(`${base}austritte/`);
  const date = await hrefOf(page.getByRole("link", { name: /^Datum ändern\s?: Karl Krüger/ }));
  await page.goto(`${base}tarife/`);
  const tariff = await hrefOf(page.getByRole("main").getByRole("link", { name: "Turnen", exact: true }));
  await page.goto(`${base}kuendigungsregeln/`);
  const rule = await hrefOf(page.getByRole("main").getByRole("link", { name: "Turnen", exact: true }));
  const person = await personPath(page, DEMO.athlete.name);
  await page.goto(`${person}?bereich=verein`);
  await expect(page.getByRole("region", { name: "Tarif und SEPA-Mandat" })).toBeVisible();
  const paper = await hrefOf(page.getByRole("link", { name: "SEPA-Mandat von Papier erfassen" }));
  return [
    { path: base, heading: "Mitgliedschaft" },
    { path: `${base}?stand=entschieden`, heading: "Mitgliedschaft" },
    { path: adult, heading: "Mitgliedsantrag Hanna Hartmann" },
    { path: child, heading: "Mitgliedsantrag Lotta Meyer" },
    { path: `${base}austritte/`, heading: "Mitgliedschaft" },
    { path: `${base}austritte/eintragen/`, heading: "Austritt eintragen" },
    { path: date, heading: "Austrittsdatum ändern" },
    { path: `${base}tarife/`, heading: "Mitgliedschaft" },
    { path: `${base}tarife/neu/`, heading: "Tarif anlegen" },
    { path: tariff, heading: "Tarif „Turnen“" },
    { path: `${base}kuendigungsregeln/`, heading: "Mitgliedschaft" },
    { path: rule, heading: "Kündigungsregeln Turnen" },
    { path: `${base}sepa/`, heading: "Mitgliedschaft" },
    { path: `${base}einstellungen/`, heading: "Mitgliedschaft" },
    { path: `${person}?bereich=verein`, heading: DEMO.athlete.name },
    { path: paper, heading: "SEPA-Mandat von Papier erfassen" },
    { path: "/hilfe/mitgliedschaft/", heading: "Mitgliedschaft" },
  ];
}

async function checkPages(page: Page, pages: Entry[]) {
  for (const { path, heading } of pages) {
    await test.step(path, async () => {
      await page.goto(path);
      await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
      await expectNoA11yViolations(page);
    });
  }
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

    test("Verein → Schlüssel nach erneuter Anmeldung", async ({ browser }) => {
      const context = await browser.newContext({ storageState: ADMIN_STATE, colorScheme: scheme });
      await freshNotificationPermission(context);
      const page = await context.newPage();
      // Das Passwortformular von „Erneut anmelden“ gleich mitprüfen. Direkt aufgerufen: Die gespeicherte Anmeldung ist
      // nach dem ersten Durchlauf noch bestätigt, die Umleitung dorthin prüft pytest (club/tests/test_keys.py).
      await page.goto("/anmeldung/reauthenticate/?next=/verein/schluessel/");
      await expect(page.locator('input[name="password"]')).toBeVisible();
      await expectNoA11yViolations(page);
      await gotoReauthenticated(page, "/verein/schluessel/");
      await expect(page.getByRole("heading", { level: 1, name: "Verein" })).toBeVisible();
      await expect(page.getByText("Datei im Datenverzeichnis", { exact: true })).toBeVisible();
      await expect(page.getByRole("button", { name: "Exportieren" })).toBeVisible();
      await expectNoA11yViolations(page);
      await context.close();
    });

    for (const [device, viewport] of Object.entries({
      Desktop: { width: 1280, height: 900 },
      Handy: { width: 390, height: 844 },
    })) {
      test(`Umschalter geöffnet und per Tastatur (${device})`, async ({ browser }) => {
        const { context, page } = await signedIn(browser, DEMO.athleticsHead, { colorScheme: scheme, viewport });
        await page.goto("/");
        // Seitenleiste und Kopfleiste haben je einen Umschalter, sichtbar ist der zur Breite passende
        const summary = page.locator("details[data-area-switcher] > summary:visible");
        const list = page.locator("details[data-area-switcher][open] .dropdown-content");
        await summary.focus();
        await page.keyboard.press("Enter");
        await page.waitForFunction(() => {
          const menu = document.querySelector("details[data-area-switcher][open] .dropdown-content");
          return menu !== null && getComputedStyle(menu).opacity === "1";
        });
        await expect(list.getByRole("link", { name: "Ich", exact: true })).toHaveAttribute("aria-current", "true");
        await expectNoA11yViolations(page);
        await summary.hover();
        await expectNoA11yViolations(page);
        await page.keyboard.press("Tab");
        await expect(list.getByRole("link", { name: "Ich", exact: true })).toBeFocused();
        await page.keyboard.press("Tab");
        await expect(list.getByRole("link", { name: "Leichtathletik" })).toBeFocused();
        await page.keyboard.press("Enter");
        await expect(page.getByRole("heading", { level: 1, name: "Leichtathletik · Übersicht" })).toBeVisible();
        await expectNoA11yViolations(page);
        await context.close();
      });
    }

    test("Übersichten, „Zu tun“, Familienleiste und Reiter", async ({ browser }) => {
      const club = await signedIn(browser, DEMO.clubHead, { colorScheme: scheme });
      const turnen = await departmentId(club.page, "Turnen");
      await checkPages(club.page, [
        { path: "/uebersicht/verein/", heading: "Verein · Übersicht" },
        { path: `/uebersicht/verein/?abteilung=${turnen}`, heading: "Verein · Übersicht" },
      ]);
      await expect(club.page.getByLabel("Abteilung", { exact: true })).toHaveValue(turnen);
      await club.context.close();

      // Abteilungsleitung mit Aufgaben: Übersicht ihrer Abteilung und Startseite
      const head = await signedIn(browser, DEMO.turnenHead, { colorScheme: scheme });
      await checkPages(head.page, [{ path: `/uebersicht/${turnen}/`, heading: "Turnen · Übersicht" }]);
      await checkPages(head.page, [{ path: "/", heading: "Hallo Tom" }]);
      await expect(head.page.getByRole("region", { name: "Zu tun" }).getByRole("link")).not.toHaveCount(0);
      await head.context.close();

      const parent = await signedIn(browser, DEMO.parent, { colorScheme: scheme });
      const persons = parent.page.getByRole("navigation", { name: "Person wählen" });
      await checkPages(parent.page, [{ path: "/termine/", heading: "Termine" }]);
      await expect(persons.getByRole("link")).toHaveText(["Alle", "Emil", "Mia"]);
      await checkPages(parent.page, [{ path: "/meine-daten/", heading: "Meine Daten" }]);
      await expect(persons.getByRole("link")).toHaveText(["Petra", "Emil", "Mia"]);
      await parent.context.close();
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

    test("Veranstaltungen und Termine", async ({ browser }) => {
      test.setTimeout(180_000);
      const cases = [
        { user: DEMO.athleticsAdmin, pages: eventAdminPages },
        { user: DEMO.athleticsTrainer, pages: trainerPages },
        { user: DEMO.athleticsAdmin, pages: openRecordPages },
        { user: DEMO.athlete, pages: memberPages },
        { user: DEMO.athleticsHead, pages: ratePages },
        { user: DEMO.clubHead, pages: clubPages },
        { user: DEMO.athleticsHead, pages: templatePages },
        { user: DEMO.athleticsHead, pages: proofPages },
      ];
      for (const { user, pages } of cases) {
        const { context, page } = await signedIn(browser, user, { colorScheme: scheme });
        await checkPages(page, await pages(page));
        await context.close();
      }
    });

    test("Shop", async ({ browser }) => {
      test.setTimeout(120_000);
      const cases = [
        { user: DEMO.parent, pages: shopParentPages },
        { user: DEMO.athlete, pages: shopMemberPages },
        { user: DEMO.athleticsHead, pages: shopHeadPages },
        { user: DEMO.clubHead, pages: shopClubPages },
      ];
      for (const { user, pages } of cases) {
        const { context, page } = await signedIn(browser, user, { colorScheme: scheme });
        await checkPages(page, await pages(page));
        await context.close();
      }
    });

    test("Mitgliedschaft", async ({ browser }) => {
      test.setTimeout(120_000);
      const member = await signedIn(browser, DEMO.athlete, { colorScheme: scheme });
      await checkPages(member.page, await membershipMemberPages(member.page));
      // „Mitgliedschaft beantragen“ für eine weitere Abteilung, Schritt für Schritt, ohne abzusenden
      const next = async (heading: string) => {
        await member.page.getByRole("button", { name: "Weiter" }).click();
        await expect(member.page.getByRole("heading", { level: 2, name: heading })).toBeVisible();
        await expectNoA11yViolations(member.page);
      };
      await member.page.goto("/mitgliedschaft/beantragen/");
      await expect(member.page.getByRole("heading", { level: 2, name: "Für wen" })).toBeVisible();
      await expectNoA11yViolations(member.page);
      await member.page.getByLabel("für mich", { exact: true }).check();
      await next("Mitgliedschaften");
      await member.page.getByRole("group", { name: "Turnen", exact: true }).getByRole("radio").last().check();
      await next("Zusammenfassung");
      await member.page.getByRole("button", { name: "Abbrechen" }).click();
      await member.context.close();

      // Elternteil: der unter „Ich“ gestellte Antrag für ein weiteres Kind
      const parent = await signedIn(browser, DEMO.parent, { colorScheme: scheme });
      await checkPages(parent.page, [{ path: "/mitgliedschaft/", heading: "Mitgliedschaft" }]);
      await parent.context.close();

      const head = await signedIn(browser, DEMO.clubHead, { colorScheme: scheme });
      await checkPages(head.page, await membershipHeadPages(head.page));
      await head.page.goto(`${await personPath(head.page, DEMO.athlete.name)}?bereich=verein`);
      await head.page.getByRole("button", { name: "IBAN anzeigen" }).click();
      await expect(head.page.getByRole("heading", { level: 1, name: /SEPA-Mandat M-/ })).toBeVisible();
      await expectNoA11yViolations(head.page);
      // Blätterleiste: Die Demo-Daten haben in „Entschieden“ eine zweite Seite (dasselbe Partial wie in „Austritte“)
      await head.page.goto("/verein/mitgliedschaft/?stand=entschieden");
      const pager = head.page.getByRole("navigation", { name: "Seiten der entschiedenen Anträge" });
      await expect(pager).toBeVisible();
      await expectNoA11yViolations(head.page);
      await pager.getByRole("link", { name: "Weiter" }).click();
      await expect(pager).toContainText("Seite 2 von");
      await expectNoA11yViolations(head.page);
      await head.context.close();
    });

    test("Gäste: Verwaltung und Übungsleiter", async ({ browser }) => {
      const cases = [
        { user: DEMO.turnenHead, pages: guestAdminPages },
        { user: DEMO.turnenTrainer, pages: guestTrainerPages },
      ];
      for (const { user, pages } of cases) {
        const { context, page } = await signedIn(browser, user, { colorScheme: scheme });
        await checkPages(page, await pages(page));
        await context.close();
      }
    });

    test("Gäste: öffentliche Anmeldung und Gast-Seite", async ({ browser, page }) => {
      const signup = await guestSignupPath(browser);
      const guest = { firstName: "Greta", lastName: `Axetest${Date.now()}`, email: `gast-axe-${Date.now()}@gast.example` };
      await checkPages(page, [
        { path: signup, heading: "Als Gast anmelden" },
        { path: "/gaeste/anmelden/unbekannt/", heading: "Dieser Anmeldelink ist nicht mehr gültig." },
        { path: "/gast/unbekannt/", heading: "Diese Seite gibt es nicht (mehr)" },
      ]);
      await page.goto(signup);
      await page.getByRole("button", { name: "Anmelden", exact: true }).click();
      await expect(page.getByText("Bitte wähle mindestens einen Termin.")).toBeVisible();
      await expectNoA11yViolations(page);

      await signUpAsGuest(page, signup, guest);
      await expectNoA11yViolations(page);
      const own = guestPagePath(guest.email);
      await checkPages(page, [{ path: own, heading: `Hallo ${guest.firstName}` }]);
      // Abschnitt „Einwilligungen“ (Demo-Vorlage des Vereins); der Gast ist minderjährig
      await expect(page.getByRole("region", { name: "Einwilligungen" })).toBeVisible();
      await expect(page.getByLabel("Name der erziehungsberechtigten Person")).not.toHaveCount(0);
      await page.getByRole("button", { name: "Anmeldung bestätigen" }).click();
      await expect(page.getByText(/^Danke, deine Anmeldung ist bestätigt\./)).toBeVisible();
      await expectNoA11yViolations(page);
      await checkPages(page, [{ path: `${own}daten/`, heading: "Meine Daten ändern" }]);
      // Absagen: Nur angemeldete Gäste stehen in der Personenliste von Turnen (visual.spec.ts)
      await page.goto(own);
      await page.getByRole("button", { name: new RegExp(`^Absagen: ${GUESTS.event}`) }).click();
      await expect(page.getByText(/^Du hast für .* abgesagt\.$/)).toBeVisible();
      await expectNoA11yViolations(page);
    });

    test("Gäste: Anmeldung derzeit nicht möglich und unbekannter Schnellzugang-Code", async ({ browser, page }) => {
      const signup = await guestSignupPath(browser);
      const head = await signedIn(browser, DEMO.turnenHead, { colorScheme: scheme });
      const welcome = async (on: boolean) => {
        await head.page.goto("/veranstaltungen/");
        await head.page.getByRole("link", { name: GUESTS.event, exact: true }).click();
        await head.page.getByRole("link", { name: "Bearbeiten", exact: true }).click();
        await head.page.getByLabel("Gäste willkommen").setChecked(on);
        await head.page.getByRole("button", { name: "Speichern" }).click();
        await expect(head.page.getByRole("heading", { level: 1, name: GUESTS.event })).toBeVisible();
      };
      await welcome(false);
      try {
        await checkPages(page, [{ path: signup, heading: "Anmeldung derzeit nicht möglich" }]);
      } finally {
        await welcome(true);
      }
      await head.page.goto("/q/ZZZZZZ/");
      await expect(head.page.getByText("Code nicht gefunden.")).toBeVisible();
      await expectNoA11yViolations(head.page);
      await head.context.close();
    });

    test("Eigene Zielgruppen eines Termins", async ({ browser }) => {
      // Letzter kommender Termin von „Lauftraining“, damit andere Seiten und Bilder unberührt bleiben; am Ende zurück
      const { context, page } = await signedIn(browser, DEMO.athleticsAdmin, { colorScheme: scheme });
      await page.goto("/veranstaltungen/");
      await page.goto(await hrefOf(page.getByRole("link", { name: "Lauftraining", exact: true })));
      const links = page.getByRole("region", { name: "Kommende Termine" }).locator('a[href*="/zielgruppen/"]');
      const groups = await pathOf(links.last());
      await page.goto(groups);
      await page.getByRole("button", { name: "Für diesen Termin anpassen" }).click();
      await expect(page.getByRole("link", { name: "Zielgruppe anlegen" })).toBeVisible();
      const own = await hrefOf(page.getByRole("link", { name: "Sprint und Mittelstrecke", exact: true }));
      await checkPages(page, [
        { path: groups, heading: /(^|· )Zielgruppen am/ },
        { path: `${groups}neu/`, heading: /Zielgruppe/ },
        { path: own, heading: /Zielgruppe/ },
      ]);
      await page.goto(groups);
      await openMoreActions(page);
      await page.getByRole("button", { name: "Wieder wie die Veranstaltung" }).click();
      await expect(page.getByRole("button", { name: "Für diesen Termin anpassen" })).toBeVisible();
      await context.close();
    });

    test("Kalender-Import: Vorschau", async ({ browser }) => {
      const { context, page } = await signedIn(browser, DEMO.clubHead, { colorScheme: scheme });
      await page.goto("/veranstalter/verein/ferien-und-feiertage/import/");
      await page.getByLabel("Kalenderdatei (.ics, höchstens 1 MB)").setInputFiles("e2e/fixtures/ferien.ics");
      await page.getByRole("button", { name: "Hochladen" }).click();
      await expect(page.getByRole("heading", { name: "Neu (2)" })).toBeVisible();
      await expectNoA11yViolations(page);
      // Nichts übernehmen
      await page.getByRole("button", { name: "Abbrechen" }).click();
      await expect(page.getByRole("button", { name: "Hochladen" })).toBeVisible();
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
        const extra = user === DEMO.parent ? await consentPages(page) : [];
        for (const { path, heading } of [...pages, ...extra]) {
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

// Einmal in beiden Designs statt je Design: Jeder abgesendete Antrag zählt für die Begrenzung je Anschluss.
test("Barrierefreiheit: Antragsformular „Mitglied werden“ und Bestätigung (hell und dunkel)", async ({ page }) => {
  test.setTimeout(120_000);
  const email = `axe.${Date.now().toString(36)}@musterstadt.example`;
  await page.goto("/mitglied-werden/");
  await expect(page.getByRole("heading", { level: 1, name: "Mitglied werden" })).toBeVisible();
  await expectNoA11yViolationsInBothSchemes(page);
  await page.getByRole("button", { name: "Weiter" }).click();
  await expect(page.getByText("Bitte prüf die markierten Angaben.")).toBeVisible();
  await expectNoA11yViolationsInBothSchemes(page);
  await fillApplicant(page, { firstName: "Alex", lastName: "Axetest", email });
  await expectNoA11yViolationsInBothSchemes(page);
  await applyUntilMandate(page);
  await expectNoA11yViolationsInBothSchemes(page);
  await fillMandate(page, "Alex Axetest");
  await expectNoA11yViolationsInBothSchemes(page);
  // Nicht bestätigen: Der Antrag bleibt unbestätigt und erscheint nirgends
  const confirm = await submitApplication(page, email);
  await expectNoA11yViolationsInBothSchemes(page);
  await page.goto(confirm);
  await expect(page.getByRole("button", { name: "Antrag bestätigen" })).toBeVisible();
  await expectNoA11yViolationsInBothSchemes(page);
  await page.goto("/mitglied-werden/bestaetigen/unbekannt/");
  await expect(page.getByRole("heading", { level: 1, name: "Link ungültig" })).toBeVisible();
  await expectNoA11yViolationsInBothSchemes(page);
});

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
  await expect(navigation.getByRole("link", { name: "Übersicht" })).toBeVisible();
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
