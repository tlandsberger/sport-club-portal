# 0004 – Rechte mit Abteilungsbezug

- Status: angenommen
- Datum: 2026-12-21

## Kontext

Grobe Rollen und einzelne Funktionen je Fachbereich reichen nicht. Im Verein hängt jedes Recht
an einem Bezug: Ein Abteilungsleiter darf nur in seiner Abteilung etwas, der Verein in allen. Dazu kommen Rechte an der
einzelnen Person: Eltern sehen ihre Kinder, Abteilungen sehen nur ihre Personen. Zwei Gefahren sind real: Ein Benutzer
kann sich selbst hochstufen, und eine Abteilung kann über Einladung oder Änderung der E-Mail-Adresse den Zugang einer
Person übernehmen, die auch anderswo Rechte hat.

## Entscheidung

### Ein Modul, geprüft auf dem Server

- Alle Rechte stehen als Funktionen in `portal/people/rights.py` und beantworten die Frage mit Bezug (Verein oder
  Abteilung X). Views und Services rufen sie auf (`rights_required` bzw. direkt), Templates spiegeln das Ergebnis nur.
- **Objekte außerhalb der Sicht** (`visible_persons`) ergeben 404, **sichtbare Objekte ohne Änderungsrecht** 403.
- Inaktive oder anonyme Benutzer haben keine Rechte.
- **Vereinsrollen umfassen die Abteilungsrollen:** Ein Vereinsleiter leitet jede aktive Abteilung, ein
  Vereinsadministrator administriert jede aktive Abteilung. Beide sehen alle Personen. Abteilungsrollen in inaktiven
  Abteilungen berechtigen zu nichts.

### Was wer darf

| | Personen anlegen, Rumpfdaten, Mitgliedschaften, CSV-Import | Einladen, Rollen und Vertreter der Abteilung, Werte eigener Felder | Eigene Felder und Erscheinungsbild der Abteilung | Abteilungen anlegen, Verein „Allgemein“ ansehen | Erscheinungsbild und Piktogramme des Vereins, technische Verwaltung |
|---|---|---|---|---|---|
| Abteilungsleiter | – | ✔ eigene Abteilungen | – | – | – |
| Abteilungsadministrator | – | ✔ eigene Abteilungen | ✔ eigene Abteilungen | – | – |
| Vereinsleiter | ✔ | ✔ | – | ✔ | – |
| Vereinsadministrator | ✔ | ✔ | ✔ alle | ✔ | ✔ |

- Der Vereinsadministrator ändert zusätzlich die Vereinseinstellungen unter „Allgemein“; der Vereinsleiter sieht sie nur.
- **Rumpfdaten und Mitgliedschaften** (Eintritt, Austritt, Mitgliedsnummer, Abteilungszeiträume) ändert nur der Verein.
  Kontaktdaten ändern außerdem die Person selbst und ihre Vertreter.
- **Personen der Abteilung** sind aktive Abteilungsmitglieder, Rolleninhaber der Abteilung und die Vertreter der aktiven
  Mitglieder. Abteilungsleiter und -administratoren sehen nur diese. Gäste kommen mit Etappe 2 dazu.

### Zugang und Rollen schützen

- **Zugang einer Person verwalten** (`can_manage_access`; Einladen, Link, Wiedereinladen, Deaktivieren, E-Mail-Adresse
  ändern): Der Verein darf es bei allen sichtbaren Personen, die Abteilung nur im Bereich unten. Zugänge von
  Vereinsleitern verwaltet nur der Verein, die von Vereinsadministratoren nur ein Vereinsadministrator. Eine unsichtbare
  Person ergibt 404.
- **Abteilung nur für Personen ganz in ihrem Bereich** (`is_within_scope`): Die Person muss zu einer verwalteten Abteilung
  gehören und darf keinen Bezug außerhalb haben. Das heißt: keine Rolle ohne Abteilung (Verein, Übungsleiter des
  Vereins), keine Rolle in einer anderen Abteilung (auch einer inaktiven), keine Person einer anderen aktiven Abteilung
  und kein Vertreter einer Person außerhalb. Sonst übernähme eine Abteilung den Zugang einer Person mit Rechten anderswo.
  In Randfällen muss die Abteilung den Verein bitten.
- **Die Einladung (`people:invite`) prüft ebenfalls `can_manage_access`**, damit der Schutz der Vereinsrollen überall
  gleich gilt.
- **Wirksam bei Annahme:** Beim Annehmen einer Einladung und beim Bestätigen einer E-Mail-Änderung prüft das Portal
  `can_manage_access(Ersteller, Person)` erneut, wenn der Ersteller eine andere Person ist als der Eingeladene und nicht
  fehlt. Fällt die Berechtigung in der Zwischenzeit weg, ist die Einladung bzw. Änderung ungültig. So bleibt kein offenes
  Fenster für eine Übernahme.
- **Rollen vergeben** (`assignable_roles`, `can_remove_role`): Der Verein vergibt Vereinsleiter, Übungsleiter des Vereins
  und die Abteilungsrollen in jeder Abteilung. Die Abteilung vergibt Übungsleiter, Abteilungsleiter und
  Abteilungsadministrator ihrer Abteilung, an Personen der Abteilung. Eine Abteilungsrolle für eine Person, die auch in einer
  anderen Abteilung ist, bleibt erlaubt: Sie wirkt nur in der eigenen Abteilung.
- **Vereinsadministrator vergibt und entzieht nur ein Vereinsadministrator.** Der Entwurf erlaubte auch dem Vereinsleiter,
  Vereinsadministratoren zu ernennen. Das hebelt den Schutz der Administratoren aus. Ein Vereinsleiter braucht dafür
  einen Vereinsadministrator.
- **Niemand ändert die eigenen Rollen** und trägt sich nicht selbst als Vertreter ein oder vertritt sich selbst. Das
  verhindert Selbstfreigabe und eine Erweiterung der eigenen Sicht. Eine Einpersonen-Einrichtung braucht deshalb eine
  zweite Person oder `manage.py invite --admin`.
- **Vertreter verknüpfen:** Der Verein beliebig, die Abteilung nur, wenn die vertretene Person aktives Mitglied einer
  verwalteten Abteilung ist und beide Personen ganz zu ihren Abteilungen gehören. Eine neue Person für einen Elternteil
  legt der Verein an.

### Sichtbarkeit in der Abteilung

- **Abteilungsmanager ohne Vereinsrolle** sehen Zeiträume, Abteilungsrollen, Abteilungsspalte und -filter nur für ihre
  verwalteten Abteilungen, Werte eigener Felder nur dort. Rollen ohne Abteilung bleiben sichtbar. Die Person selbst, der
  Verein und die Vertreter sehen alle Abteilungen der Person.

### Freigaben

- Freigeben dürfen Vereinsleiter und die Abteilungsleiter der Abteilung; **Administratoren nie**, auch nicht über die
  technische Verwaltung (`can_approve`). Der Vereinsleiter darf auch für inaktive Abteilungen freigeben, damit Vorgänge
  aus der Zeit davor nicht ohne Freigeber bleiben. Die eigene Sache regelt [0006](0006-eigene-freigabe-an-der-rolle.md).

### Branding

- Das Recht zum Ändern des Brandings ist vom Schalter „Abteilungen dürfen ein eigenes Erscheinungsbild verwenden“
  getrennt: Rechte stehen in `rights.py`, die Wirkung des Schalters in `branding.effective` ([0005](0005-branding-zur-laufzeit.md)).

## Konsequenzen

- ➕ Eine Stelle für alle Rechte, getestet und im Review sichtbar. Templates können nichts erlauben, was der Server
  verbietet.
- ➕ Die Einladung und die E-Mail-Änderung lassen sich nicht zu einer Übernahme des Zugangs missbrauchen, auch nicht mit einem
  vor der Rollenänderung erstellten Link.
- ➖ Die Abteilung muss in Randfällen (Person mit Bezug außerhalb) den Verein bitten.
- ➖ Wer einen Vereinsadministrator ernennen will, braucht selbst die Rolle. Die erste Rolle vergibt die Einrichtung des Portals ([0007](0007-einrichtung-und-mail-versand-im-portal.md)).
- ➖ Wer seine Rollen selbst nicht ändern darf, braucht in kleinen Vereinen eine zweite Person.
- ➖ Prüfungen wie „ganz im Bereich“ brauchen mehrere Abfragen; die Listen nutzen darum eigene Abfragen
  (`linkable_representatives`, `person_rows`).

## Verworfene Alternativen

- **Django-Gruppen oder `django-guardian`:** Feste Rollen mit getesteten Funktionen sind überprüfbarer ([0001](0001-technische-grundlagen.md)). Hinzu kommt: Der Bezug zur Abteilung und die
  Rechte an der einzelnen Person müssten als Datensätze gespiegelt werden.
- **Rechte in Views und Templates verteilt:** Prüfungen gehen verloren; die Anzeige könnte mehr erlauben als der Server.
- **Vereinsleiter ernennt Vereinsadministratoren (Wortlaut des Entwurfs):** hebelt den Schutz der Administratoren aus
  (siehe oben).
- **Abteilung lädt jede sichtbare Person ein:** ermöglicht, den Zugang von Personen mit Rechten in anderen Abteilungen
  oder im Verein zu übernehmen.
