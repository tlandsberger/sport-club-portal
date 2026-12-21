# 0006 – Eigene Freigabe an der Rolle

- Status: angenommen
- Datum: 2026-12-21

## Kontext

Spätere Etappen führen Abrechnungen (Etappe 3) sowie Erklärungen und Nachweise (Etappe 4) ein, die jemand freigibt.
Grundsätzlich soll niemand die eigene Sache freigeben. In einer kleinen Abteilung gibt es aber manchmal nur einen
Abteilungsleiter, der selbst Übungsleiter ist. Wäre die Freigabe der eigenen Sache nie möglich, bliebe sie liegen. Würde
sie immer gelten, gäbe es keine Kontrolle. Administratoren sollen keine Freigaben erteilen, auch nicht über die
technische Verwaltung.

Die Rechteprüfung gehört in Etappe 1 zum Fundament, damit die Freigabe-Services der späteren Etappen sie nur noch
aufrufen.

## Entscheidung

- **Freigeben dürfen** Vereinsleiter und die Abteilungsleiter der Abteilung. **Administratoren nie** (`rights.can_approve`
  prüft die Leiterrolle und nicht, wer im Django-Admin angemeldet ist). Der Vereinsleiter darf auch für inaktive
  Abteilungen freigeben.
- **Die eigene Sache** (die Person selbst oder einer ihrer Vertreter, `rights.is_self_approval`) gibt grundsätzlich
  niemand frei. Freigeben kann dann ein anderer Abteilungsleiter oder ein Vereinsleiter.
- **Ausnahme an der Rolle Abteilungsleiter:** `RoleAssignment.allows_self_approval` ist je Person und Abteilung eine
  Einstellung „Darf eigene Abrechnungen und Nachweise freigeben“, standardmäßig aus. Gesetzt wird sie von dem, der die
  Rolle vergibt (Formular „Rolle vergeben“); die Datenbank erlaubt sie nur bei der Rolle Abteilungsleiter. Ist sie an,
  sind eigene Freigaben in dieser Abteilung möglich.
- **Vereinsleiter haben diese Einstellung nicht.** Bei Vereinsveranstaltungen (ohne Abteilung) ist eine eigene Freigabe
  nie möglich; eine andere Vereinsleitung gibt frei.
- **Protokoll:** Die eigene Freigabe erhält einen Protokollvermerk „eigene Freigabe“ (auch im PDF, Etappe 3). Das
  Vier-Augen-Prinzip einer Nachweis-Vorlage (Etappe 4) bleibt unberührt und verlangt dann trotzdem eine zweite Person.
- **Warnung bei Lücken:** Unter „Verein“ und im Erscheinungsbild einer Abteilung zeigt das Portal eine Warnung
  („In der Abteilung … kann nicht jede Abrechnung freigegeben werden“), wenn es keinen Vereinsleiter gibt und eine
  Abteilung keinen Abteilungsleiter hat oder genau einen, der eigene Freigaben nicht darf (`club.services.approval_gaps`).

## Konsequenzen

- ➕ Die Kontrolle bleibt der Normalfall, die Ausnahme ist sichtbar, bewusst gesetzt und im Protokoll nachzulesen.
- ➕ Einpersonen-Abteilungen können arbeiten, ohne dass jemand Rechte über den Admin „hineinklickt“.
- ➕ Die Freigabe-Services der Etappen 3 und 4 rufen `can_approve` auf, statt eigene Regeln zu bauen.
- ➖ Die Einstellung hängt an einer Rolle; entzieht jemand die Rolle und vergibt sie neu, beginnt sie mit „aus“.
- ➖ Die Freigabe selbst, der Protokollvermerk und die Anzeige im PDF entstehen erst in den Etappen 3 und 4; Etappe 1 liefert
  die Regel, die Einstellung und die Warnung.

## Verworfene Alternativen

- **Administratoren dürfen freigeben:** Verwaltung und Kontrolle fielen zusammen; die technische Verwaltung ginge als
  Hintertür.
- **Eigene Freigabe nie erlauben:** Eine Abteilung mit einem Leiter könnte eigene Abrechnungen nie abschließen.
- **Eigene Freigabe als Einstellung der Abteilung oder des Vereins:** Sie würde für alle Leiter gelten, auch für die, die
  sie nicht brauchen. An der Rolle gilt sie je Person.
- **Einstellung für Vereinsleiter:** Ein anderer Vereinsleiter kann freigeben; ohne einen zweiten Vereinsleiter bleibt die
  Warnung sichtbar, die Lücke wird nicht verdeckt.
