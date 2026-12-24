"""CSV-Import: Einlesen, Plan (Anlegen, Aktualisieren, Fehler) und Übernehmen."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from django.urls import reverse

from portal.core.models import AuditEntry
from portal.people.csv_import import apply_import, plan_import, read_csv, suggest_mapping
from portal.people.models import ClubMembership, DepartmentMembership, FieldOption, Person
from portal.people.services import set_member_number

FIXTURES = Path(__file__).parent / "fixtures"
NAMES = ["Vorname", "Nachname", "Geburtsdatum"]
NAME_MAP = {0: "first_name", 1: "last_name", 2: "birth_date"}

pytestmark = pytest.mark.django_db


def test_reads_bom_semicolon_utf8():
    headers, rows = read_csv(FIXTURES.joinpath("utf8_bom_semicolon.csv").read_bytes())
    assert headers[0] == "Vorname" and rows[0][1] == "Müller"


def test_reads_cp1252():
    _, rows = read_csv(FIXTURES.joinpath("cp1252.csv").read_bytes())
    assert rows[0][1] == "Jäger"


def test_reads_comma_delimiter():
    headers, rows = read_csv(b"Vorname,Nachname\nMia,Muster\n")
    assert headers == ["Vorname", "Nachname"] and rows == [["Mia", "Muster"]]


def test_duplicate_rows_merge(turnen):
    plan = plan_import(NAMES, [["Mia", "Muster", "01.05.2015"]] * 2, NAME_MAP)
    assert len(plan.creates) == 1 and plan.notes
    apply_import(plan, by=None)
    assert Person.objects.filter(last_name="Muster").count() == 1


def test_create_joins_club_and_department_with_fields(turnen, weight_field, level_field):
    headers = [*NAMES, "Abteilungen", "Eintritt", "Gewicht", "Stufe"]
    mapping = {
        **NAME_MAP,
        3: "departments",
        4: "club_joined_on",
        5: f"field:{turnen.pk}:gewicht",
        6: f"field:{turnen.pk}:stufe",
    }
    plan = plan_import(headers, [["Mia", "Muster", "2015-05-01", "Turnen", "01.09.2022", "32,5", "Wettkampf"]], mapping)
    assert plan.errors == []
    result = apply_import(plan, by=None)
    assert result.created == 1
    person = Person.objects.get(last_name="Muster")
    assert person.club_membership.joined_on == date(2022, 9, 1)
    assert DepartmentMembership.objects.get(person=person).joined_on == date(2022, 9, 1)
    values = person.department_profiles.get(department=turnen).values
    assert values["gewicht"] == "32.5"
    assert values["stufe"] == FieldOption.objects.get(label="Wettkampf").pk


def test_existing_person_updated_by_member_number(member_in_turnen):
    set_member_number(member_in_turnen, "A1", by=None)
    plan = plan_import(
        ["Nr", "Nachname", "Telefon"], [["A1", "Anders", "040 1"]], {0: "member_number", 1: "last_name", 2: "phone"}
    )
    assert plan.updates and not plan.creates
    apply_import(plan, by=None)
    member_in_turnen.refresh_from_db()
    assert member_in_turnen.phone == "040 1" and member_in_turnen.last_name == "Anders"
    assert AuditEntry.objects.filter(
        person_id=member_in_turnen.pk, action="person_update", summary__contains="Import"
    ).exists()


def test_update_ignores_empty_cells_and_does_not_duplicate_membership(member_in_turnen, turnen):
    member_in_turnen.phone = "123"
    member_in_turnen.save()
    set_member_number(member_in_turnen, "A1", by=None)
    headers = ["Nr", "Telefon", "Abteilungen"]
    plan = plan_import(headers, [["A1", "", "Turnen"]], {0: "member_number", 1: "phone", 2: "departments"})
    apply_import(plan, by=None)
    member_in_turnen.refresh_from_db()
    assert member_in_turnen.phone == "123"
    assert DepartmentMembership.objects.filter(person=member_in_turnen).count() == 1


def test_existing_found_by_name_and_birth_date(child):
    plan = plan_import(
        [*NAMES, "Ort"],
        [[child.first_name, child.last_name, "01.05.2015", "Hamburg"]],
        {**NAME_MAP, 3: "city"},
    )
    assert len(plan.updates) == 1 and not plan.creates
    apply_import(plan, by=None)
    child.refresh_from_db()
    assert child.city == "Hamburg"


def test_invalid_date_reported_with_row(db):
    plan = plan_import(NAMES, [["A", "B", "31.02.2015"]], NAME_MAP)
    assert plan.errors == [(2, "Geburtsdatum „31.02.2015“ ist kein gültiges Datum.")]


def test_other_date_formats_rejected(db):
    plan = plan_import(NAMES, [["A", "B", "5/1/2015"]], NAME_MAP)
    assert plan.errors and not plan.creates


def test_unknown_department_reported(turnen):
    plan = plan_import(
        ["Vorname", "Nachname", "Abteilungen"],
        [["A", "B", "Schach"]],
        {0: "first_name", 1: "last_name", 2: "departments"},
    )
    assert "Abteilung „Schach“ gibt es nicht." in plan.errors[0][1]


def test_gender_words_and_errors(db):
    headers = ["Vorname", "Nachname", "Geschlecht"]
    mapping = {0: "first_name", 1: "last_name", 2: "gender"}
    plan = plan_import(headers, [["A", "B", "Weiblich"], ["C", "D", "m"], ["E", "F", "x"]], mapping)
    assert [row.data["gender"] for row in plan.creates] == ["w", "m"]
    assert plan.errors[0][0] == 4


def test_invalid_rows_skipped_valid_applied(db):
    plan = plan_import(NAMES, [["A", "B", "01.01.2000"], ["C", "D", "kaputt"], ["", "", ""]], NAME_MAP)
    assert len(plan.creates) == 1 and [number for number, _ in plan.errors] == [3]
    apply_import(plan, by=None)
    assert Person.objects.count() == 1


def test_missing_name_reported(db):
    plan = plan_import(NAMES, [["", "B", ""]], NAME_MAP)
    assert plan.errors and plan.errors[0][0] == 2


def test_field_error_reported(turnen, weight_field):
    plan = plan_import(
        ["Vorname", "Nachname", "Abteilungen", "Gewicht"],
        [["A", "B", "Turnen", "schwer"]],
        {0: "first_name", 1: "last_name", 2: "departments", 3: f"field:{turnen.pk}:gewicht"},
    )
    assert plan.errors and "Gewicht" in plan.errors[0][1]


def test_suggest_mapping(turnen, weight_field):
    headers = ["Vorname", "Mitgliedsnummer", "Geburtsdatum", "Gewicht", "Unbekannt"]
    suggested = suggest_mapping(headers)
    assert suggested == {
        0: "first_name",
        1: "member_number",
        2: "birth_date",
        3: f"field:{turnen.pk}:gewicht",
    }


# Ansicht


def _upload(client, text):
    from django.core.files.uploadedfile import SimpleUploadedFile

    return client.post(
        reverse("people:import"),
        {"step": "upload", "file": SimpleUploadedFile("personen.csv", text.encode("utf-8"))},
        follow=True,
    )


def test_import_requires_club_manager(client_for):
    assert client_for("turnen_admin").get(reverse("people:import")).status_code == 403
    assert client_for("club_admin").get(reverse("people:import")).status_code == 200


def test_import_flow(client_for, turnen):
    client = client_for("club_admin")
    r = _upload(client, "Vorname;Nachname;Geburtsdatum\nMia;Zimmer;01.05.2015\n")
    assert "col_0" in r.text
    post = {"step": "mapping", "col_0": "first_name", "col_1": "last_name", "col_2": "birth_date"}
    r = client.post(reverse("people:import"), post, follow=True)
    assert "Zimmer" in r.text and Person.objects.filter(last_name="Zimmer").count() == 0
    r = client.post(reverse("people:import"), {"step": "apply"}, follow=True)
    assert Person.objects.filter(last_name="Zimmer").count() == 1
    assert "angelegt" in r.text


def test_import_mapping_needs_name_or_number(client_for, turnen):
    client = client_for("club_admin")
    _upload(client, "Vorname;Nachname\nMia;Muster\n")
    r = client.post(reverse("people:import"), {"step": "mapping", "col_0": "first_name"}, follow=True)
    assert "alert-error" in r.text


def test_import_rejects_large_file(client_for):
    client = client_for("club_admin")
    r = _upload(client, "a;b\n" + "x" * 2_100_000)
    assert "zu groß" in r.text


def test_person_list_links_import_for_club_manager(client_for):
    assert reverse("people:import") in client_for("club_admin").get(reverse("people:list", args=["verein"])).text
    assert reverse("people:import") not in client_for("turnen_head").get(reverse("people:list_start"), follow=True).text


# Nachbesserungen


def test_number_and_name_pointing_to_different_persons_is_error(member_in_turnen, child):
    set_member_number(member_in_turnen, "A1", by=None)
    plan = plan_import(
        ["Nr", *NAMES],
        [["A1", child.first_name, child.last_name, "01.05.2015"]],
        {0: "member_number", 1: "first_name", 2: "last_name", 3: "birth_date"},
    )
    assert not plan.updates and not plan.creates
    assert plan.errors == [
        (
            2,
            f"Mitgliedsnummer A1 gehört zu {member_in_turnen}, Name und Geburtsdatum passen zu {child}.",
        )
    ]


def test_name_change_by_number_shown_in_preview(member_in_turnen):
    set_member_number(member_in_turnen, "A1", by=None)
    plan = plan_import(["Nr", "Nachname"], [["A1", "Anders"]], {0: "member_number", 1: "last_name"})
    assert plan.updates[0].changes == ["Name ändert sich: Nora Muster → Nora Anders"]


def test_single_department_joins_new_members_automatically(single_department, turnen, weight_field):
    headers = [*NAMES, "Gewicht"]
    plan = plan_import(headers, [["Mia", "Muster", "01.05.2015", "30"]], {**NAME_MAP, 3: f"field:{turnen.pk}:gewicht"})
    assert plan.errors == []
    apply_import(plan, by=None)
    person = Person.objects.get(last_name="Muster")
    assert DepartmentMembership.objects.filter(person=person, department=turnen).exists()
    assert person.department_profiles.get(department=turnen).values["gewicht"] == "30"


def test_single_department_not_applied_when_column_mapped(single_department, turnen):
    plan = plan_import([*NAMES, "Abteilung"], [["Mia", "Muster", "01.05.2015", ""]], {**NAME_MAP, 3: "departments"})
    assert plan.creates[0].departments == []


def test_multi_department_no_auto_join(turnen, athletics):
    plan = plan_import(NAMES, [["Mia", "Muster", "01.05.2015"]], NAME_MAP)
    assert plan.creates[0].departments == []


def test_semicolon_file_with_quoted_commas():
    data = 'Vorname;Nachname;Straße\nMia;Muster;"Weg 1, Hamburg"\n'.encode()
    headers, rows = read_csv(data)
    assert headers == ["Vorname", "Nachname", "Straße"] and rows == [["Mia", "Muster", "Weg 1, Hamburg"]]


def test_planning_queries_do_not_grow_with_rows(turnen, level_field, weight_field, django_assert_max_num_queries):
    headers = [*NAMES, "Abteilungen", "Stufe", "Gewicht"]
    mapping = {**NAME_MAP, 3: "departments", 4: f"field:{turnen.pk}:stufe", 5: f"field:{turnen.pk}:gewicht"}
    rows = [[f"V{i}", f"N{i}", "01.05.2015", "Turnen", "Anfänger", "30"] for i in range(200)]
    with django_assert_max_num_queries(20):
        plan = plan_import(headers, rows, mapping)
    assert len(plan.creates) == 200 and not plan.errors


def test_future_birth_date_rejected(db):
    plan = plan_import(NAMES, [["A", "B", "01.01.2999"]], NAME_MAP)
    assert plan.errors and "Zukunft" in plan.errors[0][1]


def test_import_audit_entries_marked(turnen):
    plan = plan_import(
        [*NAMES, "Abteilungen"], [["Mia", "Muster", "01.05.2015", "Turnen"]], {**NAME_MAP, 3: "departments"}
    )
    apply_import(plan, by=None)
    for action in ("person_create", "club_join", "department_join"):
        assert AuditEntry.objects.filter(action=action, summary__contains="(Import)").exists()


def test_failure_mid_apply_rolls_back(turnen, monkeypatch):
    from portal.people import csv_import
    from portal.people.services import MembershipError, join_department

    calls = []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise MembershipError("kaputt")
        return join_department(*args, **kwargs)

    monkeypatch.setattr(csv_import.services, "join_department", flaky)
    headers = [*NAMES, "Abteilungen"]
    rows = [["A", "Eins", "01.05.2015", "Turnen"], ["B", "Zwei", "01.05.2015", "Turnen"]]
    plan = plan_import(headers, rows, {**NAME_MAP, 3: "departments"})
    with pytest.raises(MembershipError):
        apply_import(plan, by=None)
    assert Person.objects.filter(last_name__in=["Eins", "Zwei"]).count() == 0


def test_view_shows_message_when_apply_fails(client_for, turnen, monkeypatch):
    from django.db import IntegrityError

    from portal.people import csv_import

    def boom(*args, **kwargs):
        raise IntegrityError("UNIQUE constraint failed")

    monkeypatch.setattr(csv_import.services, "join_department", boom)
    client = client_for("club_admin")
    _upload(client, "Vorname;Nachname;Abteilungen\nMia;Zimmer;Turnen\n")
    mapping = {"step": "mapping", "col_0": "first_name", "col_1": "last_name", "col_2": "departments"}
    client.post(reverse("people:import"), mapping, follow=True)
    r = client.post(reverse("people:import"), {"step": "apply"}, follow=True)
    assert r.status_code == 200
    assert "Der Import wurde abgebrochen, es wurde nichts übernommen." in r.text
    assert Person.objects.filter(last_name="Zimmer").count() == 0


def test_single_department_leaves_matched_non_member_alone(single_department, turnen, weight_field):
    person = Person.objects.create(first_name="Eva", last_name="Vertreter", birth_date=date(1980, 1, 1))
    plan = plan_import([*NAMES, "Ort"], [["Eva", "Vertreter", "01.01.1980", "Hamburg"]], {**NAME_MAP, 3: "city"})
    assert plan.errors == [] and plan.updates[0].departments == []
    apply_import(plan, by=None)
    person.refresh_from_db()
    assert person.city == "Hamburg"
    assert not ClubMembership.objects.filter(person=person).exists()


def test_single_department_non_member_with_field_values_is_error(single_department, turnen, weight_field):
    Person.objects.create(first_name="Eva", last_name="Vertreter", birth_date=date(1980, 1, 1))
    plan = plan_import(
        [*NAMES, "Gewicht"],
        [["Eva", "Vertreter", "01.01.1980", "60"]],
        {**NAME_MAP, 3: f"field:{turnen.pk}:gewicht"},
    )
    assert plan.errors and not plan.updates


def test_single_department_non_member_with_club_data_joins(single_department, turnen):
    Person.objects.create(first_name="Eva", last_name="Vertreter", birth_date=date(1980, 1, 1))
    plan = plan_import(
        [*NAMES, "Eintritt"], [["Eva", "Vertreter", "01.01.1980", "01.02.2024"]], {**NAME_MAP, 3: "club_joined_on"}
    )
    assert [d.name for d in plan.updates[0].departments] == ["Turnen"]


# Zeilen ohne Geburtsdatum, widersprüchliche Mitgliedsnummern


def test_row_without_birth_date_warns_and_creates(turnen):
    Person.objects.create(first_name="Mia", last_name="Muster", birth_date=date(2015, 5, 1))
    plan = plan_import(["Vorname", "Nachname"], [["Mia", "Muster"], ["Ole", "Neu"]], {0: "first_name", 1: "last_name"})
    assert len(plan.creates) == 2 and not plan.errors
    message = "Ohne Geburtsdatum: wird neu angelegt, auch wenn es die Person schon gibt."
    assert plan.warnings == [(2, message), (3, message)]


def test_row_without_birth_date_matches_unique_person_without_birth_date(turnen):
    existing = Person.objects.create(first_name="Mia", last_name="Muster")
    Person.objects.create(first_name="Mia", last_name="Muster", birth_date=date(2015, 5, 1))
    plan = plan_import(
        ["Vorname", "Nachname", "Ort"], [["mia", "MUSTER", "Hamburg"]], {0: "first_name", 1: "last_name", 2: "city"}
    )
    assert [row.person for row in plan.updates] == [existing] and not plan.creates and not plan.warnings


def test_row_without_birth_date_two_candidates_creates_with_warning(turnen):
    for _ in range(2):
        Person.objects.create(first_name="Mia", last_name="Muster")
    plan = plan_import(["Vorname", "Nachname"], [["Mia", "Muster"]], {0: "first_name", 1: "last_name"})
    assert len(plan.creates) == 1 and len(plan.warnings) == 1


def test_preview_shows_warnings(client_for, turnen):
    client = client_for("club_admin")
    _upload(client, "Vorname;Nachname\nMia;Zimmer\n")
    r = client.post(
        reverse("people:import"), {"step": "mapping", "col_0": "first_name", "col_1": "last_name"}, follow=True
    )
    assert "1 Warnung:" in r.text
    assert "Zeile 2: Ohne Geburtsdatum: wird neu angelegt, auch wenn es die Person schon gibt." in r.text


def test_same_person_with_different_member_numbers_is_error(turnen):
    headers = ["Nr", *NAMES]
    rows = [["A1", "Mia", "Muster", "01.05.2015"], ["A2", "Mia", "Muster", "01.05.2015"]]
    plan = plan_import(headers, rows, {0: "member_number", 1: "first_name", 2: "last_name", 3: "birth_date"})
    assert len(plan.creates) == 1
    assert plan.errors == [
        (3, "Zeile 2 hat dieselbe Person mit der Mitgliedsnummer A1; hier steht A2."),
    ]


# Datei lesen


def test_undecodable_file_raises_readable_error():
    from portal.people.csv_import import CsvError

    # 0x81 ist weder gültiges UTF-8 noch in Windows-1252 belegt
    with pytest.raises(CsvError, match="weder UTF-8 noch Windows-1252"):
        read_csv(b"Vorname;Nachname\nMia;M\x81ller\n")


def test_upload_of_undecodable_file_shows_error(client_for):
    from django.core.files.uploadedfile import SimpleUploadedFile

    r = client_for("club_admin").post(
        reverse("people:import"),
        {"step": "upload", "file": SimpleUploadedFile("p.csv", b"Vorname;Nachname\nMia;M\x81ller\n")},
        follow=True,
    )
    assert r.status_code == 200
    assert "Datei enthält Zeichen, die weder UTF-8 noch Windows-1252 sind." in r.text


def test_delimiter_tie_prefers_semicolon():
    headers, rows = read_csv(b"Name,Vorname;Ort\nMuster,Mia;Hamburg\n")
    assert headers == ["Name,Vorname", "Ort"] and rows == [["Muster,Mia", "Hamburg"]]


def test_lookup_loads_only_matching_persons(turnen):
    from portal.people.csv_import import _build_lookup

    wanted = Person.objects.create(first_name="Mia", last_name="Müller")
    numbered = Person.objects.create(first_name="Ole", last_name="Anders")
    ClubMembership.objects.create(person=numbered, joined_on=date(2020, 1, 1), member_number="A7")
    Person.objects.create(first_name="Fremd", last_name="Andere")
    lookup = _build_lookup(
        {0: "member_number", 1: "first_name", 2: "last_name"}, [["A7", "", ""], ["", "Mia", "MÜLLER"]]
    )
    assert set(lookup.persons) == {wanted.pk, numbered.pk}
    assert lookup.by_number == {"A7": numbered}


def test_single_department_member_with_field_value_joins(single_department, turnen, weight_field):
    """Fall (c): vorhandenes Vereinsmitglied mit Feldwert für die eine Abteilung kommt in die Abteilung."""
    person = Person.objects.create(first_name="Eva", last_name="Muster", birth_date=date(1980, 1, 1))
    ClubMembership.objects.create(person=person, joined_on=date(2020, 1, 1))
    plan = plan_import(
        [*NAMES, "Gewicht"], [["Eva", "Muster", "01.01.1980", "60"]], {**NAME_MAP, 3: f"field:{turnen.pk}:gewicht"}
    )
    assert plan.errors == [] and [d.name for d in plan.updates[0].departments] == ["Turnen"]
    apply_import(plan, by=None)
    assert DepartmentMembership.objects.filter(person=person, department=turnen).exists()
    assert person.department_profiles.get(department=turnen).values["gewicht"] == "60"


# Datei zwischen den Schritten


def test_upload_kept_as_file_not_in_session(client_for, turnen, settings):
    from pathlib import Path

    from portal.people.views import IMPORT_SESSION_KEY

    client = client_for("club_admin")
    _upload(client, "Vorname;Nachname\nMia;Zimmer\n")
    state = client.session[IMPORT_SESSION_KEY]
    assert set(state) == {"token", "name"}
    path = Path(settings.IMPORT_DIR) / f"{state['token']}.csv"
    assert path.read_bytes() == b"Vorname;Nachname\nMia;Zimmer\n"
    client.post(reverse("people:import"), {"step": "reset"})
    assert not path.exists() and IMPORT_SESSION_KEY not in client.session


def test_upload_file_removed_after_import(client_for, turnen, settings):
    from pathlib import Path

    client = client_for("club_admin")
    _upload(client, "Vorname;Nachname\nMia;Zimmer\n")
    client.post(reverse("people:import"), {"step": "mapping", "col_0": "first_name", "col_1": "last_name"})
    client.post(reverse("people:import"), {"step": "apply"})
    assert not list(Path(settings.IMPORT_DIR).glob("*.csv"))


def test_cleanup_removes_uploads_older_than_a_day(settings):
    import os
    import time

    from portal.core import scheduler
    from portal.people.csv_import import cleanup_uploads, cleanup_uploads_job, load_upload, store_upload

    old, fresh = store_upload(b"a"), store_upload(b"b")
    old_path = settings.IMPORT_DIR / f"{old}.csv"
    two_days_ago = time.time() - 2 * 86400
    os.utime(old_path, (two_days_ago, two_days_ago))
    assert cleanup_uploads() == 1
    assert load_upload(old) is None and load_upload(fresh) == b"b"
    assert cleanup_uploads_job in scheduler._daily


def test_upload_token_must_be_hex(settings):
    from portal.people.csv_import import load_upload

    assert load_upload("../portal.sqlite3") is None


def test_lookup_loads_names_with_sharp_s_variants(turnen):
    from portal.people.csv_import import _build_lookup

    strauss = Person.objects.create(first_name="Eva", last_name="Strauß")
    lookup = _build_lookup({0: "first_name", 1: "last_name"}, [["Eva", "STRAUSS"]])
    assert strauss.pk in lookup.persons
    plan = plan_import(["Vorname", "Nachname"], [["Eva", "STRAUSS"]], {0: "first_name", 1: "last_name"})
    assert [row.person for row in plan.updates] == [strauss]


def test_upload_state_checks_file_without_reading(client_for, turnen, settings, monkeypatch):
    from portal.people import csv_import

    client = client_for("club_admin")
    _upload(client, "Vorname;Nachname\nMia;Zimmer\n")

    def no_read(token):
        raise AssertionError("Datei für die Prüfung gelesen")

    monkeypatch.setattr(csv_import, "load_upload", no_read)
    r = client.post(reverse("people:import"), {"step": "remap"})
    assert r.status_code == 302
    from portal.people.views import IMPORT_SESSION_KEY

    assert "token" in client.session[IMPORT_SESSION_KEY]
