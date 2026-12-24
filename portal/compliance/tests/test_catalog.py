"""Vorlagen und Versionen (Etappe 4a): Rechte, Nummern, Sperre, Merkmale, Zielgruppen, Protokoll."""

from __future__ import annotations

import pytest
from django.db import IntegrityError, transaction
from django.test import Client
from django.urls import reverse

from portal.compliance import catalog, rights
from portal.compliance.forms import TemplateForm
from portal.compliance.models import Audience, Cycle, Feature, Kind, Template
from portal.core.models import Area, AuditEntry

pytestmark = pytest.mark.django_db


def data(kind=Kind.DECLARATION, **values):
    base = {"kind": kind, "name": "Ehrenkodex", "audience": [Audience.TRAINERS], "is_active": True}
    if kind == Kind.DECLARATION:
        base["cycle"] = Cycle.ONCE
    return base | values


def make(department=None, kind=Kind.DECLARATION, **values):
    return catalog.create_template(department, data(kind, **values), None)


@pytest.mark.parametrize(
    ("user", "organizer", "expected"),
    [
        ("turnen_head", "turnen", True),
        ("turnen_admin", "turnen", True),
        ("turnen_head", "athletics", False),
        ("turnen_admin", "athletics", False),
        ("turnen_head", None, False),
        ("turnen_admin", None, False),
        ("club_head", "turnen", True),
        ("club_admin", "turnen", True),
        ("club_head", None, True),
        ("club_admin", None, True),
        ("trainer", "turnen", False),
        ("trainer", None, False),
        ("parent", "turnen", False),
    ],
)
def test_manage_rights(users, turnen, athletics, user, organizer, expected):
    department = {"turnen": turnen, "athletics": athletics, None: None}[organizer]
    assert rights.can_manage_templates(users[user], department) is expected


@pytest.mark.parametrize(
    ("user", "scope", "status"),
    [
        ("turnen_head", "turnen", 200),
        ("turnen_admin", "turnen", 200),
        ("turnen_head", "athletics", 404),
        ("turnen_admin", "athletics", 404),
        ("turnen_head", "verein", 404),
        ("club_head", "verein", 200),
        ("club_admin", "athletics", 200),
        ("trainer", "turnen", 403),
        ("trainer", "verein", 403),
        ("trainer", "athletics", 404),
        ("parent", "turnen", 404),
    ],
)
def test_manage_pages(client_for, turnen, athletics, user, scope, status):
    scope = {"turnen": turnen.pk, "athletics": athletics.pk}.get(scope, scope)
    client = client_for(user)
    department = None if scope == "verein" else (turnen if scope == turnen.pk else athletics)
    template = make(department)
    version = catalog.add_version(template, "Text", True, None)
    for url in (
        reverse("compliance_templates", args=[scope]),
        reverse("compliance_template_new", args=[scope]),
        reverse("compliance_template", args=[template.pk]),
        reverse("compliance_version_new", args=[template.pk]),
        reverse("compliance_version", args=[template.pk, version.number]),
    ):
        # Vereinsleitung ohne Amt in der Abteilung: Seite im Verein mit Filter, Status wie bisher
        assert client.get(url, follow=True).status_code == status, url


def test_inactive_department_only_club(users, client_for, turnen):
    template = make(turnen)
    turnen.is_active = False
    turnen.save()
    assert not rights.can_manage_templates(users["turnen_head"], turnen)
    assert rights.can_manage_templates(users["club_admin"], turnen)
    url = reverse("compliance_templates", args=[turnen.pk])
    assert client_for("turnen_head").get(url).status_code == 404
    assert client_for("club_head").get(url, follow=True).status_code == 200
    assert client_for("club_head").get(reverse("compliance_template", args=[template.pk])).status_code == 200
    assert turnen in rights.template_organizers(users["club_head"])


def test_pages_create_edit_and_versions(client_for, turnen):
    client = client_for("turnen_head")
    assert client.get(reverse("compliance_start")).url == reverse("compliance_templates", args=[turnen.pk])
    post = {"kind": "declaration", "name": "Ehrenkodex", "cycle": "once", "reminder_days": "30", "is_active": "on"}
    response = client.post(reverse("compliance_template_new", args=[turnen.pk]), post)
    template = Template.objects.get()
    assert response.url == reverse("compliance_template", args=[template.pk])
    assert template.audience == ["trainers"]
    version_url = reverse("compliance_version_new", args=[template.pk])
    client.post(version_url, {"text": "Erste Fassung"})
    client.post(version_url, {"text": "Zweite Fassung"})
    first, second = template.versions.order_by("number")
    assert first.content_changed and not second.content_changed
    client.post(reverse("compliance_version", args=[template.pk, 2]), {"text": "Neu gefasst"})
    second.refresh_from_db()
    assert second.text == "Neu gefasst"
    delete = reverse("compliance_version_delete", args=[template.pk, 2])
    assert client.post(delete).url.endswith(f"?loeschen={second.pk}")
    client.post(delete, {"confirmed": "1"})
    assert list(template.versions.values_list("number", flat=True)) == [1]
    listing = client.get(reverse("compliance_templates", args=[turnen.pk]))
    assert "Ehrenkodex" in listing.content.decode()


def test_form_shows_rule_errors(client_for):
    client = client_for("club_head")
    post = {"kind": "proof", "name": "Zeugnis", "feature": "police_certificate", "allows_attachment": "on"}
    response = client.post(reverse("compliance_template_new", args=["verein"]), post | {"reminder_days": "30"})
    assert response.status_code == 200
    assert "ohne Anhang" in response.content.decode()
    assert not Template.objects.exists()


def test_navigation(client_for, turnen):
    overview = reverse("compliance_overview", args=[turnen.pk])
    link = reverse("compliance_templates", args=[turnen.pk])
    assert f'href="{link}"' in client_for("turnen_admin").get(overview).content.decode()
    assert client_for("trainer").get(overview).status_code == 403
    assert "/vorlagen/" not in client_for("trainer").get("/").content.decode()


def test_version_numbers_continue(turnen):
    template = make(turnen)
    assert catalog.current_version(template) is None
    versions = [catalog.add_version(template, f"Text {n}", False, None) for n in range(3)]
    assert [v.number for v in versions] == [1, 2, 3]
    catalog.delete_version(versions[2], None)
    assert catalog.current_version(template).number == 2
    assert catalog.add_version(template, "Neu", False, None).number == 4


def test_deleting_keeps_content_change(turnen):
    template = make(turnen)
    catalog.add_version(template, "eins", True, None)
    changed = catalog.add_version(template, "zwei", True, None)
    last = catalog.add_version(template, "drei", False, None)
    catalog.delete_version(changed, None)
    last.refresh_from_db()
    assert last.content_changed


def test_version_needs_text(turnen):
    with pytest.raises(catalog.CatalogError):
        catalog.add_version(make(turnen), "  ", False, None)


def test_version_locked_after_answer(client_for, turnen):
    template = make(turnen)
    version = catalog.add_version(template, "Text", True, None)
    catalog.register_usage(lambda items: [item.pk for item in items if item.pk == version.pk])
    with pytest.raises(catalog.CatalogError):
        catalog.edit_version(version, "anders", None)
    with pytest.raises(catalog.CatalogError):
        catalog.delete_version(version, None)
    version.refresh_from_db()
    assert version.text == "Text"
    client = client_for("turnen_head")
    client.post(reverse("compliance_version", args=[template.pk, 1]), {"text": "anders"})
    client.post(reverse("compliance_version_delete", args=[template.pk, 1]), {"confirmed": "1"})
    version.refresh_from_db()
    assert version.text == "Text"


def test_feature_rules(turnen):
    police = {"feature": Feature.POLICE_CERTIFICATE}
    allowance = {"feature": Feature.TRAINER_ALLOWANCE}
    for department, kind, values in (
        (None, Kind.DECLARATION, police),
        (turnen, Kind.PROOF, police),
        (None, Kind.PROOF, police | {"allows_attachment": True}),
        (turnen, Kind.PROOF, allowance),
        (turnen, Kind.DECLARATION, allowance | {"cycle": Cycle.ONCE}),
    ):
        with pytest.raises(catalog.CatalogError):
            make(department, kind, **values)
    make(None, Kind.PROOF, **police)
    with pytest.raises(catalog.CatalogError):
        make(None, Kind.PROOF, **police)
    inactive = make(None, Kind.PROOF, is_active=False, **police)
    with pytest.raises(catalog.CatalogError):
        catalog.update_template(inactive, {"is_active": True}, None)
    yearly = allowance | {"cycle": Cycle.YEARLY}
    make(turnen, **yearly)
    make(None, **yearly)  # je Veranstalter
    with pytest.raises(catalog.CatalogError):
        make(turnen, **yearly)


def test_fields_follow_kind(turnen):
    declaration = make(turnen, validity_months=12, allows_attachment=True, four_eyes=True)
    assert (declaration.validity_months, declaration.allows_attachment, declaration.four_eyes) == (None, False, False)
    proof = make(turnen, Kind.PROOF, cycle=Cycle.YEARLY, validity_months=12, four_eyes=True)
    assert (proof.cycle, proof.validity_months, proof.four_eyes, proof.reminder_days) == ("", 12, True, 30)
    with pytest.raises(catalog.CatalogError):
        catalog.update_template(proof, {"kind": Kind.DECLARATION}, None)


def test_audience_rules(turnen):
    for kind in (Kind.DECLARATION, Kind.PROOF):
        for audience in ([], [Audience.GUESTS], [Audience.TRAINERS, Audience.DEPARTMENT_MEMBERS], ["unbekannt"]):
            with pytest.raises(catalog.CatalogError):
                make(turnen, kind, audience=audience)
    with pytest.raises(catalog.CatalogError):
        make(turnen, Kind.CONSENT, audience=[Audience.CLUB_MEMBERS])
    assert make(None, Kind.CONSENT, audience=[Audience.CLUB_MEMBERS, Audience.GUESTS]).audience == [
        "club_members",
        "guests",
    ]


def test_template_changes_audited(users, turnen):
    actor = users["turnen_head"]
    template = catalog.create_template(turnen, data(), actor)
    catalog.update_template(template, {"name": "Kodex"}, actor)
    version = catalog.add_version(template, "Geheimer Vorlagentext", True, actor)
    catalog.edit_version(version, "Anderer Vorlagentext", actor)
    catalog.delete_version(version, actor)
    entries = AuditEntry.objects.filter(area=Area.COMPLIANCE)
    assert sorted(entries.values_list("action", flat=True)) == [
        "template_create",
        "template_update",
        "version_add",
        "version_delete",
        "version_edit",
    ]
    assert entries.get(action="template_update").changes == {"Name": ["Ehrenkodex", "Kodex"]}
    assert all("Vorlagentext" not in f"{e.summary} {e.changes}" for e in entries)


def test_no_shipped_templates():
    assert not Template.objects.exists()


def answered(*versions):
    """Stub: Auf diese Versionen wurde geantwortet."""
    ids = {version.pk for version in versions}
    catalog.register_usage(lambda items: ids & {item.pk for item in items})


def test_admin_activation_checks_rules(users):
    police = {"feature": Feature.POLICE_CERTIFICATE}
    make(None, Kind.PROOF, **police)
    second = make(None, Kind.PROOF, is_active=False, **police)
    client = Client()
    client.force_login(users["club_admin"])
    url = reverse("admin:compliance_template_change", args=[second.pk])
    response = client.post(url, {"name": "Zeugnis", "is_active": "on"})
    assert response.status_code == 200
    assert "schon eine aktive Vorlage" in response.content.decode()
    second.refresh_from_db()
    assert not second.is_active
    assert client.post(url, {"name": "Zeugnis alt"}).status_code == 302
    second.refresh_from_db()
    assert second.name == "Zeugnis alt"


def test_feature_and_cycle_locked_after_answer(turnen):
    template = make(turnen, cycle=Cycle.YEARLY)
    first = catalog.add_version(template, "eins", True, None)
    catalog.add_version(template, "zwei", False, None)
    assert not catalog.template_in_use(template)
    answered(first)
    assert catalog.template_in_use(template)
    for change in ({"cycle": Cycle.ONCE}, {"feature": Feature.TRAINER_ALLOWANCE}, {"kind": Kind.PROOF}):
        with pytest.raises(catalog.CatalogError):
            catalog.update_template(Template.objects.get(pk=template.pk), change, None)
    template.refresh_from_db()
    assert (template.cycle, template.feature) == (Cycle.YEARLY, "")
    catalog.update_template(template, {"name": "Neu", "cycle": Cycle.YEARLY, "feature": ""}, None)
    assert Template.objects.get(pk=template.pk).name == "Neu"


def test_usage_checked_once_per_page(client_for, turnen):
    template = make(turnen)
    versions = [catalog.add_version(template, f"Text {n}", False, None) for n in range(3)]
    calls = []

    def check(items):
        calls.append(len(items))
        return [versions[0].pk]

    catalog.register_usage(check)
    page = client_for("turnen_head").get(reverse("compliance_template", args=[template.pk])).content.decode()
    assert calls == [3]
    assert page.count("beantwortet</span>") == 1


def test_list_is_ordered(client_for, turnen):
    for name, kind in (("Zulu", Kind.DECLARATION), ("Alpha", Kind.PROOF), ("Bravo", Kind.DECLARATION)):
        make(turnen, kind, name=name)
    response = client_for("turnen_head").get(reverse("compliance_templates", args=[turnen.pk]))
    assert [row.name for row in response.context["rows"]] == ["Bravo", "Zulu", "Alpha"]


@pytest.mark.parametrize(("user", "status"), [("trainer", 403), ("parent", 404), ("athletics_member", 404)])
def test_post_without_right(client_for, turnen, user, status):
    template = make(turnen)
    version = catalog.add_version(template, "Text", True, None)
    client = client_for(user)
    post = {"kind": "declaration", "name": "Neu", "cycle": "once", "reminder_days": "30", "text": "anders"}
    for url in (
        reverse("compliance_template_new", args=[turnen.pk]),
        reverse("compliance_template", args=[template.pk]),
        reverse("compliance_version_new", args=[template.pk]),
        reverse("compliance_version", args=[template.pk, version.number]),
        reverse("compliance_version_delete", args=[template.pk, version.number]),
    ):
        assert client.post(url, post | {"confirmed": "1"}).status_code == status, url
    assert list(Template.objects.values_list("name", flat=True)) == ["Ehrenkodex"]
    assert list(template.versions.values_list("text", flat=True)) == ["Text"]


def test_reminder_days_at_most_sixty():
    data = {"kind": Kind.PROOF, "name": "Kurs", "audience": [Audience.TRAINERS], "reminder_days": 61}
    with pytest.raises(catalog.CatalogError, match="60 Tage"):
        catalog.create_template(None, data, None)
    made = catalog.create_template(None, data | {"reminder_days": 60}, None)
    form = TemplateForm({"name": "Kurs", "reminder_days": "61"}, department=None, template=made)
    assert not form.is_valid() and "reminder_days" in form.errors
    with pytest.raises(IntegrityError), transaction.atomic():
        Template.objects.filter(pk=made.pk).update(reminder_days=61)


def test_content_change_only_for_declarations(client_for, turnen):
    """„Inhalt geändert“ gibt es nur bei Erklärungen; bei Nachweisen lehnt der Service es ab."""
    proof = make(turnen, Kind.PROOF, name="Kurs")
    catalog.add_version(proof, "eins", True, None)  # die erste Version gilt immer als geändert
    with pytest.raises(catalog.CatalogError, match="nur bei Erklärungen"):
        catalog.add_version(proof, "zwei", True, None)
    assert proof.versions.count() == 1

    client = client_for("turnen_head")
    url = reverse("compliance_version_new", args=[proof.pk])
    assert 'name="content_changed"' not in client.get(url).content.decode()
    client.post(url, {"text": "zwei", "content_changed": "on"})
    assert not proof.versions.get(number=2).content_changed

    declaration = make(turnen)
    catalog.add_version(declaration, "eins", True, None)
    page = client.get(reverse("compliance_version_new", args=[declaration.pk])).content.decode()
    assert 'name="content_changed"' in page


def test_feature_and_cycle_disabled_after_answer(client_for, turnen):
    hint = "Nach der ersten Antwort nicht mehr änderbar."
    template = make(turnen, cycle=Cycle.YEARLY)
    version = catalog.add_version(template, "eins", True, None)
    client = client_for("turnen_head")
    url = reverse("compliance_template", args=[template.pk])
    form = client.get(url).context["form"]
    assert not form.fields["cycle"].disabled and not form.fields["feature"].disabled
    assert hint not in client.get(url).content.decode()

    answered(version)
    response = client.get(url)
    form = response.context["form"]
    assert form.fields["cycle"].disabled and form.fields["feature"].disabled
    assert not form.fields["name"].disabled
    assert hint in response.content.decode()
    # Deaktivierte Felder schickt der Browser nicht mit; Speichern geht trotzdem.
    response = client.post(url, {"name": "Neu", "reminder_days": "30", "is_active": "on"})
    assert response.status_code == 302
    template.refresh_from_db()
    assert (template.name, template.cycle) == ("Neu", Cycle.YEARLY)
