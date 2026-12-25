import { expect, test, type Browser, type BrowserContextOptions, type Locator, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import {
  ADMIN_STATE,
  applyUntilMandate,
  DEMO,
  DEMO_PASSWORD,
  departmentId,
  fillApplicant,
  freshNotificationPermission,
  gotoReauthenticated,
  hrefOf,
  isoDate,
  loginWithPassword,
  personPath,
  pushNotificationsReady,
  TEST_IBAN,
  uploadPersonsCsv,
  waitForAnimations,
} from "./helpers";

/**
 * Screenshots für die Hilfe. Läuft als eigenes Projekt nach allen anderen Tests und nutzt deren Daten (Demo-Daten des
 * TSV Musterstadt). Mit HELP_SCREENSHOTS=1 (`npm run help:screenshots`) landen die Bilder in
 * portal/help/static/help/img, sonst nur in test-results/hilfe: Die CI prüft damit die Abläufe, ohne dass sich
 * versionierte Bilder ändern.
 */
const OUT = process.env.HELP_SCREENSHOTS ? "portal/help/static/help/img" : "test-results/hilfe";
mkdirSync(OUT, { recursive: true });

const VIEWS: Record<string, BrowserContextOptions> = {
  desktop: { viewport: { width: 1280, height: 800 } },
  handy: { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2 },
};

/** Je Theme ein Bild; die Hilfe zeigt das zum gewählten Theme passende (Tag `screenshot`). */
const SCHEMES = [
  ["light", ""],
  ["dark", "-dunkel"],
] as const;

type State = Awaited<ReturnType<import("@playwright/test").BrowserContext["storageState"]>> | string | undefined;

async function stateFor(browser: Browser, email: string, password: string): Promise<State> {
  const context = await browser.newContext();
  const page = await context.newPage();
  await loginWithPassword(page, email, password);
  const state = await context.storageState();
  await context.close();
  return state;
}

/** Je ein Bild für Desktop und Handy, hell und dunkel. ``open`` führt zur Seite, ``target`` wählt optional einen Ausschnitt. */
async function shoot(
  browser: Browser,
  state: State,
  name: string,
  open: (page: Page) => Promise<void>,
  target?: (page: Page) => Locator,
) {
  for (const [view, options] of Object.entries(VIEWS)) {
    for (const [scheme, suffix] of SCHEMES) {
      const context = await browser.newContext({ ...options, storageState: state, colorScheme: scheme, locale: "de-DE" });
      await freshNotificationPermission(context);
      const page = await context.newPage();
      await open(page);
      await pushNotificationsReady(page);
      await page.evaluate(() => document.fonts.ready);
      const path = `${OUT}/${name}-${view}${suffix}.jpg`;
      const settings = { path, type: "jpeg", quality: 80, animations: "disabled" } as const;
      if (target) await target(page).screenshot(settings);
      else await page.screenshot(settings);
      await context.close();
    }
  }
}

test("Screenshots für die Hilfe", async ({ browser }) => {
  test.setTimeout(600_000);
  const parent = await stateFor(browser, DEMO.parent.email, DEMO_PASSWORD);

  const athlete = await stateFor(browser, DEMO.athlete.email, DEMO_PASSWORD);
  const trainer = await stateFor(browser, DEMO.athleticsTrainer.email, DEMO_PASSWORD);

  const head = await stateFor(browser, DEMO.athleticsHead.email, DEMO_PASSWORD);
  const turnenHead = await stateFor(browser, DEMO.turnenHead.email, DEMO_PASSWORD);
  const clubHead = await stateFor(browser, DEMO.clubHead.email, DEMO_PASSWORD);

  const setup = await browser.newContext({ storageState: ADMIN_STATE });
  const setupPage = await setup.newPage();
  const childPath = await personPath(setupPage, DEMO.child.name);
  // Ausgetretene, vorgemerkte Person ohne Löschsperre aus den Demo-Daten.
  const departedPath = await personPath(setupPage, "Doris Dorn");
  const athletics = await departmentId(setupPage, "Leichtathletik");
  // Veranstaltung mit „Gäste willkommen“ aus den Demo-Daten und ihr öffentlicher Anmeldelink.
  await setupPage.goto("/veranstaltungen/");
  const guestEventPath = await hrefOf(setupPage.getByRole("link", { name: "Schnupperturnen", exact: true }));
  await setupPage.goto(guestEventPath);
  const signupPath = new URL(await setupPage.locator("#anmeldelink").inputValue()).pathname;
  await setup.close();
  const childId = childPath.match(/\d+/)![0];

  // Ich mit Familie und „Zu tun“; die Reiter mit gewähltem Kind, damit sich das Bild von „meine-daten“ unterscheidet.
  await shoot(browser, turnenHead, "start-zu-tun", async (page) => {
    await page.goto("/");
    await expect(page.getByRole("region", { name: "Zu tun" }).getByRole("link")).not.toHaveCount(0);
    await waitForAnimations(page);
  });
  await shoot(browser, parent, "termine-familie", async (page) => {
    await page.goto("/termine/");
    await expect(page.getByRole("navigation", { name: "Person wählen" }).getByRole("link")).toHaveText(["Alle", "Emil", "Mia"]);
    // Oben ab der Überschrift: Titel und Leiste (am Desktop auch die ersten Zeilen mit Vornamen)
    await waitForAnimations(page);
  });
  await shoot(browser, parent, "meine-daten-reiter", async (page) => {
    await page.goto(`/meine-daten/?person=${childId}`);
    const persons = page.getByRole("navigation", { name: "Person wählen" });
    await expect(persons.getByRole("link", { name: "Mia", exact: true })).toHaveAttribute("aria-current", "page");
    await waitForAnimations(page);
  });
  await shoot(browser, clubHead, "verein-uebersicht", async (page) => {
    await page.goto("/uebersicht/verein/");
    await expect(page.getByRole("heading", { level: 1, name: "Verein · Übersicht" })).toBeVisible();
    await waitForAnimations(page);
  });
  // Ohne Vertretung, also ohne Reiter: die Seite selbst (die Reiter zeigt „meine-daten-reiter“)
  await shoot(browser, athlete, "meine-daten", async (page) => {
    await page.goto("/meine-daten/");
    await expect(page.getByRole("heading", { level: 1, name: "Meine Daten" })).toBeVisible();
  });
  await shoot(
    browser,
    parent,
    "meine-daten-einwilligungen",
    async (page) => {
      await page.goto(`/meine-daten/?person=${childId}`);
      await expect(page.getByRole("heading", { level: 2, name: "Einwilligungen" })).toBeVisible();
    },
    (page) => page.getByRole("region", { name: "Einwilligungen" }),
  );
  await shoot(browser, parent, "datenschutz-auskunft", async (page) => {
    await page.goto(`/auskunft/${childId}/`);
    await expect(page.getByRole("heading", { level: 1, name: `Auskunft für ${DEMO.child.name}` })).toBeVisible();
  });
  await shoot(browser, parent, "zugang", async (page) => {
    await page.goto("/zugang/anmeldung/");
    await expect(page.getByRole("heading", { level: 1, name: "Meine Anmeldung" })).toBeVisible();
  });

  const nextTraining = async (page: Page) => {
    await page.goto("/termine/");
    await page.goto(await hrefOf(page.getByRole("link", { name: "Lauftraining", exact: true })));
  };
  await shoot(browser, parent, "termine", async (page) => {
    await page.goto("/termine/");
    await expect(page.getByRole("heading", { level: 1, name: "Termine" })).toBeVisible();
  });
  await shoot(browser, athlete, "termin", async (page) => {
    await nextTraining(page);
    await expect(page.getByRole("heading", { level: 1, name: "Lauftraining" })).toBeVisible();
  });
  await shoot(browser, athlete, "termin-extern", async (page) => {
    await page.goto("/termine/");
    await page.goto(await hrefOf(page.getByRole("link", { name: "Kreismeisterschaft", exact: true })));
    await expect(page.getByRole("heading", { level: 1, name: "Kreismeisterschaft" })).toBeVisible();
    await expect(page.getByRole("link", { name: "SV Nachbarstadt" })).toBeVisible();
  });
  await shoot(browser, trainer, "tagesplan", async (page) => {
    await nextTraining(page);
    const day = await isoDate(page.getByRole("region", { name: "Termin", exact: true }));
    await page.goto(`/tagesplan/?tag=${day}`);
    await expect(page.getByRole("heading", { level: 1, name: "Tagesplan" })).toBeVisible();
  });
  await shoot(browser, trainer, "meine-abrechnung", async (page) => {
    await page.goto("/abrechnung/");
    await expect(page.getByRole("heading", { level: 1, name: "Meine Abrechnung" })).toBeVisible();
  });
  await shoot(browser, trainer, "meine-nachweise", async (page) => {
    await page.goto("/nachweise/");
    await expect(page.getByRole("heading", { level: 1, name: "Meine Nachweise" })).toBeVisible();
  });
  await shoot(browser, ADMIN_STATE, "vorlagen", async (page) => {
    await page.goto("/vorlagen/verein/");
    await expect(page.getByRole("heading", { level: 1 })).toContainText("Vorlagen");
  });
  await shoot(browser, head, "nachweise-pruefen", async (page) => {
    await page.goto("/nachweise/pruefen/");
    await expect(page.getByRole("heading", { level: 1, name: "Nachweise prüfen" })).toBeVisible();
  });
  await shoot(browser, head, "nachweise-uebersicht", async (page) => {
    await page.goto("/nachweise/uebersicht/");
    await expect(page.getByRole("heading", { level: 1 })).toContainText("Übersicht Nachweise");
    const persons = page.locator("details.collapse").first();
    await persons.locator("summary").click();
    await expect(persons).toHaveAttribute("open", "");
    await expect(persons.locator(".list-row").first()).toBeVisible();
    // Das Aufklappen ist animiert: erst danach steht die Liste im Bild
    await waitForAnimations(page);
  });
  // Vereinsvorlage der Demo-Daten.
  const consentCard = (page: Page) => page.getByRole("region", { name: "Fotos und Veröffentlichung", exact: true });
  const openConsentOverview = async (page: Page) => {
    await page.goto("/nachweise/uebersicht/verein/");
    await consentCard(page).locator("summary").first().click();
    await waitForAnimations(page);
  };
  // Zugeklappt: Zahlen und "Personen (N)" genügen, die Liste enthielte auch die Personen der anderen Specs.
  await shoot(
    browser,
    ADMIN_STATE,
    "einwilligungen-uebersicht",
    (page) => page.goto("/nachweise/uebersicht/verein/").then(() => expect(consentCard(page)).toBeVisible()),
    consentCard,
  );
  await shoot(browser, ADMIN_STATE, "einwilligung-papier", async (page) => {
    await openConsentOverview(page);
    // Karl Krüger hat in den Demo-Daten einen erfassten Zettel, der Verlauf ist also nicht leer.
    await page.goto(await hrefOf(consentCard(page).getByRole("link", { name: /Karl Krüger/ })));
    await expect(page.getByRole("heading", { level: 2, name: "Verlauf" })).toBeVisible();
  });
  await shoot(browser, head, "stundensaetze", async (page) => {
    await page.goto("/stundensaetze/");
    await expect(page.getByRole("heading", { level: 1 })).toContainText("Stundensätze");
  });
  // Neuester Monat der Demo-Daten mit eingereichten oder freigegebenen Abrechnungen.
  const reviewMonth = async (page: Page) => {
    await page.goto("/abrechnungen/");
    const month = page.getByRole("main").getByRole("listitem").filter({ hasText: /\d+ (eingereicht|freigegeben)/ });
    await page.goto(await hrefOf(month.first().getByRole("link").first()));
    await expect(page.getByRole("heading", { level: 1 })).toContainText("Prüfansicht");
  };
  await shoot(browser, head, "abrechnung-pruefen", reviewMonth);
  await shoot(browser, head, "abrechnung-detail", async (page) => {
    await reviewMonth(page);
    await page.goto(await hrefOf(page.getByRole("region", { name: "Abrechnungen" }).getByRole("link").first()));
    await expect(page.getByRole("heading", { level: 2, name: "Übersicht" })).toBeVisible();
  });
  await shoot(browser, ADMIN_STATE, "veranstaltung", async (page) => {
    await page.goto("/veranstaltungen/");
    await page.getByRole("link", { name: "Lauftraining", exact: true }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Lauftraining" })).toBeVisible();
  });
  await shoot(browser, parent, "kalender-abo", async (page) => {
    await page.goto("/termine/kalender/");
    await expect(page.getByRole("heading", { level: 1, name: "Kalender abonnieren" })).toBeVisible();
  });
  await shoot(
    browser,
    ADMIN_STATE,
    "anmeldelink",
    async (page) => {
      await page.goto(guestEventPath);
      await expect(page.getByRole("heading", { level: 2, name: "Anmeldelink für Gäste" })).toBeVisible();
    },
    (page) => page.getByRole("region", { name: "Anmeldelink für Gäste" }),
  );
  await shoot(browser, undefined, "gast-anmeldung", async (page) => {
    await page.goto(signupPath);
    await expect(page.getByRole("heading", { level: 1, name: "Als Gast anmelden" })).toBeVisible();
  });
  await shoot(browser, ADMIN_STATE, "ferien", async (page) => {
    await page.goto("/veranstalter/verein/ferien-und-feiertage/");
    await expect(page.getByRole("heading", { level: 1 })).toContainText("Ferien und Feiertage");
  });

  // Bereiche: geöffneter Umschalter, Verein mit Filter „Abteilung“, Abteilung mit ihren Abrechnungen.
  await shoot(browser, head, "bereiche-umschalter", async (page) => {
    await page.goto("/");
    // Seitenleiste und Kopfzeile haben je einen Umschalter, sichtbar ist der zur Breite passende
    await page.locator("details[data-area-switcher] > summary:visible").click();
    await expect(page.locator("details[data-area-switcher][open] .dropdown-content")).toBeVisible();
    await waitForAnimations(page);
  });
  await shoot(browser, ADMIN_STATE, "verein-personen-filter", async (page) => {
    await page.goto(`/personen/bereich/verein/?abteilung=${athletics}`);
    await expect(page.getByRole("heading", { level: 1 })).toContainText("Personen");
    await expect(page.getByLabel("Abteilung", { exact: true })).toHaveValue(String(athletics));
  });
  await shoot(browser, head, "abteilung-abrechnungen", async (page) => {
    await page.goto(`/abrechnungen/${athletics}/`);
    await expect(page.getByRole("heading", { level: 1 })).toContainText("Abrechnungen");
  });

  await shoot(browser, ADMIN_STATE, "personen-liste", async (page) => {
    await page.goto("/personen/");
    await expect(page.getByRole("heading", { level: 1, name: "Personen" })).toBeVisible();
  });
  await shoot(browser, ADMIN_STATE, "personen-loeschung", async (page) => {
    await page.goto("/personen/?loeschung=1");
    await expect(page.getByRole("link", { name: "Dorn, Doris" })).toBeVisible();
  });
  // Nur die Bestätigungsseite, gelöscht wird nichts.
  await shoot(browser, ADMIN_STATE, "person-loeschen", async (page) => {
    await page.goto(`${departedPath.replace(/\/?$/, "/")}loeschen/`);
    await expect(page.getByRole("heading", { level: 1, name: "Doris Dorn löschen" })).toBeVisible();
  });
  await shoot(browser, ADMIN_STATE, "person", async (page) => {
    await page.goto(childPath);
    await expect(page.getByRole("heading", { level: 1, name: DEMO.child.name })).toBeVisible();
  });
  await shoot(browser, ADMIN_STATE, "person-dublette", async (page) => {
    await page.goto("/personen/neu/");
    await page.getByLabel("Vorname").fill("Ben");
    await page.getByLabel("Nachname").fill("Becker");
    await page.getByLabel("Geburtsdatum").fill("2001-04-17");
    await page.getByRole("button", { name: "Anlegen" }).click();
    await expect(page.getByText("Diese Person gibt es schon (gleicher Name und gleiches Geburtsdatum).")).toBeVisible();
  });
  await shoot(browser, ADMIN_STATE, "import-zuordnung", async (page) => {
    await uploadPersonsCsv(page);
  });
  await shoot(browser, ADMIN_STATE, "abteilung-felder", async (page) => {
    await page.goto(`/abteilungen/${athletics}/felder/`);
    await expect(page.getByRole("heading", { level: 1 })).toContainText("Eigene Felder");
  });

  await shoot(browser, ADMIN_STATE, "verein-allgemein", async (page) => {
    await page.goto("/verein/");
    await expect(page.getByRole("heading", { level: 1, name: "Verein" })).toBeVisible();
  });
  await shoot(browser, ADMIN_STATE, "verein-mail", async (page) => {
    await page.goto("/verein/e-mail/");
    await expect(page.getByRole("heading", { level: 1, name: "Verein" })).toBeVisible();
  });
  await shoot(browser, ADMIN_STATE, "verein-schluessel", async (page) => {
    // Jeder Kontext beginnt mit der gespeicherten Anmeldung: Die Seite fragt deshalb jedes Mal nach dem Passwort.
    await gotoReauthenticated(page, "/verein/schluessel/");
    await expect(page.getByText("Datei im Datenverzeichnis", { exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Exportieren" })).toBeVisible();
  });
  await shoot(browser, ADMIN_STATE, "verein-erscheinungsbild", async (page) => {
    await page.goto("/verein/erscheinungsbild/");
    await expect(page.getByRole("heading", { name: "Farben" })).toBeVisible();
  });

  // Mitgliedschaft: Antragsformular ohne Anmeldung (ohne abzusenden), Anträge und Stammdaten aus den Demo-Daten
  const applicant = { firstName: "Nora", lastName: "Neumeier", email: "nora.neumeier@musterstadt.example" };
  const toMemberships = async (page: Page) => {
    await page.goto("/mitglied-werden/");
    await fillApplicant(page, applicant);
  };
  await shoot(browser, undefined, "mitglied-werden", async (page) => {
    await toMemberships(page);
    await page.getByRole("group", { name: "Verein", exact: true }).getByRole("radio").first().check();
  });
  await shoot(browser, undefined, "mitglied-werden-mandat", async (page) => {
    await toMemberships(page);
    await applyUntilMandate(page);
    await page.getByLabel("Kontoinhaber", { exact: true }).fill("Nora Neumeier");
    await page.getByLabel("IBAN", { exact: true }).fill(TEST_IBAN);
  });
  await shoot(browser, clubHead, "antrag-entscheiden", async (page) => {
    await page.goto("/verein/mitgliedschaft/");
    await page.goto(await hrefOf(page.getByRole("link", { name: "Hanna Hartmann", exact: true })));
    await expect(page.getByRole("heading", { level: 1, name: "Mitgliedsantrag Hanna Hartmann" })).toBeVisible();
  });
  await shoot(browser, athlete, "austritt-erklaeren", async (page) => {
    await page.goto("/mitgliedschaft/");
    await page.goto(await hrefOf(page.getByRole("link", { name: /^Austritt erklären\s?: Verein/ })));
    await expect(page.getByRole("region", { name: "Austritt aus dem Verein" })).toBeVisible();
  });
  await shoot(
    browser,
    athlete,
    "bankverbindung",
    async (page) => {
      await page.goto("/meine-daten/");
      await expect(page.getByRole("heading", { level: 2, name: "Bankverbindung" })).toBeVisible();
    },
    (page) => page.getByRole("region", { name: "Bankverbindung" }),
  );
  await shoot(browser, clubHead, "mitgliedschaft-tarife", async (page) => {
    await page.goto("/verein/mitgliedschaft/tarife/");
    await expect(page.getByRole("heading", { level: 2, name: "Vereinstarife" })).toBeVisible();
  });
  await shoot(browser, clubHead, "mitgliedschaft-kuendigungsregeln", async (page) => {
    await page.goto("/verein/mitgliedschaft/kuendigungsregeln/");
    await expect(page.getByRole("heading", { level: 2, name: "Kündigungsregeln des Vereins" })).toBeVisible();
  });
  await shoot(browser, clubHead, "mitgliedschaft-sepa", async (page) => {
    await page.goto("/verein/mitgliedschaft/sepa/");
    await expect(page.getByRole("heading", { level: 2, name: "SEPA-Mandat" })).toBeVisible();
  });

  // Shop: Demo-Runden „Winter“ (Verein, offen) und „Herbst“ (Leichtathletik, geschlossen)
  await shoot(browser, parent, "shop-bestellen", async (page) => {
    await page.goto("/shop/");
    await page.goto(await hrefOf(page.getByRole("link", { name: "Bestellung für Mia ändern" })));
    await expect(page.getByRole("heading", { level: 1, name: "Bestellrunde „Winter“" })).toBeVisible();
  });
  await shoot(browser, athlete, "shop-meine-bestellung", async (page) => {
    await page.goto("/shop/bestellungen/");
    const confirmed = page.getByRole("main").getByRole("listitem").filter({ hasText: "Sammelbestellung „Herbst“" });
    await page.goto(await hrefOf(confirmed.getByRole("link")));
    await expect(page.getByRole("region", { name: "Zahlungsinformationen" })).toBeVisible();
  });
  const autumn = async (page: Page) => {
    await page.goto(`/veranstalter/${athletics}/shop/bestellrunden/`);
    await page.goto(await hrefOf(page.getByRole("link", { name: "Herbst", exact: true })));
    await expect(page.getByRole("heading", { level: 1, name: /Bestellrunde „Herbst“/ })).toBeVisible();
  };
  await shoot(browser, head, "shop-runde", autumn);
  await shoot(browser, head, "shop-bestellung-verwalten", async (page) => {
    await autumn(page);
    await page.goto(await hrefOf(page.getByRole("link", { name: new RegExp(`^${DEMO.athlete.name} · `) })));
    await expect(page.getByRole("heading", { level: 2, name: "Betrag und Zahlungsinformationen" })).toBeVisible();
  });
  await shoot(browser, head, "shop-produkt", async (page) => {
    await page.goto(`/veranstalter/${athletics}/shop/`);
    await page.goto(await hrefOf(page.getByRole("link", { name: "T-Shirt", exact: true })));
    await expect(page.getByRole("heading", { level: 1, name: /Produkt „T-Shirt“/ })).toBeVisible();
  });
});
