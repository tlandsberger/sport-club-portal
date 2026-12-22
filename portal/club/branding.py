"""Branding von Verein und Abteilungen: Farben, Logos, Piktogramm und Name zur Laufzeit.

Die Farben liefert das Portal als eigene CSS-Datei mit den DaisyUI-Variablen (``/branding/verein.css``, je Abteilung
``/branding/abteilung/<pk>.css``), so bleibt die CSP ohne Inline-Styles. Alle Branding-URLs tragen
``?v=<Club.branding_version>``; jede Änderung erhöht die Version (``bump_version``), damit Browser lange cachen dürfen.

Was eine Abteilung nicht einstellt, übernimmt sie vom Verein. Ist das Abteilungsbranding beim Verein ausgeschaltet,
gilt überall das des Vereins; die Werte der Abteilungen bleiben gespeichert.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import F
from django.urls import reverse

from .images import ICON_NAMES, make_icons
from .models import Branding, Club, Department, Pictogram

COLOR_ROLES = ("primary", "secondary", "accent", "neutral", "base-100", "base-200", "base-300", "base-content")
# Farbrollen mit eigener Schriftfarbe (``--color-<rolle>-content``), die das Portal passend berechnet.
CONTENT_ROLES = ("primary", "secondary", "accent", "neutral")
MODES = ("light", "dark")
THEMES = {"light": "portal-light", "dark": "portal-dark"}
MODE_LABELS = {"light": "Hell", "dark": "Dunkel"}
ROLE_LABELS = {
    "primary": "Leitfarbe (primary)",
    "secondary": "Zweitfarbe (secondary)",
    "accent": "Akzentfarbe (accent)",
    "neutral": "Neutralfarbe (neutral)",
    "base-100": "Fläche (base-100)",
    "base-200": "Hintergrund (base-200)",
    "base-300": "Rahmen (base-300)",
    "base-content": "Schrift (base-content)",
}
# Standardfarben der Themes in portal/assets/app.css (für Platzhalter und die Kontrastprüfung).
DEFAULT_COLORS = {
    "light": {
        "primary": "#1d4ed8",
        "secondary": "#1e293b",
        "accent": "#0e7490",
        "neutral": "#1e293b",
        "base-100": "#ffffff",
        "base-200": "#f3f5f9",
        "base-300": "#e2e7ef",
        "base-content": "#1b1f27",
    },
    "dark": {
        "primary": "#60a5fa",
        "secondary": "#1e293b",
        "accent": "#22d3ee",
        "neutral": "#1e293b",
        "base-100": "#1b2230",
        "base-200": "#131923",
        "base-300": "#0d1118",
        "base-content": "#e5eaf2",
    },
}
MIN_CONTRAST = 4.5
DISABLED_CSS = "/* Abteilungsbranding ist ausgeschaltet. */"
LOGO_FIELDS = {"light": "logo_light", "dark": "logo_dark"}
HEX = re.compile(r"#[0-9a-f]{6}")
ICON_DIR = "branding/icons"
APP_ICON_DIR = "branding"


# Farben und Kontrast (WCAG 2.1)


def is_color(value: Any) -> bool:
    return isinstance(value, str) and HEX.fullmatch(value.lower()) is not None


def _luminance(color: str) -> float:
    def channel(value: int) -> float:
        c = value / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (int(color[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast_ratio(a: str, b: str) -> float:
    lighter, darker = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def content_color(hex: str) -> str:
    """Schwarz oder Weiß, je nachdem, was auf ``hex`` mehr Kontrast hat."""
    return "#000000" if contrast_ratio(hex, "#000000") >= contrast_ratio(hex, "#ffffff") else "#ffffff"


def clean_colors(colors: Any) -> dict[str, dict[str, str]]:
    """Nur bekannte Modi und Rollen mit gültigem Wert ``#rrggbb`` (klein geschrieben)."""
    result: dict[str, dict[str, str]] = {}
    if not isinstance(colors, dict):
        return result
    for mode in MODES:
        values = colors.get(mode)
        if not isinstance(values, dict):
            continue
        cleaned = {role: values[role].lower() for role in COLOR_ROLES if is_color(values.get(role))}
        if cleaned:
            result[mode] = cleaned
    return result


def _ratio_text(ratio: float) -> str:
    return f"{ratio:.1f}".replace(".", ",")


def contrast_warnings(colors: dict[str, dict[str, str]]) -> list[str]:
    """Warnungen bei zu wenig Kontrast (unter 4,5:1) der Schrift auf der Fläche. Fehlt einer der beiden Werte, zählt
    die Standardfarbe des Themes. Die vier Farbrollen brauchen keine Prüfung: Ihre Schriftfarbe (``content_color``,
    Schwarz oder Weiß) erreicht auf jeder Farbe mindestens 4,5:1."""
    warnings = []
    colors = clean_colors(colors)
    for mode in MODES:
        values = colors.get(mode, {})
        if "base-100" in values or "base-content" in values:
            base = values.get("base-100", DEFAULT_COLORS[mode]["base-100"])
            text = values.get("base-content", DEFAULT_COLORS[mode]["base-content"])
            ratio = contrast_ratio(base, text)
            if ratio < MIN_CONTRAST:
                warnings.append(
                    f"{MODE_LABELS[mode]}: Die Schrift hat auf der Fläche nur einen Kontrast von "
                    f"{_ratio_text(ratio)}:1 (mindestens 4,5:1)."
                )
    return warnings


def merged_colors(department: Department, *, club: Club | None = None) -> dict[str, dict[str, str]]:
    """Farben, wie sie in der Abteilung wirken: eigene über denen des Vereins. ``club``: bereits geladener Verein."""
    club_colors = clean_colors((club or Club.load()).colors)
    own = clean_colors(department.colors)
    return {mode: {**club_colors.get(mode, {}), **own.get(mode, {})} for mode in MODES}


# CSS


def _variables(values: dict[str, str]) -> str:
    parts = []
    for role in COLOR_ROLES:
        if role in values:
            parts.append(f"--color-{role}:{values[role]}")
            if role in CONTENT_ROLES:
                parts.append(f"--color-{role}-content:{content_color(values[role])}")
    return ";".join(parts)


def department_branding_enabled() -> bool:
    return Club.load().allow_department_branding


def css_for(department: Department | None) -> str:
    """CSS mit den gesetzten Farbrollen: für den Verein je Theme, für eine Abteilung im Container
    ``.brand-dept-<pk>``. Für den Verein zusätzlich die Masken der Piktogramme (``.pikto-<pk>``)."""
    club = Club.load()
    if department is not None and not club.allow_department_branding:
        return DISABLED_CSS
    owner: Branding = department if department is not None else club
    colors = clean_colors(owner.colors)
    rules = []
    for mode in MODES:
        if colors.get(mode):
            selector = f'[data-theme="{THEMES[mode]}"]'
            if department is not None:
                selector += f" .brand-dept-{department.pk}"
            rules.append(f"{selector}{{{_variables(colors[mode])}}}")
    if department is None:
        for pictogram in Pictogram.objects.exclude(image=""):
            url = pictogram_url(pictogram, club.branding_version)
            rules.append(f'.pikto-{pictogram.pk}::after{{mask-image:url("{url}")}}')
    return "\n".join(rules) + "\n" if rules else "/* Keine eigenen Farben. */\n"


# URLs und wirksames Branding


def _versioned(url: str, version: int | None = None) -> str:
    """URL mit Versions-Parameter; ``version`` mitgeben, wenn der Verein schon geladen ist (spart Abfragen)."""
    return f"{url}?v={Club.load().branding_version if version is None else version}"


def logo_url(owner: Branding, variant: str, version: int | None = None) -> str:
    scope = "verein" if isinstance(owner, Club) else str(owner.pk)
    return _versioned(reverse("branding_logo", args=[scope, variant]), version)


def pictogram_url(pictogram: Pictogram | int, version: int | None = None) -> str:
    """URL des Piktogramms (Objekt oder Primärschlüssel)."""
    pk = pictogram if isinstance(pictogram, int) else pictogram.pk
    return _versioned(reverse("branding_pictogram", args=[pk]), version)


def icon_url(name: str, version: int | None = None) -> str:
    return _versioned(reverse("branding_icon", args=[name]), version)


@dataclass(frozen=True)
class Brand:
    name: str
    logo_light_url: str
    logo_dark_url: str
    pictogram_url: str
    css_url: str
    css_class: str
    # Logos auf der Neutralfarbe (Seitenleiste, Kopfzeile, Anmeldung) je Theme: nach Helligkeit der Neutralfarbe.
    neutral_logo_light_theme_url: str = ""
    neutral_logo_dark_theme_url: str = ""


def _logos(owner: Branding, version: int) -> tuple[str, str]:
    light = logo_url(owner, "light", version) if owner.logo_light else ""
    dark = logo_url(owner, "dark", version) if owner.logo_dark else light
    return light, dark


def _neutral_logos(colors: dict[str, dict[str, str]], light: str, dark: str) -> tuple[str, str]:
    """Logo je Theme auf der Neutralfarbe: Ist sie dunkel (weiße Schrift), das Logo für dunkle Flächen, sonst das
    helle; fehlt das passende, das andere."""
    result = []
    for mode in MODES:
        neutral = colors.get(mode, {}).get("neutral", DEFAULT_COLORS[mode]["neutral"])
        on_dark = content_color(neutral) == "#ffffff"
        result.append((dark or light) if on_dark else (light or dark))
    return result[0], result[1]


def effective(department: Department | None, *, club: Club | None = None) -> Brand:
    """Wirksames Branding: Abteilung mit Rückfall auf den Verein für alles Ungesetzte; der Verein, wenn
    ``department`` fehlt oder das Abteilungsbranding ausgeschaltet ist. ``club``: bereits geladener Verein."""
    club = club or Club.load()
    version = club.branding_version
    club_light, club_dark = _logos(club, version)
    club_pictogram = pictogram_url(club.pictogram_id, version) if club.pictogram_id else ""
    club_name = club.display_name or club.name
    if department is None or not club.allow_department_branding:
        colors = clean_colors(club.colors)
        return Brand(
            club_name,
            club_light,
            club_dark,
            club_pictogram,
            _versioned(reverse("branding_club_css"), version),
            "",
            *_neutral_logos(colors, club_light, club_dark),
        )
    # Hat die Abteilung ein helles Logo, gelten ihre Logos (dunkel fällt auf ihr helles zurück); sonst die des
    # Vereins, ein eigenes dunkles Logo der Abteilung ersetzt dann nur das dunkle.
    if department.logo_light:
        light, dark = _logos(department, version)
    else:
        light = club_light
        dark = logo_url(department, "dark", version) if department.logo_dark else club_dark
    own = clean_colors(department.colors)
    club_colors = clean_colors(club.colors)
    colors = {mode: {**club_colors.get(mode, {}), **own.get(mode, {})} for mode in MODES}
    return Brand(
        department.display_name or f"{club_name} – {department.name}",
        light,
        dark,
        pictogram_url(department.pictogram_id, version) if department.pictogram_id else club_pictogram,
        _versioned(reverse("branding_department_css", args=[department.pk]), version),
        f"brand-dept-{department.pk}",
        *_neutral_logos(colors, light, dark),
    )


def print_logo(department: Department | None, *, club: Club) -> Any:
    """Logodatei für Gedrucktes (weißes Papier, also das helle Logo), aufgelöst wie ``effective``: das der Abteilung,
    sonst das des Vereins; ``None`` ohne Logo."""
    if department is not None and club.allow_department_branding and department.logo_light:
        return department.logo_light
    return club.logo_light or None


def theme_color(club: Club | None = None) -> str:
    """Farbe der Browserleiste und des App-Rahmens: Neutralfarbe des Vereins (hell)."""
    club = club or Club.load()
    return clean_colors(club.colors).get("light", {}).get("neutral", DEFAULT_COLORS["light"]["neutral"])


# Ändern


def bump_version() -> None:
    """Version des Brandings erhöhen; aufrufen bei jeder Änderung am Branding von Verein oder Abteilung."""
    Club.load()
    Club.objects.filter(pk=1).update(branding_version=F("branding_version") + 1)


def _delete_later(storage: Any, *names: str) -> None:
    """Dateien erst löschen, wenn die Änderung gespeichert ist; bei einem Fehler bleiben die alten erhalten."""
    names = tuple(name for name in names if name)
    if names:
        transaction.on_commit(lambda: [storage.delete(name) for name in names])


def _delete_file(owner: Branding | Pictogram, field: str) -> None:
    file = getattr(owner, field)
    if file:
        _delete_later(file.storage, file.name)


def set_image(owner: Branding, field: str, content: ContentFile | None) -> None:
    """Logo setzen (``content`` bereits mit ``images.normalize_upload`` geprüft) oder mit ``None`` entfernen."""
    if field not in LOGO_FIELDS.values():
        raise ValueError(field)
    _delete_file(owner, field)
    if content is None:
        setattr(owner, field, None)
    else:
        getattr(owner, field).save(f"{field.replace('_', '-')}-{uuid.uuid4().hex[:8]}.png", content, save=False)
    owner.save(update_fields=[field])
    bump_version()


def set_colors(owner: Branding, colors: dict[str, dict[str, str]]) -> None:
    owner.colors = clean_colors(colors)
    owner.save(update_fields=["colors"])
    bump_version()


def _icon_dir(app_icon_name: str) -> str:
    """Ordner der erzeugten Icons je App-Icon (``branding/icons/<Name des App-Icons>``): Neue Icons überschreiben
    nichts, die alten verschwinden nach dem Speichern."""
    return f"{ICON_DIR}/{Path(app_icon_name).stem}"


def set_app_icon(club: Club, content: ContentFile | None) -> None:
    """App-Icon setzen und daraus Favicon und App-Icons erzeugen; ``None`` entfernt alles.

    Die Dateien werden erst geschrieben, wenn die Änderung gespeichert ist (``on_commit``): Wird die Transaktion
    zurückgerollt, bleiben keine verwaisten Dateien liegen. Die alten verschwinden ebenfalls erst danach."""
    data = content.read() if content is not None else None
    icons = make_icons(data) if data is not None else {}
    if club.app_icon:
        old_dir = _icon_dir(club.app_icon.name)
        _delete_later(default_storage, *(f"{old_dir}/{name}" for name in ICON_NAMES))
    _delete_file(club, "app_icon")
    if data is None:
        club.app_icon = None
    else:
        name = f"{APP_ICON_DIR}/app-icon-{uuid.uuid4().hex[:8]}.png"
        club.app_icon.name = name
        files = {name: data, **{f"{_icon_dir(name)}/{icon}": png for icon, png in icons.items()}}
        transaction.on_commit(lambda: _write_files(files))
    club.save(update_fields=["app_icon"])
    bump_version()


def _write_files(files: dict[str, bytes]) -> None:
    for name, data in files.items():
        default_storage.save(name, ContentFile(data))


def icon_path(name: str) -> str | None:
    """Speicherpfad eines erzeugten Icons, wenn es das Icon gibt."""
    club = Club.load()
    if name not in ICON_NAMES or not club.app_icon:
        return None
    path = f"{_icon_dir(club.app_icon.name)}/{name}"
    return path if default_storage.exists(path) else None


def save_pictogram(name: str, content: ContentFile, *, pictogram: Pictogram | None = None) -> Pictogram:
    from portal.core import ordering

    with transaction.atomic():
        if pictogram is None:
            pictogram = Pictogram(name=name, position=ordering.next_position(Pictogram, "position"))
        else:
            _delete_file(pictogram, "image")
            pictogram.name = name
        pictogram.image.save(f"pikto-{uuid.uuid4().hex[:8]}.png", content, save=False)
        pictogram.save()
    bump_version()
    return pictogram


def pictogram_usage(pictogram: Pictogram, *, club: Club | None = None) -> list[str]:
    """Wer das Piktogramm nutzt: „Verein“ und die Namen der Abteilungen. ``club``: bereits geladener Verein."""
    club = club or Club.load()
    users = ["Verein"] if club.pictogram_id == pictogram.pk else []
    return users + [str(department) for department in pictogram.departments.all()]


def delete_pictogram(pictogram: Pictogram) -> None:
    """Piktogramm löschen; Verein und Abteilungen, die es nutzen, haben danach keins mehr."""
    with transaction.atomic():
        _delete_file(pictogram, "image")
        pictogram.delete()
        bump_version()
