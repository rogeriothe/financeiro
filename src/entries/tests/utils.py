from __future__ import annotations

import shutil
import tempfile

from django.test import override_settings

TEST_STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    # Sem manifesto: os testes não dependem de `collectstatic`.
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}


class TempMediaMixin:
    """Isola os arquivos gravados pelos testes em um MEDIA_ROOT temporário."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._temp_media = tempfile.mkdtemp(prefix="inbox-test-media-")
        cls._media_override = override_settings(
            MEDIA_ROOT=cls._temp_media,
            STORAGES=TEST_STORAGES,
        )
        cls._media_override.enable()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls) -> None:
        super().tearDownClass()
        cls._media_override.disable()
        shutil.rmtree(cls._temp_media, ignore_errors=True)
