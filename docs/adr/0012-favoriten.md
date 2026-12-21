# 0012 – Favoriten je Person

- Status: angenommen
- Datum: 2026-12-21

## Kontext

Mitglieder und Vertreter wollen Veranstaltungen im Blick behalten, auch wenn die Zielgruppe nicht passt.

## Entscheidung

- Ein **Favorit** (`EventFavorite`) gehört zu einer Person und einer Veranstaltung, nicht zum Benutzer.
- Stern und Favorit gibt es je Person nur, wenn die Person selbst den Termin sieht (Mitgliedschaft, Teilnahme oder
  Übungsleiter). So entstehen keine Favoriten fremder Abteilungen für Kinder.
- Wirkung: Termine stehen unter „Meine Termine“ und „Favoriten“, auch ohne passende Zielgruppe. „Anmeldung offen“ und
  die Erinnerung kommen, wenn die Person sich selbst anmelden darf.
- Wird die Veranstaltung für die Person unsichtbar, bleibt der Favorit wirkungslos.
- Kein Protokolleintrag: Es ist eine Vorliebe, keine Vereinsinformation.

## Konsequenzen

- ➕ Vertreter merken sich Veranstaltungen je Kind.
- ➖ Ein wirkungslos gewordener Favorit lässt sich in der Oberfläche nicht mehr entfernen, weil der Stern fehlt.

## Verworfene Alternativen

- **Favorit je Benutzer:** unterscheidet nicht zwischen den vertretenen Personen.
