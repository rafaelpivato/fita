import os
import runpy
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase


class UploadLimitSettingsTests(SimpleTestCase):
    def read_settings(self, **overrides):
        with tempfile.TemporaryDirectory() as root:
            with patch.dict(os.environ, {"FITA_DATA_DIR": root, "FITA_SECRET_KEY": "test-only", **overrides}, clear=True):
                return runpy.run_path(str(Path(__file__).resolve().parents[1] / "settings.py"))

    def test_large_source_defaults_and_composition_limit(self):
        settings = self.read_settings()
        self.assertEqual(settings["MAX_UPLOAD_BYTES"], 1024**3)
        self.assertEqual(settings["MAX_SOURCE_MS"], 3_600_000)
        self.assertEqual(settings["MAX_COMPOSITION_MS"], 120_000)
        self.assertEqual(settings["FILE_UPLOAD_MAX_MEMORY_SIZE"], 0)
        self.assertEqual(settings["ANALYSIS"]["transcription_timeout"], 3600)
        self.assertEqual(settings["DETECTOR_TIMEOUT"], 3600)

    def test_upload_limit_is_configurable_downward_but_bounded(self):
        settings = self.read_settings(FITA_MAX_UPLOAD_BYTES=str(700 * 1024**2),
                                      FITA_MAX_SOURCE_MS="900000")
        self.assertEqual(settings["MAX_UPLOAD_BYTES"], 700 * 1024**2)
        self.assertEqual(settings["MAX_SOURCE_MS"], 900_000)
        with self.assertRaisesRegex(ValueError, "FITA_MAX_UPLOAD_BYTES"):
            self.read_settings(FITA_MAX_UPLOAD_BYTES=str(1024**3 + 1))
        with self.assertRaisesRegex(ValueError, "FITA_MAX_SOURCE_MS"):
            self.read_settings(FITA_MAX_SOURCE_MS="3600001")
