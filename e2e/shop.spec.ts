import { expect, test } from "@playwright/test";
import {
  ADMIN_STATE,
  DEMO,
  departmentId,
  expectNoA11yViolationsInBothSchemes,
  localDateTime,
  signedIn,
} from "./helpers";

// Eigene Bestellrunde je Lauf: Die Demo-Runden („Herbst“, „Winter“) zeigen die Screenshots der Hilfe und bleiben, wie sie
// sind. Am Ende ist die Bestellung abgeschlossen, es bleibt nichts zu tun.
test("Sammelbestellung: bestellen, schließen, bestätigen, bezahlen und ausgeben", async ({ browser }) => {
  test.setTimeout(120_000);
  const admin = await browser.newContext({ storageState: ADMIN_STATE });
  const athletics = await departmentId(await admin.newPage(), "Leichtathletik");
  await admin.close();
  const name = `E2E ${Date.now()}`;
  const title = `Bestellrunde „${name}“`;
  const rounds = `/veranstalter/${athletics}/shop/bestellrunden/`;

  const head = await signedIn(browser, DEMO.athleticsHead);
  await head.page.goto(`${rounds}neu/`);
  await head.page.getByLabel("Name", { exact: true }).fill(name);
  await head.page.getByLabel("Frist").fill(localDateTime(7, "18:00"));
  await head.page.getByLabel("Trainingsanzug", { exact: true }).check();
  await head.page.getByRole("button", { name: "Anlegen", exact: true }).click();
  await head.page.getByRole("link", { name, exact: true }).click();
  await expect(head.page.getByRole("heading", { level: 1, name: title })).toBeVisible();
  const roundPath = new URL(head.page.url()).pathname;

  const member = await signedIn(browser, DEMO.athlete);
  await member.page.goto("/shop/");
  const block = member.page.locator("div.rounded-box").filter({ has: member.page.getByRole("heading", { name: title }) });
  await block.getByRole("link", { name: "Für dich bestellen" }).click();
  const row = member.page.getByRole("group", { name: "Trainingsanzug, Zeile 1" });
  // Auswahl: „–“, 152, 164, S, M, L
  await row.getByRole("combobox").selectOption({ index: 4 });
  await row.getByRole("spinbutton").fill("1");
  await member.page.getByRole("button", { name: "Bestellen", exact: true }).click();
  const heading = member.page.getByRole("heading", { level: 1, name: /^Bestellung \d{4}-\d+$/ });
  await expect(heading).toBeVisible();
  const number = (await heading.innerText()).replace("Bestellung", "").trim();
  const orderPath = new URL(member.page.url()).pathname;
  await expect(member.page.getByText("vorläufig", { exact: true })).toBeVisible();
  await expect(
    member.page.getByText(
      "Preise und Versandkosten können sich ändern. Den endgültigen Betrag bestätigt die Leitung nach der Bestellung.",
    ),
  ).toBeVisible();
  await expectNoA11yViolationsInBothSchemes(member.page);

  await head.page.goto(roundPath);
  await head.page.getByRole("button", { name: "Runde schließen" }).click();
  await expect(head.page.getByRole("heading", { level: 2, name: "Alle unverändert bestätigen" })).toBeVisible();
  await expect(head.page.getByLabel("Zahlungsinformationen")).toHaveValue(/IBAN/);
  await expectNoA11yViolationsInBothSchemes(head.page);
  await head.page.getByRole("button", { name: "Beträge bestätigen" }).click();
  await expect(head.page.getByText("1 Betrag bestätigt.")).toBeVisible();

  await member.page.goto(orderPath);
  await expect(member.page.getByText("zu bezahlen", { exact: true })).toBeVisible();
  await expect(member.page.getByRole("region", { name: "Zahlungsinformationen" })).toContainText("IBAN");
  await expectNoA11yViolationsInBothSchemes(member.page);

  // Haken in der Liste der Runde; jeder lädt die Seite neu
  const tick = async (label: string, partner = "") => {
    const suffix = partner ? ` ?, ${partner}` : "";
    const button = head.page.getByRole("button", { name: new RegExp(`^${label} ?, Bestellung ${number}${suffix}`) });
    await button.click();
    await expect(button).toHaveAttribute("aria-pressed", "true");
  };
  await tick("bezahlt");
  await tick("beim Partner-Shop bestellt", "Sporthaus Beispiel");
  await tick("geliefert", "Sporthaus Beispiel");
  await tick("ausgegeben", "Sporthaus Beispiel");
  await expectNoA11yViolationsInBothSchemes(head.page);

  await member.page.goto(orderPath);
  await expect(member.page.getByText("ausgegeben", { exact: true })).toBeVisible();

  await member.context.close();
  await head.context.close();
});
