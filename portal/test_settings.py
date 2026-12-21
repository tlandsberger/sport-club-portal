"""Einstellungen für pytest: setzt die nötigen Umgebungsvariablen und übernimmt sonst alles aus settings.py."""

import os
import tempfile
from pathlib import Path

os.environ.setdefault("PORTAL_SECRET_KEY", "test-secret-key")
os.environ.setdefault("PORTAL_DATA_DIR", tempfile.mkdtemp(prefix="portal-test-"))
os.environ.setdefault("PORTAL_BASE_URL", "https://portal.example.org")
os.environ.setdefault("PORTAL_ALLOWED_HOSTS", "testserver,portal.example.org")

from portal.settings import *  # noqa: F403

# Eigenes, vorhandenes Verzeichnis für collectstatic: WhiteNoise warnt sonst bei jeder Anfrage, wenn
# ``staticfiles/`` (noch) fehlt.
STATIC_ROOT = Path(tempfile.mkdtemp(prefix="portal-test-static-"))
