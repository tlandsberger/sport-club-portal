from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile

from portal.club.branding import set_app_icon, set_image
from portal.club.models import Club, Department, Pictogram
from portal.core.models import AuditEntry

QUERY_BUDGET = (
    17  # Sitzung, Benutzer, Rechte, Verein (View und Kontext), Piktogramme, Menü (mit Übungsleiter, Stundensätzen,
    # Vorlagen und „Meine Nachweise“), Hilfe-Link
)

# Ausgeliefertes Branding


def test_css_view_cache_headers(client, db):
    r = client.get("/branding/verein.css?v=1")
    assert r["Content-Type"].startswith("text/css") and "immutable" in r["Cache-Control"]


def test_css_view_without_version_is_not_immutable(client, db):
    r = client.get("/branding/verein.css")
    assert r.status_code == 200 and "immutable" not in r["Cache-Control"]


def test_css_view_old_version_is_not_immutable(client, db):
    from portal.club.branding import bump_version

    bump_version()
    assert client.get("/branding/verein.css?v=1")["Cache-Control"] == "no-cache"
    assert "immutable" in client.get("/branding/verein.css?v=2")["Cache-Control"]
    assert client.get("/branding/verein.css?v=abc")["Cache-Control"] == "no-cache"


def test_css_view_queries(client, db, png_bytes, django_assert_max_num_queries):
    for index in range(5):
        Pictogram.objects.create(name=f"P{index}", image=ContentFile(png_bytes, name=f"p{index}.png"))
    Club.load()
    with django_assert_max_num_queries(4):
        client.get("/branding/verein.css?v=1")


def test_department_css_view(client, db, turnen):
    turnen.colors = {"light": {"primary": "#123456"}}
    turnen.save()
    r = client.get(f"/branding/abteilung/{turnen.pk}.css?v=3")
    assert r.status_code == 200 and f".brand-dept-{turnen.pk}" in r.text
    assert client.get("/branding/abteilung/999.css").status_code == 404


def test_department_css_view_disabled(client, db, turnen):
    club = Club.load()
    club.allow_department_branding = False
    club.save()
    r = client.get(f"/branding/abteilung/{turnen.pk}.css")
    assert r.text == "/* Abteilungsbranding ist ausgeschaltet. */"


def test_logo_view(client, db, turnen, png_bytes):
    assert client.get("/branding/logo/verein/light.png").status_code == 404
    set_image(Club.load(), "logo_light", ContentFile(png_bytes, name="x.png"))
    r = client.get("/branding/logo/verein/light.png?v=2")
    assert r.status_code == 200 and r["Content-Type"] == "image/png" and "immutable" in r["Cache-Control"]
    # Dunkle Variante fällt auf die helle zurück
    assert client.get("/branding/logo/verein/dark.png").status_code == 200
    assert client.get(f"/branding/logo/{turnen.pk}/light.png").status_code == 404
    assert client.get("/branding/logo/verein/blau.png").status_code == 404


def test_icon_view(client, db, png_bytes, django_capture_on_commit_callbacks):
    assert client.get("/branding/icons/icon-192.png").status_code == 404
    with django_capture_on_commit_callbacks(execute=True):
        set_app_icon(Club.load(), ContentFile(png_bytes, name="x.png"))
    r = client.get(f"/branding/icons/icon-192.png?v={Club.load().branding_version}")
    assert r.status_code == 200 and r["Content-Type"] == "image/png"
    assert client.get("/branding/icons/geheim.txt").status_code == 404


def test_pictogram_view(client, db, png_bytes):
    pictogram = Pictogram.objects.create(name="Lauf", image=ContentFile(png_bytes, name="lauf.png"))
    assert client.get(f"/branding/piktogramme/{pictogram.pk}.png").status_code == 200
    assert client.get("/branding/piktogramme/999.png").status_code == 404


def test_manifest_lists_icons(client, db, png_bytes, django_capture_on_commit_callbacks):
    assert '"icons": []' in client.get("/manifest.webmanifest").content.decode()
    club = Club.load()
    club.name = "TSV Musterstadt"
    club.save()
    with django_capture_on_commit_callbacks(execute=True):
        set_app_icon(club, ContentFile(png_bytes, name="x.png"))
    text = client.get("/manifest.webmanifest").content.decode()
    assert "/branding/icons/icon-512.png?v=" in text and '"purpose": "maskable"' in text
    assert "TSV Musterstadt" in text


def test_pages_use_club_brand(client_for, png_bytes, django_capture_on_commit_callbacks):
    club = Club.load()
    club.name = "TSV Musterstadt"
    club.save()
    set_image(club, "logo_light", ContentFile(png_bytes, name="x.png"))
    with django_capture_on_commit_callbacks(execute=True):
        set_app_icon(club, ContentFile(png_bytes, name="x.png"))
    version = Club.load().branding_version
    text = client_for("club_admin").get("/").text
    assert f"/branding/verein.css?v={version}" in text
    assert f"/branding/logo/verein/light.png?v={version}" in text
    assert f"/branding/icons/favicon-32.png?v={version}" in text
    assert "TSV Musterstadt" in text


def test_sidebar_uses_dark_logo_on_default_neutral(client_for, png_bytes):
    club = Club.load()
    set_image(club, "logo_light", ContentFile(png_bytes, name="x.png"))
    set_image(club, "logo_dark", ContentFile(png_bytes, name="y.png"))
    text = client_for("club_admin").get("/").text
    sidebar = text[text.index("<aside") : text.index("</aside>")]
    assert "/branding/logo/verein/dark.png" in sidebar and "/branding/logo/verein/light.png" not in sidebar


def test_page_with_branding_has_bounded_queries(
    client_for, png_bytes, django_assert_max_num_queries, django_capture_on_commit_callbacks
):
    club = Club.load()
    set_image(club, "logo_light", ContentFile(png_bytes, name="x.png"))
    with django_capture_on_commit_callbacks(execute=True):
        set_app_icon(club, ContentFile(png_bytes, name="x.png"))
    for index in range(5):
        Pictogram.objects.create(name=f"P{index}", image=ContentFile(png_bytes, name=f"p{index}.png"))
    client = client_for("club_admin")
    client.get("/verein/piktogramme/")  # Sitzung und Caches warm
    with django_assert_max_num_queries(QUERY_BUDGET):
        response = client.get("/verein/piktogramme/")
    assert "/branding/icons/favicon-32.png?v=" in response.text and "pikto-" in response.text


def test_login_page_uses_club_brand(client, db):
    club = Club.load()
    club.name = "TSV Musterstadt"
    club.save()
    text = client.get("/anmeldung/login/").text
    assert "TSV Musterstadt" in text and "/branding/verein.css?v=" in text


# Rechte


def test_only_club_admin_edits_appearance(client_for):
    assert client_for("club_head").get("/verein/erscheinungsbild/").status_code == 403
    assert client_for("club_admin").get("/verein/erscheinungsbild/").status_code == 200


def test_page_has_no_inline_style(client_for):
    assert "style=" not in client_for("club_admin").get("/verein/erscheinungsbild/").text


def test_general_settings_rights(client_for):
    assert client_for("club_admin").get("/verein/").status_code == 200
    head = client_for("club_head").get("/verein/")
    assert head.status_code == 200 and "disabled" in head.text and "Speichern" not in head.text
    assert client_for("club_head").post("/verein/", {"name": "X", "short_name": "X"}).status_code == 403
    for name in ("turnen_admin", "turnen_head", "trainer", "parent"):
        assert client_for(name).get("/verein/").status_code == 403


def test_general_settings_save(client_for):
    before = Club.load().branding_version
    response = client_for("club_admin").post(
        "/verein/",
        {"name": "TSV Musterstadt", "short_name": "TSV", "welcome_text": "Willkommen!", "contact_email": ""},
    )
    assert response.status_code == 302
    club = Club.load()
    assert club.name == "TSV Musterstadt" and club.welcome_text == "Willkommen!"
    assert club.branding_version == before + 1
    assert AuditEntry.objects.filter(area="club", action="club_settings").exists()


def test_approval_gap_warning_on_club_page(client_for, users, turnen, athletics):
    # Der Vereinsleiter der Matrix schließt alle Lücken
    assert "kann nicht jede Abrechnung freigegeben" not in client_for("club_admin").get("/verein/").text
    users["club_head"].person.role_assignments.all().delete()
    text = client_for("club_admin").get("/verein/").text
    assert "In der Abteilung Leichtathletik kann nicht jede Abrechnung freigegeben werden." in text
    assert "In der Abteilung Turnen kann nicht" in text


def test_appearance_save_colors_and_logo(client_for, png_bytes):
    before = Club.load().branding_version
    data = {
        "light-primary": "#123456",
        "dark-primary": "",
        "light-base-content": "#EEEEEE",
        "allow_department_branding": "",
        "logo_light": SimpleUploadedFile("logo.png", png_bytes, "image/png"),
    }
    response = client_for("club_admin").post("/verein/erscheinungsbild/", data)
    assert response.status_code == 302
    club = Club.load()
    assert club.colors == {"light": {"primary": "#123456", "base-content": "#eeeeee"}}
    assert club.logo_light and club.allow_department_branding is False
    assert club.branding_version > before
    # Kontrastwarnung, aber gespeichert
    text = client_for("club_admin").get("/verein/erscheinungsbild/").text
    assert "Kontrast" in text and "alert-error" in text


def test_appearance_rejects_svg_and_bad_color(client_for):
    response = client_for("club_admin").post(
        "/verein/erscheinungsbild/",
        {
            "light-primary": "blau",
            "logo_light": SimpleUploadedFile("logo.svg", b"<svg/>", "image/svg+xml"),
            "allow_department_branding": "on",
        },
    )
    assert response.status_code == 200
    assert not Club.load().logo_light and Club.load().colors == {}


def test_appearance_app_icon_and_remove_logo(client_for, png_bytes, django_capture_on_commit_callbacks):
    client = client_for("club_admin")
    with django_capture_on_commit_callbacks(execute=True):
        client.post(
            "/verein/erscheinungsbild/",
            {"app_icon": SimpleUploadedFile("icon.png", png_bytes, "image/png"), "allow_department_branding": "on"},
        )
    assert client.get("/branding/icons/icon-512.png").status_code == 200
    set_image(Club.load(), "logo_light", ContentFile(png_bytes, name="x.png"))
    client.post("/verein/erscheinungsbild/", {"remove_logo_light": "on", "allow_department_branding": "on"})
    assert not Club.load().logo_light


# Abteilungen


def test_department_list_rights(client_for, turnen, athletics):
    assert client_for("club_head").get("/verein/abteilungen/").status_code == 200
    text = client_for("turnen_admin").get("/verein/abteilungen/").text
    assert "Turnen" in text and "Leichtathletik" not in text
    assert f"/abteilungen/{turnen.pk}/felder/" in text
    assert f"/verein/abteilungen/{turnen.pk}/erscheinungsbild/" in text
    assert "Abteilung anlegen" not in text
    for name in ("turnen_head", "trainer", "parent"):
        assert client_for(name).get("/verein/abteilungen/").status_code == 403


def test_department_create_and_edit(client_for):
    client = client_for("club_head")
    assert client.post("/verein/abteilungen/neu/", {"name": "Schwimmen", "short_name": "SW"}).status_code == 302
    department = Department.objects.get(name="Schwimmen")
    assert department.is_active and department.position == 3
    response = client.post(f"/verein/abteilungen/{department.pk}/bearbeiten/", {"name": "Schwimmen", "short_name": ""})
    assert response.status_code == 302
    department.refresh_from_db()
    assert department.is_active is False
    assert client_for("turnen_admin").get("/verein/abteilungen/neu/").status_code == 403
    edit_url = f"/verein/abteilungen/{department.pk}/bearbeiten/"
    assert client_for("turnen_admin").post(edit_url, {"name": "X"}).status_code == 403


def test_department_sort(client_for, turnen, athletics):
    client_for("club_head").post("/verein/abteilungen/sortieren/", {"down": turnen.pk})
    assert list(Department.objects.values_list("name", flat=True)) == ["Leichtathletik", "Turnen"]
    assert client_for("turnen_admin").post("/verein/abteilungen/sortieren/", {"down": turnen.pk}).status_code == 403


def test_department_branding_rights(client_for, turnen, athletics):
    url = f"/verein/abteilungen/{turnen.pk}/erscheinungsbild/"
    assert client_for("turnen_admin").get(url).status_code == 200
    assert client_for("club_admin").get(url).status_code == 200
    assert client_for("club_head").get(url).status_code == 403
    assert client_for("turnen_head").get(url).status_code == 403
    assert client_for("turnen_admin").get(f"/verein/abteilungen/{athletics.pk}/erscheinungsbild/").status_code == 403
    assert client_for("club_admin").get("/verein/abteilungen/999/erscheinungsbild/").status_code == 404


def test_department_branding_save(client_for, turnen, png_bytes):
    pictogram = Pictogram.objects.create(name="Lauf", image=ContentFile(png_bytes, name="lauf.png"))
    before = Club.load().branding_version
    response = client_for("turnen_admin").post(
        f"/verein/abteilungen/{turnen.pk}/erscheinungsbild/",
        {
            "display_name": "Turnabteilung",
            "pictogram": pictogram.pk,
            "light-primary": "#aa0000",
            "logo_light": SimpleUploadedFile("logo.webp", png_bytes, "image/png"),
        },
    )
    assert response.status_code == 302
    turnen.refresh_from_db()
    assert turnen.display_name == "Turnabteilung" and turnen.pictogram == pictogram
    assert turnen.colors == {"light": {"primary": "#aa0000"}} and turnen.logo_light
    assert Club.load().branding_version > before


def test_department_branding_hint_when_disabled(client_for, turnen):
    club = Club.load()
    club.allow_department_branding = False
    club.save()
    text = client_for("turnen_admin").get(f"/verein/abteilungen/{turnen.pk}/erscheinungsbild/").text
    assert "ausgeschaltet" in text


def test_department_branding_shows_approval_gap(client_for, users, turnen):
    users["club_head"].person.role_assignments.all().delete()
    users["turnen_head"].person.role_assignments.all().delete()
    text = client_for("turnen_admin").get(f"/verein/abteilungen/{turnen.pk}/erscheinungsbild/").text
    assert "In der Abteilung Turnen kann nicht jede Abrechnung freigegeben werden." in text


def test_department_branding_page_wraps_in_brand_class(client_for, turnen):
    text = client_for("turnen_admin").get(f"/verein/abteilungen/{turnen.pk}/erscheinungsbild/").text
    assert f'class="brand-dept-{turnen.pk}"' in text and f"/branding/abteilung/{turnen.pk}.css?v=" in text


# Piktogramme


def test_pictograms_rights_and_upload(client_for, png_bytes):
    assert client_for("club_head").get("/verein/piktogramme/").status_code == 403
    client = client_for("club_admin")
    assert client.get("/verein/piktogramme/").status_code == 200
    response = client.post(
        "/verein/piktogramme/", {"name": "Lauf", "image": SimpleUploadedFile("lauf.png", png_bytes, "image/png")}
    )
    assert response.status_code == 302
    pictogram = Pictogram.objects.get(name="Lauf")
    assert client.post(f"/verein/piktogramme/{pictogram.pk}/loeschen/").status_code == 302
    assert Pictogram.objects.exists()  # ohne Bestätigung erst die Rückfrage
    assert client.post(f"/verein/piktogramme/{pictogram.pk}/loeschen/", {"confirmed": "1"}).status_code == 302
    assert not Pictogram.objects.exists()


def test_pictograms_page_has_one_primary_button(client_for):
    text = client_for("club_admin").get("/verein/piktogramme/").text
    main = text[text.index("<main") : text.index("</main>")]
    assert main.count("btn-primary") == 1


def test_color_error_is_linked_to_field(client_for):
    text = client_for("club_admin").post("/verein/erscheinungsbild/", {"light-primary": "blau"}).text
    assert 'id="id_light-primary_error"' in text
    field = text[text.index('name="light-primary"') :]
    field = field[: field.index(">")]
    assert "id_light-primary_error" in field and 'aria-invalid="true"' in field


def test_pictogram_upload_rejects_svg(client_for):
    response = client_for("club_admin").post(
        "/verein/piktogramme/", {"name": "Böse", "image": SimpleUploadedFile("x.svg", b"<svg/>", "image/svg+xml")}
    )
    assert response.status_code == 200 and not Pictogram.objects.exists()


# Navigation


def test_navigation_entries(client_for, turnen):
    assert 'href="/verein/"' in client_for("club_head").get("/personen/", follow=True).text
    admin_text = client_for("turnen_admin").get(f"/personen/?abteilung={turnen.pk}", follow=True).text
    assert 'href="/verein/"' not in admin_text
    assert f'href="/verein/abteilungen/{turnen.pk}/erscheinungsbild/"' in admin_text
    trainer_text = client_for("trainer").get("/").text
    assert "/verein/" not in trainer_text


def test_home_shows_welcome_text(client_for):
    club = Club.load()
    club.welcome_text = "Schön, dass du da bist."
    club.save()
    assert "Schön, dass du da bist." in client_for("trainer").get("/").text


def test_mail_uses_brand_logo_and_department(db, turnen, png_bytes):
    from django.template.loader import render_to_string

    club = Club.load()
    club.name = "TSV Musterstadt"
    club.save()
    set_image(club, "logo_light", ContentFile(png_bytes, name="x.png"))
    html = render_to_string("accounts/email/invitation.html", {"club": Club.load(), "url": "https://x"})
    assert "https://portal.example.org/branding/logo/verein/light.png?v=" in html and "TSV Musterstadt" in html
    turnen.display_name = "Turnabteilung"
    turnen.save()
    html = render_to_string("accounts/email/invitation.html", {"club": Club.load(), "department": turnen})
    assert "Turnabteilung" in html


def test_pictogram_delete_dialog_warns_when_used(client_for, turnen, png_bytes):
    pictogram = Pictogram.objects.create(name="Lauf", image=ContentFile(png_bytes, name="lauf.png"))
    client = client_for("club_admin")
    assert "Wird verwendet von" not in client.get("/verein/piktogramme/").text
    turnen.pictogram = pictogram
    turnen.save()
    text = client.get("/verein/piktogramme/").text
    assert "Wird verwendet von: Turnen. Dort fällt das Piktogramm nach dem Löschen weg." in text


def test_page_loads_club_once(client_for, turnen, monkeypatch):
    """Je Anfrage wird der Verein nur einmal geladen (``services.current_club``), auch mit Abteilungsbranding."""
    calls = []
    original = Club.load.__func__

    def counting(cls):
        calls.append(1)
        return original(cls)

    client = client_for("club_admin")
    monkeypatch.setattr(Club, "load", classmethod(counting))
    for url in ("/", f"/verein/abteilungen/{turnen.pk}/erscheinungsbild/", "/verein/piktogramme/"):
        calls.clear()
        assert client.get(url).status_code == 200
        assert len(calls) == 1, url


def test_non_ascii_digits_are_harmless(client_for, turnen):
    """Unicode-Ziffern („²“) im Logo-Segment oder in ``loeschen``: 404 bzw. ignoriert statt Fehler 500."""
    client = client_for("club_admin")
    assert client.get("/branding/logo/%C2%B2/light.png").status_code == 404
    assert client.get("/verein/piktogramme/", {"loeschen": "²"}).status_code == 200
