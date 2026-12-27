"""M6 catalog contract, permissions and immutable original integration."""
import hashlib
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TransactionTestCase, override_settings

from . import catalog, jobs, media, music
from .models import MusicAsset, Job
from .test_media import fixture, content


class CatalogTests(TransactionTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        settings = override_settings(DATA_DIR=self.root)
        settings.enable()
        self.addCleanup(settings.disable)
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(get_user_model().objects.create_user(username="catalog-owner", password="not-a-secret"))
        self.csrf = self.client.get("/api/session").json()["csrf"]

    def post(self, url, data):
        return self.client.post(url, data, content_type="application/json", HTTP_X_CSRFTOKEN=self.csrf)

    def test_manifest_preview_and_search(self):
        self.assertEqual(Client().get("/api/music/catalog").status_code, 401)
        tracks = self.client.get("/api/music/catalog").json()["tracks"]
        self.assertEqual({t["metadata"]["mood"] for t in tracks}, set(catalog.MOODS))
        self.assertFalse(MusicAsset.objects.exists())
        self.assertEqual(len(catalog.listing("gentle", "calm")), 1)
        self.assertEqual(catalog.listing("missing"), [])
        self.assertEqual(len(catalog.listing("Brazilian funk", "party")), 1)
        self.assertEqual(len(catalog.listing("hip-hop", "urban")), 1)
        self.assertEqual(len(tracks), 11)
        for track in tracks:
            self.assertIsNone(track["music_id"])
            entry = catalog.find(track["id"])
            audio = catalog.file_for(entry)
            self.assertEqual(hashlib.sha256(audio.read_bytes()).hexdigest(), track["sha256"])
            self.assertEqual(audio.stat().st_size, track["size_bytes"])
            self.assertAlmostEqual(music.probe(audio)["duration_ms"], track["duration_ms"], delta=50)
            preview = "/api/music/catalog/" + track["id"] + "/preview"
            self.assertEqual(Client().get(preview).status_code, 401)
            response = self.client.get(preview, HTTP_RANGE="bytes=0-63")
            self.assertEqual(response.status_code, 206)
            self.assertEqual(async_to_sync(content)(response), audio.read_bytes()[:64])
        self.assertEqual(self.client.get("/api/music/catalog/unknown/preview").status_code, 404)

    def test_import_permission_idempotence_and_render(self):
        track = catalog.listing()[0]
        endpoint = "/api/music/catalog/" + track["id"] + "/import"
        self.assertEqual(Client().post(endpoint, {"authorized": True}, content_type="application/json").status_code, 401)
        self.assertEqual(self.client.post(endpoint, {"authorized": True}, content_type="application/json").status_code, 403)
        for invalid in (False, "true", 1, None):
            self.assertEqual(self.post(endpoint, {"authorized": invalid}).status_code, 400)
        self.assertFalse(MusicAsset.objects.exists())
        first = self.post(endpoint, {"authorized": True})
        self.assertEqual(first.status_code, 201, first.content)
        asset = first.json()
        self.assertEqual(self.post(endpoint, {"authorized": True}).json()["id"], asset["id"])
        self.assertEqual(MusicAsset.objects.count(), 1)
        self.assertEqual(catalog.listing()[0]["music_id"], asset["id"])
        self.assertEqual(asset["sha256"], track["sha256"])
        self.assertEqual(asset["metadata"], track["metadata"])
        self.assertEqual(music.library(mood=track["metadata"]["mood"])[0]["id"], asset["id"])
        self.assertEqual(music.library("unknown"), [])
        self.assertEqual(self.client.get("/api/music?q=missing").json()["music"], [])
        # Use a synthetic silent video and an authorized bundled track in an actual export.
        collection = media.create_collection("Catalog test")
        project = media.create_project(collection["id"], "Project")
        source = media.import_source(project["id"], SimpleUploadedFile("test.mp4", fixture(self.root/"test.mp4", "red")))
        edit = media.create_composition(project["id"], "Music test",
            [{"source_id": source["id"], "start_ms": 0, "end_ms": 750}],
            {"background": {"music_id": asset["id"], "gain_db": -12}})
        receipt = media.queue_rendition(edit["id"], "export")
        jobs.process_job.call_local(receipt["id"])
        job = Job.objects.get(pk=receipt["id"])
        self.assertEqual(job.state, Job.State.SUCCEEDED, job.error)
        self.assertTrue(media.probe(jobs.artifact_dir(job.id)/"export.mp4")["has_audio"])
        self.assertEqual(hashlib.sha256(music.path(asset["id"]).read_bytes()).hexdigest(), track["sha256"])

    def test_hash_mismatch_and_owner_metadata(self):
        track = catalog.find(catalog.listing()[0]["id"])
        with patch("fita.core.catalog.find", return_value=dict(track, sha256="0"*64)):
            with self.assertRaises(media.MediaError):
                catalog.import_track(track["id"], True)
        self.assertFalse(MusicAsset.objects.exists())
        self.assertFalse(list((self.root/"music").glob("*")))
        metadata = {"creator": "Owner", "permissions": "Own recording", "bpm": 100,
                    "tags": ["warm"], "source_url": "https://example.com/source", "mood": "neutral",
                    "genre": "Indie", "energy": 3}
        response = self.client.post("/api/music", {"file": SimpleUploadedFile("audio.mp3", catalog.file_for(track).read_bytes()),
            "authorized": "true", "metadata": json.dumps(metadata)}, HTTP_X_CSRFTOKEN=self.csrf)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()["metadata"], {"origin": "owner_upload", **metadata})
        self.assertEqual(music.library("warm")[0]["id"], response.json()["id"])
        for invalid in ({"origin":"bundled_generated"}, {"source_url":"javascript:alert(1)"}, {"bpm":True}, {"energy":True}, {"energy":6}, {"genre":"x"*81}, {"tags":[""]}):
            with self.assertRaises(media.MediaError):
                catalog.owner_metadata(invalid)
