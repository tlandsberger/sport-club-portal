import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Browser, type BrowserContext, type BrowserContextOptions, type Locator, type Page } from "@playwright/test";
import { readdirSync, readFileSync, statSync } from "node:fs";

export const MAIL_DIR = process.env.MAIL_DIR ?? "data/mails";
export const ADMIN = { email: "admin@test.local", password: "Sicher-Admin-123" };
export const ADMIN_STATE = "test-results/.auth/admin.json";

/**
 * Benutzer aus den Demo-Daten (`manage.py seed_demo --force`, siehe e2e/README.md): TSV Musterstadt mit den Abteilungen
 * Leichtathletik und Turnen. Alle melden sich mit demselben Passwort an.
 */
export const DEMO_PASSWORD = "Demo-Passwort-123";
export const DEMO = {
  clubHead: { name: "Vera Vogt", email: "vera.vogt@musterstadt.example" }, // Vereinsleiterin
  clubAdmin: { name: "Achim Albers", email: "achim.albers@musterstadt.example" }, // Vereinsadministrator
  athleticsHead: { name: "Lena Lorenz", email: "lena.lorenz@musterstadt.example" }, // Abteilungsleiterin Leichtathletik
  athleticsAdmin: { name: "Anja Arndt", email: "anja.arndt@musterstadt.example" }, // Abteilungsadministratorin und Übungsleiterin Leichtathletik
  athleticsTrainer: { name: "Ulf Ufer", email: "ulf.ufer@musterstadt.example" }, // Übungsleiter Leichtathletik
  athlete: { name: "Ben Becker", email: "ben.becker@musterstadt.example" }, // Abteilungsmitglied Leichtathletik
  turnenHead: { name: "Tom Tiedemann", email: "tom.tiedemann@musterstadt.example" }, // Abteilungsleiter Turnen
  turnenAdmin: { name: "Tina Thiel", email: "tina.thiel@musterstadt.example" }, // Abteilungsadministratorin Turnen
  turnenTrainer: { name: "Paula Peters", email: "paula.peters@musterstadt.example" }, // Übungsleiterin Turnen
  parent: { name: "Petra Meyer", email: "petra.meyer@musterstadt.example" }, // Vertreterin von Mia und Emil, kein Mitglied
  child: { name: "Mia Meyer" }, // minderjährig, Turnen, ohne Benutzer
  member: { name: "Karl Krüger", email: "karl.krueger@musterstadt.example" }, // Vereinsmitglied ohne Abteilung und Benutzer
} as const;

/** Gäste aus den Demo-Daten: „Schnupperturnen“ (Turnen, „Gäste willkommen“) mit öffentlichem Anhang und einem Gast. */
export const GUESTS = {
  event: "Schnupperturnen",
  attachment: "Infos zum Schnupperturnen",
  guest: { name: "Jonas Jung", email: "jonas.jung@gast.example" },
} as const;

/** Alle Mails (Dateien des filebased-Backends) an eine Adresse, die neueste zuerst. */
export function mailsTo(email: string): string[] {
  // Neueste zuerst nach Änderungszeit: Dateinamen enthalten nur Sekunden, zwei Mails derselben Sekunde stünden sonst zufällig
  const modified = (file: string) => statSync(`${MAIL_DIR}/${file}`, { bigint: true }).mtimeNs;
  const files = readdirSync(MAIL_DIR).sort((a, b) => (modified(a) < modified(b) ? 1 : modified(a) > modified(b) ? -1 : 0));
  return files.flatMap((file) =>
    readFileSync(`${MAIL_DIR}/${file}`, "utf8")
      .split(/^-{70,}$/m)
      .reverse()
      .filter((m) => new RegExp(`^To: ${email}$`, "mi").test(m))
      .map((m) => m.replace(/=\r?\n/g, "").replace(/=([0-9A-F]{2})/g, (_, h) => String.fromCharCode(parseInt(h, 16)))),
  );
}

/** Neueste Mail an eine Adresse. */
export function lastMailTo(email: string): string {
  const [hit] = mailsTo(email);
  if (!hit) throw new Error(`Keine Mail an ${email} gefunden`);
  return hit;
}

export function invitationLink(email: string): string {
  // Nicht nur die neueste Mail: z. B. folgt beim Annehmen eines Mitgliedsantrags noch das Ergebnis
  const match = mailsTo(email).join("\n").match(/https?:\/\/\S+\/einladung\/[\w-]+\//);
  if (!match) throw new Error("Kein Einladungslink in einer Mail");
  return new URL(match[0]).pathname;
}

/** Pfad der Gast-Seite aus der neuesten Mail an den Gast (der Schlüssel steht nur dort). */
export function guestPagePath(email: string): string {
  const match = lastMailTo(email).match(/https?:\/\/\S+\/gast\/[\w-]+\//);
  if (!match) throw new Error("Kein Link zur Gast-Seite in der Mail");
  return new URL(match[0]).pathname;
}

/** Pfad des Anmeldelinks für Gäste, wie ihn die Leitung auf der Veranstaltung sieht (Abteilungsleiter Turnen). */
export async function guestSignupPath(browser: Browser): Promise<string> {
  const { context, page } = await signedIn(browser, DEMO.turnenHead);
  await page.goto("/veranstaltungen/");
  await page.getByRole("link", { name: GUESTS.event, exact: true }).click();
  const link = await page.getByLabel("Anmeldelink", { exact: true }).inputValue();
  await context.close();
  return new URL(link).pathname;
}

/** Öffentliches Anmeldeformular ausfüllen und absenden (ohne Anmeldung im Portal). */
export async function signUpAsGuest(page: Page, path: string, guest: { firstName: string; lastName: string; email: string }) {
  await page.goto(path);
  await page.locator('input[name="occurrences"]').first().check();
  await page.getByLabel("Vorname").fill(guest.firstName);
  await page.getByLabel("Nachname").fill(guest.lastName);
  await page.getByLabel("Geburtsdatum").fill("2012-03-04");
  await page.getByLabel("E-Mail", { exact: true }).fill(guest.email);
  await page.getByLabel("Heimatverein").fill("SV Nachbarstadt");
  await page.getByLabel("Ich habe den Datenschutzhinweis gelesen und bin einverstanden.").check();
  await page.getByRole("button", { name: "Anmelden", exact: true }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Fast geschafft" })).toBeVisible();
}

export function loginCode(email: string): string {
  const match = lastMailTo(email).match(/^\s*([A-Z0-9]{4}-[A-Z0-9]{4})\s*$/m);
  if (!match) throw new Error("Kein Anmeldecode in der Mail");
  return match[1];
}

/** Virtueller Passkey (Plattform-Authenticator) für den Browser-Kontext. */
export async function addVirtualAuthenticator(context: BrowserContext, page: Page) {
  const cdp = await context.newCDPSession(page);
  await cdp.send("WebAuthn.enable");
  await cdp.send("WebAuthn.addVirtualAuthenticator", {
    options: { protocol: "ctap2", transport: "internal", hasResidentKey: true, hasUserVerification: true, isUserVerified: true },
  });
}

export async function loginWithPassword(page: Page, email: string, password: string) {
  for (let attempt = 1; ; attempt++) {
    await page.goto("/anmeldung/login/");
    await page.getByLabel("E-Mail-Adresse").fill(email);
    await page.getByLabel("Passwort", { exact: true }).fill(password);
    const response = page.waitForResponse(
      (r) => r.request().method() === "POST" && new URL(r.url()).pathname === "/anmeldung/login/",
    );
    await page.getByRole("button", { name: "Mit Passwort anmelden" }).click();
    if ((await response).status() !== 429 || attempt > 1) break;
    // Alle Tests kommen von einer IP, allauth erlaubt 30 Anmeldungen je Minute: Fenster abwarten, einmal neu versuchen
    test.setTimeout(test.info().timeout + 61_000);
    await page.waitForTimeout(61_000);
  }
  await expect(page).not.toHaveURL(/\/anmeldung\//);
}

/** Seite hinter „Erneut anmelden“ (allauth, z. B. „Verein“ → „Schlüssel“): Passwort noch einmal eingeben, danach
 * führt allauth zurück zur Seite. Ohne Abfrage (Anmeldung noch frisch) bleibt es bei der Seite. */
export async function gotoReauthenticated(page: Page, path: string, password: string = ADMIN.password) {
  await page.goto(path);
  if (new URL(page.url()).pathname.startsWith("/anmeldung/reauthenticate/")) {
    await page.locator('input[name="password"]').fill(password);
    await page.getByRole("button", { name: "Bestätigen" }).click();
  }
  await expect(page).toHaveURL(new RegExp(`${path}$`));
}

export async function logout(page: Page) {
  // Abmelden ist die Hauptaktion auf „Meine Anmeldung“
  await page.goto("/zugang/anmeldung/");
  await page.getByRole("button", { name: "Abmelden", exact: true }).click();
  await expect(page.getByRole("button", { name: "Mit Passkey anmelden" })).toBeVisible();
  // Erst wenn alle Skripte geladen sind, hängt der Passkey-Button an der Anmeldung per WebAuthn
  await page.waitForLoadState("networkidle");
}

export async function setPassword(page: Page, password: string) {
  await page.goto("/anmeldung/password/set/");
  await page.getByLabel("Passwort", { exact: true }).fill(password);
  await page.getByLabel("Passwort (Wiederholung)").fill(password);
  await page.getByRole("button", { name: "Passwort setzen" }).click();
}

/**
 * Wartet, bis eingeblendete Dialoge, Menüs und aufgeklappte Abschnitte fertig animiert sind. Endlose und an das
 * Scrollen gebundene Animationen (DaisyUI) laufen immer und zählen nicht – auf deren `finished` zu warten, hinge ewig.
 */
export async function waitForAnimations(page: Page) {
  await page.waitForFunction(() =>
    document
      .getAnimations()
      .every(
        (a) =>
          a.playState !== "running" ||
          !(a.timeline instanceof DocumentTimeline) ||
          a.effect?.getTiming().iterations === Infinity,
      ),
  );
}

export async function expectNoA11yViolations(page: Page) {
  // Erst nach den Animationen – sonst misst axe halbtransparenten Text.
  await waitForAnimations(page);
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
  expect(results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target).join(", ")}`)).toEqual([]);
}

/**
 * axe im hellen und im dunklen Design auf derselben Seite, ohne sie neu zu laden (z. B. Antwort auf ein POST oder
 * ein Link, der nur einmal gilt). app.js folgt dem Wechsel von prefers-color-scheme, solange niemand umgeschaltet hat.
 */
export async function expectNoA11yViolationsInBothSchemes(page: Page) {
  for (const colorScheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme });
    await expect(page.locator("html")).toHaveAttribute("data-theme", `portal-${colorScheme}`);
    await expectNoA11yViolations(page);
  }
  await page.emulateMedia({ colorScheme: "light" });
}

/** Pfad der Detailseite einer Person (Suche in der Personenliste, die der Benutzer sieht). */
export async function personPath(page: Page, name: string): Promise<string> {
  await page.goto(`/personen/?q=${encodeURIComponent(name.split(" ")[0])}`);
  const [first, last] = name.split(" ");
  const href = await page.getByRole("link", { name: `${last}, ${first}`, exact: true }).getAttribute("href");
  if (!href) throw new Error(`Person ${name} nicht gefunden`);
  // Ohne Herkunft (``?bereich=``): Pfade wie „/personen/<id>/bearbeiten/“ lassen sich daran anhängen
  return href.split("?")[0];
}

/** Primärschlüssel einer Abteilung (aus dem Abteilungsfilter der Personenliste). */
export async function departmentId(page: Page, name: string): Promise<string> {
  await page.goto("/personen/");
  const value = await page.locator("#abteilung option", { hasText: name }).getAttribute("value");
  if (!value) throw new Error(`Abteilung ${name} nicht gefunden`);
  return value;
}

/** Lädt die CSV-Datei hoch und landet auf der Zuordnung der Spalten (Schritt 2). */
export async function uploadPersonsCsv(page: Page) {
  await page.goto("/personen/import/");
  // Ein abgebrochener Lauf kann einen halben Import in der Sitzung hinterlassen: dann erst neu beginnen
  if (!(await page.getByText("Schritt 1 von 3").isVisible())) {
    await page.getByRole("button", { name: "Abbrechen" }).click();
    await expect(page.getByText("Schritt 1 von 3")).toBeVisible();
  }
  await page.getByLabel("CSV-Datei (höchstens 2 MB)").setInputFiles("e2e/fixtures/personen.csv");
  await page.getByRole("button", { name: "Hochladen" }).click();
  await expect(page.getByText("Schritt 2 von 3")).toBeVisible();
}

/** Farbe (computed style) eines Elements, z. B. der Hintergrund eines Buttons. */
export async function cssColor(locator: Locator, property = "background-color"): Promise<string> {
  return locator.evaluate((element, name) => getComputedStyle(element).getPropertyValue(name), property);
}

/** Hex-Farbe (#rrggbb) als rgb(r, g, b), wie sie der Browser bei computed styles liefert. */
export function rgb(hex: string): string {
  const value = parseInt(hex.slice(1), 16);
  return `rgb(${(value >> 16) & 255}, ${(value >> 8) & 255}, ${value & 255})`;
}

/** Datum in n Tagen für Felder vom Typ datetime-local, z. B. „2026-11-25T10:00“. */
export function localDateTime(days: number, time: string): string {
  const day = new Date(Date.now() + days * 86_400_000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${day.getFullYear()}-${pad(day.getMonth() + 1)}-${pad(day.getDate())}T${time}`;
}

/** Headless-Chromium meldet Benachrichtigungen immer als „denied“. Für Tests wie ein frischer Browser: „default“. */
export async function freshNotificationPermission(context: BrowserContext) {
  await context.addInitScript(() => {
    Object.defineProperty(Notification, "permission", { get: () => "default" });
  });
}

/**
 * Wartet, bis push-notifications.js den Zustand aller Elemente mit data-push-notification geprüft hat (Attribut
 * data-push-notification-ready); sonst erscheint z. B. „Push-Benachrichtigungen auf diesem Gerät einschalten“ je nach
 * Zeitpunkt. Seiten ohne solche Elemente kehren sofort zurück.
 */
export async function pushNotificationsReady(page: Page) {
  await page.waitForFunction(
    () => document.querySelector("[data-push-notification]:not([data-push-notification-ready])") === null,
  );
}

/** Aktion aus dem Menü „Weitere Aktionen“ (⋯) im Seitenkopf wählen (layouts/page.html). */
export async function openMoreActions(page: Page) {
  await page.getByLabel("Weitere Aktionen", { exact: true }).click();
  // Das Menü blendet kurz ein; erst danach stimmen Sichtbarkeit und Kontrast (axe)
  await page.waitForFunction(() => {
    const menu = document.querySelector("details.dropdown[open] .dropdown-content");
    return menu !== null && getComputedStyle(menu).opacity === "1";
  });
}

export async function moreAction(page: Page, role: "link" | "button", name: string) {
  await openMoreActions(page);
  await page.locator("details.dropdown[open] .dropdown-content").getByRole(role, { name, exact: true }).click();
}

/** Neuer Browser-Kontext, angemeldet als Demo-Benutzer. Den Kontext danach schließen. */
export async function signedIn(browser: Browser, user: { email: string }, options: BrowserContextOptions = {}) {
  const context = await browser.newContext(options);
  const page = await context.newPage();
  await loginWithPassword(page, user.email, DEMO_PASSWORD);
  return { context, page };
}

/** Ziel eines Links (auch in geschlossenen Menüs). */
export async function hrefOf(locator: Locator): Promise<string> {
  const href = await locator.first().getAttribute("href");
  if (!href) throw new Error("Link ohne Ziel");
  return href;
}

/** Erstes Datum (TT.MM.JJJJ) im Text eines Elements als JJJJ-MM-TT, z. B. für „?tag=“. */
export async function isoDate(locator: Locator): Promise<string> {
  const found = (await locator.first().innerText()).match(/(\d{2})\.(\d{2})\.(\d{4})/);
  if (!found) throw new Error("Kein Datum gefunden");
  return `${found[3]}-${found[2]}-${found[1]}`;
}

/** Testwert mit gültiger Prüfziffer für die Formulare der Mitgliedschaft. */
export const TEST_IBAN = "DE89 3704 0044 0532 0130 00";

/** Antragsformular „Mitglied werden“: Schritt „Person“ (volljährig) ausfüllen, danach steht „Mitgliedschaften“ da. */
export async function fillApplicant(page: Page, person: { firstName: string; lastName: string; email: string }) {
  const applicant = page.getByRole("group", { name: "Angaben zur Person, die Mitglied werden möchte" });
  await applicant.getByLabel("Vorname", { exact: true }).fill(person.firstName);
  await applicant.getByLabel("Nachname", { exact: true }).fill(person.lastName);
  await applicant.getByLabel("Geburtsdatum", { exact: true }).fill("1990-05-17");
  await applicant.getByLabel("Straße und Hausnummer", { exact: true }).fill("Musterweg 3");
  await applicant.getByLabel("Postleitzahl", { exact: true }).fill("12345");
  await applicant.getByLabel("Ort", { exact: true }).fill("Musterstadt");
  await applicant.getByLabel("E-Mail", { exact: true }).fill(person.email);
  await page.getByRole("button", { name: "Weiter" }).click();
  await expect(page.getByRole("heading", { level: 2, name: "Mitgliedschaften" })).toBeVisible();
}

/** Antragsformular: Vereinstarif wählen, in alle Einwilligungen einwilligen; danach steht „SEPA-Mandat“ da. */
export async function applyUntilMandate(page: Page) {
  await page.getByRole("group", { name: "Verein", exact: true }).getByRole("radio").first().check();
  await page.getByRole("button", { name: "Weiter" }).click();
  await expect(page.getByRole("heading", { level: 2, name: "Einwilligungen" })).toBeVisible();
  for (const radio of await page.getByLabel("Ich willige ein", { exact: true }).all()) await radio.check();
  await page.getByRole("button", { name: "Weiter" }).click();
  await expect(page.getByRole("heading", { level: 2, name: "SEPA-Mandat", exact: true })).toBeVisible();
}

/** Antragsformular: SEPA-Mandat ausfüllen; danach steht die „Zusammenfassung“ da. */
export async function fillMandate(page: Page, holder: string) {
  await page.getByLabel("Kontoinhaber", { exact: true }).fill(holder);
  await page.getByLabel("IBAN", { exact: true }).fill(TEST_IBAN);
  await page.getByLabel("Ich erteile das SEPA-Mandat mit dem oben stehenden Text.").check();
  await page.getByRole("button", { name: "Weiter" }).click();
  await expect(page.getByRole("heading", { level: 2, name: "Zusammenfassung" })).toBeVisible();
}

/** Antragsformular absenden und den Pfad zum Bestätigen aus der Mail holen. */
export async function submitApplication(page: Page, email: string): Promise<string> {
  await page.getByRole("checkbox", { name: /^Ich habe die Kündigungsregeln und die Datenschutzerklärung gelesen/ }).check();
  await page.getByRole("button", { name: "Antrag absenden" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Bitte bestätige deinen Antrag" })).toBeVisible();
  const match = lastMailTo(email).match(/https?:\/\/\S+\/mitglied-werden\/bestaetigen\/[\w-]+\//);
  if (!match) throw new Error("Kein Link zum Bestätigen in der Mail");
  return new URL(match[0]).pathname;
}
