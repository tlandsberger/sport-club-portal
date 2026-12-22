import { expect, test } from "@playwright/test";
import { DEMO, hrefOf, isoDate, signedIn } from "./helpers";

// Ulf ist im „Lauftraining“ fest eingeteilt. Die Demo-Daten haben zwei vergangene Termine: einer mit bestätigten
// Stunden, einer noch offen.

test("Übungsleiter trägt sich ein und überträgt die Funktion", async ({ browser }) => {
  const { context, page } = await signedIn(browser, DEMO.athleticsTrainer);
  await page.goto("/termine/");
  await page.getByRole("link", { name: "Vereinsfest", exact: true }).click();
  await page.getByRole("button", { name: "Mich als Betreuer eintragen" }).click();
  await expect(page.getByText(`${DEMO.athleticsTrainer.name} ist als Betreuer eingetragen.`)).toBeVisible();

  await page.getByRole("link", { name: `Funktion von ${DEMO.athleticsTrainer.name} übertragen` }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Funktion übertragen" })).toBeVisible();
  await page.getByRole("combobox", { name: "An", exact: true }).selectOption({ label: DEMO.turnenTrainer.name });
  await page.getByRole("button", { name: "Übertragen", exact: true }).click();
  await expect(page.getByText(`Funktion Betreuer an ${DEMO.turnenTrainer.name} übertragen.`)).toBeVisible();
  const section = page.getByRole("region", { name: "Übungsleiter" });
  await expect(section.getByRole("listitem").filter({ hasText: DEMO.turnenTrainer.name })).toContainText("Betreuer");
  await context.close();
});

test("Übungsleiter bestätigt Stunden und sieht sie unter „Meine Abrechnung“", async ({ browser }) => {
  const { context, page } = await signedIn(browser, DEMO.athleticsTrainer);
  // Der alte Pfad „Meine Stunden“ leitet weiter.
  await page.goto("/stunden/");
  await expect(page).toHaveURL(/\/abrechnung\/$/);
  await expect(page.getByRole("heading", { level: 1, name: "Meine Abrechnung" })).toBeVisible();
  const open = page.getByRole("region", { name: "Noch bestätigen" });
  const day = await isoDate(open.getByRole("listitem"));
  await open.getByRole("button", { name: "Bestätigen", exact: true }).click();
  await expect(page.getByText("Stunden bestätigt.", { exact: true })).toBeVisible();
  await expect(open.getByText("Keine offenen Bestätigungen.")).toBeVisible();

  // Der Monat des Termins: Einsätze aufklappen, der bestätigte Termin steht mit 1:30 Std. darin.
  const [year, month, date] = day.split("-");
  const shown = `${date}.${month}.${year}`;
  const card = page.getByRole("region").filter({ has: page.getByText(shown) }).last();
  await card.getByText(/^Einsätze \(\d+\)$/).click();
  await expect(card.getByRole("listitem").filter({ hasText: shown })).toContainText("1:30 Std.");
  await expect(card.getByRole("rowheader", { name: "Summe" })).toBeVisible();
  await context.close();
});

test("Tagesplan zeigt die Termine eines Tages", async ({ browser }) => {
  const { context, page } = await signedIn(browser, DEMO.athleticsTrainer);
  await page.goto("/termine/");
  await page.goto(await hrefOf(page.getByRole("link", { name: "Vereinsfest", exact: true })));
  const day = await isoDate(page.getByRole("region", { name: "Termin", exact: true }));
  await page.goto(`/tagesplan/?tag=${day}`);
  await expect(page.getByRole("heading", { level: 1, name: "Tagesplan" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 3, name: /15:00–18:00 Vereinsfest/ })).toBeVisible();
  await context.close();
});
