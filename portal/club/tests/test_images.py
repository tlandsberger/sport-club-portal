from io import BytesIO

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from portal.club import images
from portal.club.images import ICON_NAMES, make_icons, normalize_upload


def _image_bytes(fmt, size=(64, 48), mode="RGB", **save_args):
    buffer = BytesIO()
    Image.new(mode, size, (200, 30, 30) if mode == "RGB" else (200, 30, 30, 128)).save(buffer, format=fmt, **save_args)
    return buffer.getvalue()


def test_normalize_rejects_svg():
    with pytest.raises(ValidationError):
        normalize_upload(SimpleUploadedFile("x.svg", b"<svg onload='x'/>", "image/svg+xml"))


def test_normalize_rejects_gif_and_garbage():
    with pytest.raises(ValidationError):
        normalize_upload(SimpleUploadedFile("x.gif", _image_bytes("GIF"), "image/gif"))
    with pytest.raises(ValidationError):
        normalize_upload(SimpleUploadedFile("x.png", b"\x89PNG kaputt", "image/png"))


def test_normalize_rejects_too_large_file(settings):
    big = SimpleUploadedFile("x.png", b"0" * (5 * 1024 * 1024 + 1), "image/png")
    with pytest.raises(ValidationError):
        normalize_upload(big)


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WEBP"])
def test_normalize_accepts_raster_and_reencodes_png(fmt):
    result = normalize_upload(SimpleUploadedFile(f"x.{fmt.lower()}", _image_bytes(fmt), f"image/{fmt.lower()}"))
    image = Image.open(BytesIO(result.read()))
    assert image.format == "PNG" and image.size == (64, 48)
    assert result.name.endswith(".png")


def test_normalize_scales_down_and_keeps_alpha():
    upload = SimpleUploadedFile("x.png", _image_bytes("PNG", size=(2048, 1024), mode="RGBA"), "image/png")
    image = Image.open(BytesIO(normalize_upload(upload, max_px=512).read()))
    assert image.size == (512, 256) and image.mode == "RGBA"


def test_normalize_strips_metadata():
    exif = Image.Exif()
    exif[0x010F] = "Kamerahersteller"
    upload = SimpleUploadedFile("x.jpg", _image_bytes("JPEG", exif=exif), "image/jpeg")
    image = Image.open(BytesIO(normalize_upload(upload).read()))
    assert not image.getexif() and "exif" not in image.info


def test_make_icons_sizes(png_bytes):
    icons = make_icons(png_bytes)
    assert Image.open(BytesIO(icons["icon-512.png"])).size == (512, 512)


def test_make_icons_all_names_and_sizes(png_bytes):
    icons = make_icons(png_bytes)
    assert set(icons) == set(ICON_NAMES)
    sizes = {name: Image.open(BytesIO(data)).size for name, data in icons.items()}
    assert sizes == {
        "favicon-32.png": (32, 32),
        "apple-touch-icon.png": (180, 180),
        "icon-192.png": (192, 192),
        "icon-512.png": (512, 512),
        "icon-maskable-512.png": (512, 512),
    }


def test_maskable_icon_has_white_border(png_bytes):
    maskable = Image.open(BytesIO(make_icons(png_bytes)["icon-maskable-512.png"])).convert("RGB")
    assert maskable.getpixel((5, 5)) == (255, 255, 255)
    assert maskable.getpixel((256, 256)) == (29, 78, 216)


def test_pixel_limit_is_16_megapixels(monkeypatch):
    assert images.MAX_PIXELS == 16_000_000
    monkeypatch.setattr(images, "MAX_PIXELS", 64 * 48 - 1)
    with pytest.raises(ValidationError):
        normalize_upload(SimpleUploadedFile("x.png", _image_bytes("PNG"), "image/png"))
