from io import BytesIO

import pytest
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from PIL import Image

from portal.club.branding import (
    COLOR_ROLES,
    bump_version,
    content_color,
    contrast_ratio,
    contrast_warnings,
    css_for,
    effective,
    set_colors,
    set_image,
)
from portal.club.models import Club, Pictogram
from portal.club.services import approval_gaps
from portal.people.models import Person, RoleKind
from portal.people.services import assign_role


def test_color_roles():
    assert COLOR_ROLES == (
        "primary",
        "secondary",
        "accent",
        "neutral",
        "base-100",
        "base-200",
        "base-300",
        "base-content",
    )


def test_contrast_ratio_black_white():
    assert round(contrast_ratio("#000000", "#ffffff"), 1) == 21.0


def test_contrast_ratio_is_symmetric_and_one_for_same_color():
    assert contrast_ratio("#1d4ed8", "#ffffff") == contrast_ratio("#ffffff", "#1d4ed8")
    assert contrast_ratio("#777777", "#777777") == 1.0


def test_content_color_picks_better():
    assert content_color("#1d4ed8") == "#ffffff" and content_color("#fde68a") == "#000000"


def test_contrast_warning_for_light_base_content():
    assert contrast_warnings({"light": {"base-100": "#ffffff", "base-content": "#dddddd"}})


def test_no_contrast_warning_for_good_colors():
    assert contrast_warnings({"light": {"primary": "#1d4ed8", "base-100": "#ffffff", "base-content": "#111111"}}) == []


def test_contrast_warning_uses_theme_default_for_missing_partner():
    # Dunkle Schrift auf der dunklen Standardfläche des dunklen Themes
    warnings = contrast_warnings({"dark": {"base-content": "#222222"}})
    assert len(warnings) == 1 and "Dunkel" in warnings[0]


def test_css_contains_only_set_roles(db):
    club = Club.load()
    club.colors = {"light": {"primary": "#123456"}}
    club.save()
    css = css_for(None)
    assert "--color-primary:#123456" in css and "--color-secondary" not in css


def test_css_club_has_content_color_and_both_themes(db):
    club = Club.load()
    club.colors = {"light": {"primary": "#123456"}, "dark": {"primary": "#fde68a", "base-100": "#000000"}}
    club.save()
    css = css_for(None)
    assert '[data-theme="portal-light"]{--color-primary:#123456;--color-primary-content:#ffffff}' in css
    assert '[data-theme="portal-dark"]{' in css and "--color-primary-content:#000000" in css
    assert "--color-base-100:#000000" in css and "--color-base-100-content" not in css


def test_css_ignores_invalid_values(db):
    club = Club.load()
    club.colors = {"light": {"primary": "red;}body{display:none", "unknown": "#ffffff"}}
    club.save()
    assert "display" not in css_for(None) and "unknown" not in css_for(None)


def test_css_department_is_scoped(db, turnen):
    turnen.colors = {"light": {"accent": "#00ff00"}, "dark": {"accent": "#003300"}}
    turnen.save()
    css = css_for(turnen)
    assert f'[data-theme="portal-light"] .brand-dept-{turnen.pk}{{--color-accent:#00ff00' in css
    assert f'[data-theme="portal-dark"] .brand-dept-{turnen.pk}{{--color-accent:#003300' in css


def test_css_club_contains_pictogram_masks(db, png_bytes):
    pictogram = Pictogram.objects.create(name="Lauf", image=ContentFile(png_bytes, name="lauf.png"))
    css = css_for(None)
    assert f".pikto-{pictogram.pk}::after" in css and f"/branding/piktogramme/{pictogram.pk}.png?v=" in css


def test_department_branding_disabled_falls_back(db, turnen, png_bytes):
    turnen.colors = {"light": {"primary": "#ff0000"}}
    turnen.save()
    club = Club.load()
    club.allow_department_branding = False
    club.save()
    assert css_for(turnen).startswith("/* Abteilungsbranding ist ausgeschaltet.")
    assert effective(turnen).name == club.name
    turnen.refresh_from_db()
    assert turnen.colors["light"]["primary"] == "#ff0000"


def test_disabled_department_branding_uses_club_logo(db, turnen, png_bytes):
    club = Club.load()
    set_image(club, "logo_light", ContentFile(png_bytes, name="x.png"))
    set_image(turnen, "logo_light", ContentFile(png_bytes, name="x.png"))
    turnen.display_name = "Turnen im TSV"
    turnen.save()
    assert "/branding/logo/" + str(turnen.pk) + "/light.png" in effective(turnen).logo_light_url
    club.refresh_from_db()
    club.allow_department_branding = False
    club.save()
    brand = effective(turnen)
    assert "/branding/logo/verein/light.png" in brand.logo_light_url
    assert brand.css_class == "" and brand.name == club.name
    turnen.refresh_from_db()
    assert turnen.logo_light and turnen.display_name == "Turnen im TSV"


def test_effective_club(db):
    club = Club.load()
    club.name = "TSV Musterstadt"
    club.save()
    brand = effective(None)
    assert brand.name == "TSV Musterstadt"
    assert brand.logo_light_url == "" and brand.logo_dark_url == ""
    assert brand.css_url == f"/branding/verein.css?v={club.branding_version}" and brand.css_class == ""


def test_effective_department_falls_back_to_club(db, turnen, png_bytes):
    club = Club.load()
    club.name = "TSV Musterstadt"
    club.save()
    set_image(club, "logo_light", ContentFile(png_bytes, name="x.png"))
    brand = effective(turnen)
    assert brand.name == "TSV Musterstadt – Turnen"
    assert "/branding/logo/verein/light.png" in brand.logo_light_url
    # Ohne dunkles Logo gilt das helle auch im dunklen Modus
    assert "/branding/logo/verein/light.png" in brand.logo_dark_url
    assert brand.css_url.startswith(f"/branding/abteilung/{turnen.pk}.css?v=")
    assert brand.css_class == f"brand-dept-{turnen.pk}"


def test_effective_department_own_values(db, turnen, png_bytes):
    pictogram = Pictogram.objects.create(name="Lauf", image=ContentFile(png_bytes, name="lauf.png"))
    turnen.display_name = "Turnabteilung"
    turnen.pictogram = pictogram
    turnen.save()
    set_image(turnen, "logo_dark", ContentFile(png_bytes, name="x.png"))
    brand = effective(turnen)
    assert brand.name == "Turnabteilung"
    assert f"/branding/piktogramme/{pictogram.pk}.png" in brand.pictogram_url
    # Ein dunkles Logo allein ersetzt nicht das helle des Vereins
    assert brand.logo_light_url == ""
    assert f"/branding/logo/{turnen.pk}/dark.png" in brand.logo_dark_url


def test_bump_version(db):
    before = Club.load().branding_version
    bump_version()
    assert Club.load().branding_version == before + 1


def test_set_image_and_colors_bump_version(db, turnen, png_bytes):
    before = Club.load().branding_version
    set_image(turnen, "logo_light", ContentFile(png_bytes, name="x.png"))
    set_colors(turnen, {"light": {"primary": "#123456"}})
    assert Club.load().branding_version == before + 2
    turnen.refresh_from_db()
    assert turnen.colors == {"light": {"primary": "#123456"}}
    assert Image.open(BytesIO(turnen.logo_light.read())).format == "PNG"


def test_set_image_none_removes_file_after_commit(db, png_bytes, django_capture_on_commit_callbacks):
    club = Club.load()
    set_image(club, "logo_light", ContentFile(png_bytes, name="x.png"))
    storage, name = club.logo_light.storage, club.logo_light.name
    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        set_image(club, "logo_light", None)
    club.refresh_from_db()
    # Erst nach dem Speichern verschwindet die alte Datei
    assert not club.logo_light and storage.exists(name)
    for callback in callbacks:
        callback()
    assert not storage.exists(name)


def test_new_app_icon_keeps_old_icons_until_commit(db, png_bytes, django_capture_on_commit_callbacks):
    from portal.club.branding import icon_path, set_app_icon

    club = Club.load()
    with django_capture_on_commit_callbacks(execute=True):
        set_app_icon(club, ContentFile(png_bytes, name="x.png"))
    old = icon_path("icon-192.png")
    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        set_app_icon(club, ContentFile(png_bytes, name="y.png"))
    # Vor dem Speichern: alte Icons noch da, neue noch nicht geschrieben
    assert old and default_storage.exists(old) and icon_path("icon-192.png") is None
    for callback in callbacks:
        callback()
    new = icon_path("icon-192.png")
    assert new and new != old
    assert not default_storage.exists(old) and default_storage.exists(new)


def test_app_icon_rollback_leaves_no_files(db, png_bytes, settings, tmp_path):
    from pathlib import Path

    from django.db import transaction

    from portal.club.branding import set_app_icon

    settings.MEDIA_ROOT = tmp_path / "media"
    club = Club.load()
    with pytest.raises(RuntimeError), transaction.atomic():
        set_app_icon(club, ContentFile(png_bytes, name="x.png"))
        raise RuntimeError("Fehler nach dem Speichern")
    assert not [p for p in Path(settings.MEDIA_ROOT).rglob("*") if p.is_file()]
    club.refresh_from_db()
    assert not club.app_icon


def test_role_content_colour_always_has_enough_contrast():
    """Begründung, warum ``contrast_warnings`` die Farbrollen nicht prüft: Schwarz oder Weiß reicht immer."""
    from portal.club.branding import MIN_CONTRAST

    for r in range(0, 256, 15):
        for g in range(0, 256, 15):
            for b in range(0, 256, 15):
                color = f"#{r:02x}{g:02x}{b:02x}"
                assert contrast_ratio(color, content_color(color)) >= MIN_CONTRAST, color


def test_merged_colors_uses_given_club(db, turnen, django_assert_num_queries):
    from portal.club.branding import merged_colors

    club = Club.load()
    with django_assert_num_queries(0):
        merged_colors(turnen, club=club)


def test_neutral_logos_follow_neutral_brightness(db, png_bytes):
    club = Club.load()
    set_image(club, "logo_light", ContentFile(png_bytes, name="x.png"))
    set_image(club, "logo_dark", ContentFile(png_bytes, name="y.png"))
    # Standard: Neutralfarbe in beiden Themes dunkel → Logo für dunkle Flächen
    brand = effective(None)
    assert "/verein/dark.png" in brand.neutral_logo_light_theme_url
    assert "/verein/dark.png" in brand.neutral_logo_dark_theme_url
    club.refresh_from_db()
    club.colors = {"light": {"neutral": "#f0f0f0"}}
    club.save()
    brand = effective(None)
    assert "/verein/light.png" in brand.neutral_logo_light_theme_url
    assert "/verein/dark.png" in brand.neutral_logo_dark_theme_url


def test_neutral_logo_falls_back_to_light(db, png_bytes):
    set_image(Club.load(), "logo_light", ContentFile(png_bytes, name="x.png"))
    brand = effective(None)
    assert "/verein/light.png" in brand.neutral_logo_light_theme_url


def test_department_name_without_display_name(db, turnen):
    club = Club.load()
    club.name = "TSV Musterstadt"
    club.save()
    assert effective(turnen).name == "TSV Musterstadt – Turnen"
    club.allow_department_branding = False
    club.save()
    assert effective(turnen).name == "TSV Musterstadt"


def test_css_for_club_queries_do_not_grow_with_pictograms(db, png_bytes, django_assert_max_num_queries):
    for index in range(5):
        Pictogram.objects.create(name=f"P{index}", image=ContentFile(png_bytes, name=f"p{index}.png"))
    Club.load()
    with django_assert_max_num_queries(2):
        css = css_for(None)
    assert css.count(".pikto-") == 5


# Freigaben


def _head(department, *, self_approval=False, first_name="Hanna"):
    person = Person.objects.create(first_name=first_name, last_name="Muster")
    return assign_role(person, RoleKind.DEPARTMENT_HEAD, department, by=None, allows_self_approval=self_approval)


def test_approval_gaps(db, turnen, athletics):
    # kein Leiter → Lücke
    assert approval_gaps() == [turnen, athletics]
    # ein Leiter ohne Häkchen → Lücke
    first = _head(turnen)
    assert turnen in approval_gaps()
    # mit Häkchen → keine
    first.allows_self_approval = True
    first.save()
    assert turnen not in approval_gaps()
    # zwei Leiter → keine
    _head(athletics, first_name="Ben")
    _head(athletics, first_name="Bea")
    assert approval_gaps() == []
    # Vereinsleiter vorhanden → keine
    turnen.roles.all().delete()
    assert approval_gaps() == [turnen]
    assign_role(Person.objects.create(first_name="Clara", last_name="Muster"), RoleKind.CLUB_HEAD, None, by=None)
    assert approval_gaps() == []


def test_approval_gaps_ignores_inactive_departments(db, turnen):
    turnen.is_active = False
    turnen.save()
    assert approval_gaps() == []


@pytest.mark.parametrize("role", COLOR_ROLES)
def test_every_role_ends_up_in_css(db, role):
    club = Club.load()
    club.colors = {"light": {role: "#abcdef"}}
    club.save()
    assert f"--color-{role}:#abcdef" in css_for(None)


def test_approval_gaps_single_query(db, turnen, athletics, django_assert_num_queries):
    from portal.club.models import Department

    for index in range(5):
        Department.objects.create(name=f"Abteilung {index}", position=10 + index)
    with django_assert_num_queries(2):
        gaps = approval_gaps()
    assert len(gaps) == 7


# Piktogramme: wer nutzt sie, Löschen


def test_pictogram_usage_and_delete(db, turnen, png_bytes):
    from portal.club.branding import delete_pictogram, pictogram_usage

    pictogram = Pictogram.objects.create(name="Lauf", image=ContentFile(png_bytes, name="lauf.png"))
    assert pictogram_usage(pictogram) == []
    club = Club.load()
    club.pictogram = pictogram
    club.save()
    turnen.pictogram = pictogram
    turnen.save()
    assert pictogram_usage(pictogram) == ["Verein", "Turnen"]
    assert list(pictogram.departments.all()) == [turnen] and list(pictogram.clubs.all()) == [club]
    delete_pictogram(pictogram)
    turnen.refresh_from_db()
    club.refresh_from_db()
    assert turnen.pictogram is None and club.pictogram is None


def test_delete_pictogram_is_atomic(db, png_bytes, monkeypatch):
    from portal.club import branding

    pictogram = Pictogram.objects.create(name="Lauf", image=ContentFile(png_bytes, name="lauf.png"))
    version = Club.load().branding_version

    def boom():
        raise RuntimeError("kaputt")

    monkeypatch.setattr(branding, "bump_version", boom)
    pk = pictogram.pk
    with pytest.raises(RuntimeError):
        branding.delete_pictogram(pictogram)
    assert Pictogram.objects.filter(pk=pk).exists()
    assert Club.load().branding_version == version
