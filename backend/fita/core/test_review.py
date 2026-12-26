"""M10 browser review of immutable compositions and local outputs."""
import tempfile
import uuid
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.utils import timezone

from . import jobs, media, review
from .models import AssetAnalysis, EditVersion, Job, Rendition, SourceAsset


class ReviewTests(TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.enterContext(self.settings(DATA_DIR=Path(directory.name)))
        self.client.force_login(get_user_model().objects.create_user(username="review"))
        collection = media.create_collection("Review")
        project = media.create_project(collection["id"], "Project")
        self.project = project["id"]
        self.source = SourceAsset.objects.create(
            project_id=self.project, name="hello.mov", duration_ms=5000, size_bytes=1,
            mime_type="video/mp4", width=360, height=640, has_audio=True,
        )
        self.clip = {"source_id": str(self.source.id), "start_ms": 300, "end_ms": 1300}
        self.first = media.create_composition(self.project, "HELLO", [self.clip])
        self.composition = self.first["composition_id"]
        self.history = f"/api/compositions/{self.composition}/versions"

    def output(self, edit, mode, state):
        rendition = Rendition.objects.create(edit_id=edit["id"], profile={
            "mode": mode, "width": 360, "height": 640, "fps": 12})
        return Job.objects.create(kind="composition_" + mode, rendition=rendition, state=state)

    def artifact(self, job, name):
        folder = jobs.artifact_dir(job.id)
        folder.mkdir(parents=True)
        (folder / name).write_bytes(b"data")

    def test_private_history_and_playback_after_failed_revisions(self):
        self.assertEqual(Client().get(self.history).status_code, 401)
        self.assertEqual(self.client.post(self.history).status_code, 405)
        self.assertEqual(self.client.get(f"/api/compositions/{uuid.uuid4()}/versions").status_code, 400)
        preview = self.output(self.first, "preview", Job.State.SUCCEEDED)
        self.artifact(preview, "preview.mp4")
        final = self.output(self.first, "export", Job.State.SUCCEEDED)
        self.artifact(final, "export.mp4")
        for _ in range(21):
            self.output(self.first, "preview", Job.State.FAILED)
        self.output(self.first, "export", Job.State.SUCCEEDED)  # File no longer exists.
        second = media.revise_composition(self.composition, [self.clip], base_edit_id=self.first["id"])
        pending = self.output(second, "preview", Job.State.QUEUED)
        with self.assertRaisesMessage(media.MediaError, "newer version"):
            media.revise_composition(self.composition, [self.clip], base_edit_id=self.first["id"])
        with self.assertNumQueries(3):
            review.versions(self.composition)
        response = self.client.get(self.history).json()
        latest, old = response["versions"]
        self.assertEqual(response["composition"]["latest_version"], latest)
        self.assertEqual([latest["number"], old["number"]], [2, 1])
        self.assertEqual(latest["renditions"][0]["id"], str(pending.id))
        self.assertFalse(latest["renditions"][0]["available"])
        playable = [item for item in old["renditions"] if item["available"]]
        self.assertEqual([item["id"] for item in playable], [str(final.id), str(preview.id)])
        self.assertEqual(playable[0]["width"], 360)
        self.assertEqual(playable[0]["fps"], 12)
        path = f"/api/jobs/{final.id}/export.mp4?download=1"
        self.assertEqual(Client().head(path).status_code, 401)
        self.assertEqual(self.client.head(path, HTTP_RANGE="bytes=0-1").status_code, 206)
        Job.objects.filter(pk=final.id).update(artifacts_purged_at=timezone.now())
        updated = self.client.get(self.history).json()["versions"][1]["renditions"]
        self.assertFalse(next(item for item in updated if item["id"] == str(final.id))["available"])
        self.assertEqual(self.client.head(path).status_code, 404)

    def test_review_clock_groups_ramps_and_accounts_for_overlaps(self):
        segments = [
            dict(self.clip, speed=1.6, transition_out={"type": "dissolve", "duration_ms": 250}),
            dict(self.clip, freeze_ms=125),
            dict(self.clip, speed_ramp={"start": 1, "end": 2, "steps": 2}),
        ]
        revised = media.revise_composition(self.composition, segments)
        self.assertEqual(revised["project_id"], self.project)
        detail = self.client.get("/api/projects/" + self.project).json()
        latest = detail["compositions"][0]["latest_version"]
        self.assertEqual(latest, self.client.get(self.history).json()["versions"][0])
        self.assertEqual([(s["output_start_ms"], s["output_end_ms"]) for s in latest["segments"]],
                         [(0, 625), (375, 1500), (1500, 2250)])
        self.assertEqual(latest["duration_ms"], 2250)
        self.assertEqual(EditVersion.objects.get(pk=revised["id"]).segments, revised["segments"])
        self.assertNotIn("output_start_ms", revised["segments"][0])

    def test_rendered_times_keep_ramp_pieces_together_and_seek_on_frame(self):
        edit = media.revise_composition(self.composition, [
            dict(self.clip, speed_ramp={"start": 1, "end": 2, "steps": 2}),
            dict(self.clip, speed=1.6)
        ])
        job = self.output(edit, "preview", Job.State.SUCCEEDED)
        job.rendition.profile.update(fps=12, timeline=[
            {"recipe_segment_index": 0, "output_start_frame": 0, "output_end_frame": 6},
            {"recipe_segment_index": 0, "output_start_frame": 6, "output_end_frame": 9},
            {"recipe_segment_index": 1, "output_start_frame": 9, "output_end_frame": 17},
        ])
        job.rendition.save()
        result = self.client.get(self.history).json()["versions"][0]["renditions"][0]
        self.assertEqual(result["clip_times"], [
            {"output_start_ms": 0, "output_end_ms": 750},
            {"output_start_ms": 750, "output_end_ms": 1417},
        ])

    def test_thumbnail_and_activity_navigation(self):
        path = f"/api/sources/{self.source.id}/thumbnail"
        self.assertEqual(Client().get(path).status_code, 401)
        self.assertEqual(self.client.get(path).status_code, 404)
        def analyzed(number):
            analysis = AssetAnalysis.objects.create(source=self.source, number=number, profile={},
                                                    result={"frames": [{"index": 0}]})
            return Job.objects.create(kind="source_analysis", analysis=analysis, state=Job.State.SUCCEEDED)
        first = analyzed(1)
        self.artifact(first, "frame-000.png")
        analyzed(2)  # Missing frame falls back to the most recent usable analysis.
        response = self.client.head(path)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/png")
        pending = self.output(self.first, "export", Job.State.RUNNING)
        with self.assertNumQueries(1):
            activity = jobs.list_jobs()
        self.assertEqual(activity[0]["id"], str(pending.id))
        self.assertEqual(activity[0]["rendition"]["composition_id"], self.composition)
        self.assertEqual(activity[0]["rendition"]["version"], 1)
        self.assertEqual(activity[1]["source_id"], str(self.source.id))
        self.assertTrue(all(item["project_id"] == self.project for item in activity))
        for i in range(5):
            media.create_composition(self.project, f"Cut {i}", [self.clip])
        with self.assertNumQueries(6):
            detail = review.project_detail(self.project)
        self.assertEqual(detail["sources"][0]["analysis"]["number"], 2)
        self.assertEqual(len(detail["compositions"]), 6)

    def test_long_history_preserves_frozen_audio_and_oldest_version(self):
        audio = {"source_gain_db": -4, "treatment": {"denoise": "light", "normalize": True},
                 "ducking": {"depth_db": 12}}
        treated = media.revise_composition(self.composition, [self.clip], audio=audio)
        EditVersion.objects.bulk_create([
            EditVersion(composition_id=self.composition, number=n, duration_ms=1000,
                        segments=[self.clip]) for n in range(3, 104)
        ])
        with self.assertNumQueries(3):
            history = review.versions(self.composition)
        self.assertEqual(len(history["versions"]), 103)
        self.assertEqual(history["versions"][-1]["id"], self.first["id"])
        self.assertEqual(history["versions"][-2]["audio"], treated["audio"])
        self.assertEqual(history["versions"][-2]["audio_processing"], treated["audio_processing"])
        self.assertEqual(history["composition"]["latest_version"]["number"], 103)
        self.assertEqual(SourceAsset.objects.count(), 1)
