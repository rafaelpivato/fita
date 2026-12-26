from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings

from . import analysis, media
from .models import AssetAnalysis, Collection, Job, Project, SourceAsset


class ProjectLanguageTests(TestCase):
    def setUp(self):
        self.collection = Collection.objects.create(name="Projects")
        self.project = Project.objects.create(collection=self.collection, name="English video")
        self.source = SourceAsset.objects.create(project=self.project, name="clip.mov",
            size_bytes=5, sha256="0"*64, mime_type="video/mp4", duration_ms=2000,
            width=160, height=90, has_audio=True)

    def queue(self, **kwargs):
        return analysis.queue_analysis(self.source.pk, **kwargs)

    def finish(self, receipt, state="succeeded"):
        Job.objects.filter(pk=receipt["job_id"]).update(state=state)

    def assert_choice(self, receipt, language, origin):
        self.assertEqual(receipt["language_requested"], language)
        self.assertEqual(receipt["language_origin"], origin)
        self.assertEqual(receipt["profile"]["transcription_language"], language)
        self.assertEqual(receipt["profile"]["transcription_language_origin"], origin)

    def test_project_default_and_immutable_reanalysis_inheritance(self):
        self.assertEqual(self.project.transcription_language, "auto")
        original = self.queue(initial=True)
        self.assert_choice(original, "auto", "project")
        media.update_project(self.project.pk, transcription_language="pt-BR")
        # The queued profile stays immutable even if the preference changes.
        self.assertEqual(self.queue()["id"], original["id"])
        self.assert_choice(self.queue(), "auto", "project")
        with self.assertRaisesRegex(analysis.AnalysisError, "already queued"):
            self.queue(language="project")
        self.finish(original)
        second = self.queue()
        self.assert_choice(second, "pt", "project")
        self.finish(second)
        media.update_project(self.project.pk, transcription_language="en")
        third = self.queue()
        self.assert_choice(third, "en", "project")
        self.assertEqual(AssetAnalysis.objects.get(pk=original["id"]).profile["transcription_language"], "auto")
        self.assertEqual(AssetAnalysis.objects.get(pk=second["id"]).profile["transcription_language"], "pt")

    def test_per_video_override_persists_and_project_reset(self):
        media.update_project(self.project.pk, transcription_language="en")
        first = self.queue(language="pt")
        self.assert_choice(first, "pt", "source")
        self.finish(first)
        media.update_project(self.project.pk, transcription_language="auto")
        second = self.queue()
        self.assert_choice(second, "pt", "source")
        self.finish(second)
        # Auto is an explicit override even when it matches the project.
        third = self.queue(language="auto")
        self.assert_choice(third, "auto", "source")
        self.finish(third)
        media.update_project(self.project.pk, transcription_language="en")
        fourth = self.queue()
        self.assert_choice(fourth, "auto", "source")
        self.finish(fourth)
        inherited = self.queue(language="project")
        self.assert_choice(inherited, "en", "project")
        with self.assertRaisesRegex(analysis.AnalysisError, "already queued"):
            self.queue(language="en")  # Same effective language, different origin.
        self.finish(inherited)
        media.update_project(self.project.pk, transcription_language="pt")
        self.assert_choice(self.queue(), "pt", "project")

    def test_legacy_profile_and_failed_job_retry(self):
        old = AssetAnalysis.objects.create(source=self.source, number=1, profile={"transcription_language":"en"},
            result={"transcript":{"status":"completed","language":"en","segments":[]}})
        Job.objects.create(analysis=old, state="succeeded", kind="source_analysis")
        self.assertEqual(analysis.transcript_page(old.pk)["language_origin"],"source")
        media.update_project(self.project.pk, transcription_language="pt")
        fresh = self.queue()
        self.assert_choice(fresh, "en", "source")
        self.finish(fresh, "failed")
        from . import jobs
        # Retry the same job, as opposed to a new immutable analysis, preserves profile.
        retry = jobs.retry(fresh["job_id"])
        self.assertEqual(retry["profile"]["transcription_language"],"en")
        self.assertEqual(retry["analysis_id"],fresh["id"])

    def test_import_and_reference_follow_destination_project(self):
        with TemporaryDirectory() as directory, override_settings(DATA_DIR=Path(directory)):
            media.update_project(self.project.pk, transcription_language="en")
            with patch("fita.core.media.probe", return_value={"duration_ms":2000,"width":160,
                    "height":90,"mime_type":"video/mp4","has_audio":True}):
                original = media.import_source(self.project.pk, SimpleUploadedFile("speech.mov",b"test-video"))
            self.assert_choice(original["analysis"], "en", "project")
            other = media.create_project(self.collection.pk, "Portuguese", "pt-BR")
            reused = media.reuse_source(other["id"], original["id"])
            self.assert_choice(reused["analysis"], "pt", "project")
            self.assertEqual(reused["original_asset_id"], original["id"])
            self.assertEqual(media.source_path(reused["id"]), media.source_path(original["id"]))

    def test_web_create_update_validation_and_detail(self):
        client = Client(enforce_csrf_checks=True)
        owner = get_user_model().objects.create_user(username="editor")
        client.force_login(owner)
        csrf = client.get("/api/session").json()["csrf"]
        def post(path, body):
            return client.post(path, body, content_type="application/json", HTTP_X_CSRFTOKEN=csrf)
        self.assertEqual(post("/api/projects",{"name":"Invalid","collection_id":str(self.collection.pk),
                        "transcription_language":"es"}).status_code,400)
        created = post("/api/projects",{"name":"Brazil","collection_id":str(self.collection.pk),
                       "transcription_language":"pt-BR"})
        self.assertEqual(created.status_code,201)
        self.assertEqual(created.json()["transcription_language"],"pt")
        pid = created.json()["id"]
        path = "/api/projects/"+pid
        self.assertEqual(client.get(path).json()["project"]["transcription_language"],"pt")
        self.assertEqual(client.post(path+"/update",{"transcription_language":"en"},content_type="application/json").status_code,403)
        self.assertEqual(post(path+"/update",{"transcription_language":True}).status_code,400)
        self.assertEqual(post(path+"/update",{"name":"Renamed"}).json()["transcription_language"],"pt")
        self.assertEqual(post(path+"/update",{"transcription_language":"auto"}).json()["transcription_language"],"auto")
        listed = client.get("/api/projects").json()["projects"]
        self.assertEqual(next(p for p in listed if p["id"]==pid)["transcription_language"],"auto")
