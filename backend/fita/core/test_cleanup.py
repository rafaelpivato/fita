from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import TransactionTestCase, override_settings

from . import cleanup, jobs, media, music
from .models import (AssetAnalysis, Collection, Composition, EditVersion, Job,
                     MusicAnalysis, MusicAsset, PendingMediaCleanup, Project, Rendition, SourceAsset)


class CleanupTests(TransactionTestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.root = Path(folder)
        self.enterContext(override_settings(DATA_DIR=self.root))
        self.collection = Collection.objects.create(name="Old")
        self.project = Project.objects.create(collection=self.collection, name="Old project")
        self.other = Project.objects.create(collection=Collection.objects.create(name="Keep"), name="Keep project")

    def source(self, project=None, original=None):
        row = SourceAsset.objects.create(project=project or self.project, original_asset=original,
            name="clip.mp4", size_bytes=5, sha256="a"*64, mime_type="video/mp4",
            duration_ms=2000, width=160, height=90, has_audio=True)
        if not original:
            path = media.source_path(row.pk)
            path.parent.mkdir(parents=True)
            path.write_bytes(b"video")
        return row

    def track(self):
        row = MusicAsset.objects.create(name="track.wav", size_bytes=5, sha256="b"*64,
                                         mime_type="audio/wav", duration_ms=2000)
        path = music.path(row.pk)
        path.parent.mkdir(parents=True)
        path.write_bytes(b"music")
        return row

    def edit(self, project, source, audio=None, number=1, composition=None):
        composition = composition or Composition.objects.create(project=project, name="Cut")
        return EditVersion.objects.create(composition=composition, number=number,
            segments=[{"source_id": str(source.pk), "start_ms": 0, "end_ms": 1000}],
            audio=audio or {}, duration_ms=1000)

    def artifact(self, **kwargs):
        row = Job.objects.create(**kwargs)
        folder = jobs.artifact_dir(row.pk)
        folder.mkdir(parents=True)
        (folder/"output").write_bytes(b"output")
        tmp = folder.with_name(folder.name+".tmp")
        tmp.mkdir()
        (tmp/"work").write_bytes(b"tmp")
        return row

    def plan(self, **selection):
        return cleanup.preview(selection)

    def execute(self, plan, confirm=True):
        return cleanup.apply(plan["selection"], plan["revision"], confirm)

    def test_collection_removes_only_selected_tree_and_preserves_global_music(self):
        source = self.source()
        alias = self.source(self.project, source)
        source_analysis = AssetAnalysis.objects.create(source=alias, number=1, profile={})
        analysis_job = self.artifact(kind="source_analysis", state="succeeded", analysis=source_analysis)
        track = self.track()
        first = self.edit(self.project, alias, {"background":{"music_id": str(track.pk)}})
        second = self.edit(self.project, source, number=2, composition=first.composition)
        rendition = Rendition.objects.create(edit=second, profile={})
        rendered = self.artifact(kind="composition_export", state="succeeded", rendition=rendition)
        surviving = self.source(self.other)
        self.edit(self.other, surviving)
        plan = self.plan(collection_ids=[str(self.collection.pk)])
        self.assertEqual(plan["counts"]["edit_versions"], 2)
        self.assertEqual(plan["estimated_bytes"], 5+2*(6+3))
        self.assertEqual(plan["blockers"], [])
        self.assertTrue(media.source_path(source.pk).exists())
        with self.assertRaisesRegex(media.MediaError, "confirmation"):
            self.execute(plan, False)
        self.assertTrue(Collection.objects.filter(pk=self.collection.pk).exists())
        receipt = self.execute(plan)
        self.assertEqual(receipt["status"], "completed")
        self.assertFalse(Collection.objects.filter(pk=self.collection.pk).exists())
        self.assertFalse(SourceAsset.objects.filter(pk__in=[source.pk, alias.pk]).exists())
        self.assertFalse(Job.objects.filter(pk__in=[analysis_job.pk, rendered.pk]).exists())
        self.assertFalse(jobs.artifact_dir(rendered.pk).exists())
        self.assertFalse(media.source_dir(source.pk).exists())
        self.assertEqual(music.path(track.pk).read_bytes(), b"music")
        self.assertEqual(media.source_path(surviving.pk).read_bytes(), b"video")
        self.assertEqual(EditVersion.objects.count(), 1)

    def test_shared_original_blocks_project_and_allows_deleting_unused_alias(self):
        source = self.source()
        alias = self.source(self.other, source)
        plan = self.plan(project_ids=[str(self.project.pk)])
        self.assertEqual(plan["blockers"][0]["reason"], "shared_original")
        self.assertEqual(plan["blockers"][0]["project_id"], str(self.other.pk))
        with self.assertRaisesRegex(media.MediaError, "blocked"):
            self.execute(plan)
        self.assertNotIn(str(source.pk), [x["id"] for x in cleanup.candidates("sources")["items"]])
        self.execute(self.plan(source_ids=[str(alias.pk)]))
        self.assertEqual(media.source_path(source.pk).read_bytes(), b"video")
        self.assertFalse(SourceAsset.objects.filter(pk=alias.pk).exists())
        # Old plan cannot be used after the dependency changed.
        with self.assertRaisesRegex(media.MediaError, "changed"):
            self.execute(plan)
        self.execute(self.plan(project_ids=[str(self.project.pk)]))
        self.assertFalse(media.source_dir(source.pk).exists())

    def test_retained_old_version_protects_dialogue_and_both_music_shapes(self):
        visual, dialogue = self.source(), self.source()
        track_a, track_b = self.track(), self.track()
        first = self.edit(self.project, visual, {"dialogue":[{"source_id": str(dialogue.pk)}],
                                                  "background":{"music_id":str(track_a.pk)}})
        self.edit(self.project, visual, {"backgrounds":[{"music_id":str(track_b.pk)}]},
                  number=2, composition=first.composition)
        self.edit(self.project, visual, number=3, composition=first.composition)
        plan = self.plan(source_ids=[str(dialogue.pk)], music_ids=[str(track_a.pk), str(track_b.pk)])
        self.assertEqual({b["version"] for b in plan["blockers"]}, {1, 2})
        self.assertTrue(all(b["reason"] == "retained_edit_reference" for b in plan["blockers"]))
        self.assertEqual(cleanup.candidates("music")["items"], [])
        self.assertEqual(cleanup.candidates("sources")["items"], [])
        with self.assertRaises(media.MediaError):
            self.execute(plan)
        self.execute(self.plan(project_ids=[str(self.project.pk)], music_ids=[str(track_a.pk)]))
        self.assertFalse(music.path(track_a.pk).exists())
        self.assertTrue(music.path(track_b.pk).exists())

    def test_active_jobs_and_stale_plan_block_mutation(self):
        source = self.source()
        analysis = AssetAnalysis.objects.create(source=source, number=1, profile={})
        plan = self.plan(project_ids=[str(self.project.pk)])
        job = self.artifact(kind="source_analysis", state="queued", analysis=analysis)
        with self.assertRaisesRegex(media.MediaError, "changed"):
            self.execute(plan)
        blocked = self.plan(project_ids=[str(self.project.pk)])
        self.assertEqual(blocked["blockers"][0]["reason"], "active_job")
        with self.assertRaisesRegex(media.MediaError, "blocked"):
            self.execute(blocked)
        jobs.cancel(job.pk)
        self.execute(self.plan(project_ids=[str(self.project.pk)]))
        self.assertFalse(Job.objects.filter(pk=job.pk).exists())

    def test_job_only_bulk_cleanup_keeps_metadata_and_analysis_frames(self):
        source = self.source()
        analysis = AssetAnalysis.objects.create(source=source, number=1, profile={})
        analysis_job = self.artifact(kind="source_analysis", state="succeeded", analysis=analysis)
        first = self.edit(self.project, source)
        rendition = Rendition.objects.create(edit=first, profile={})
        rendered = self.artifact(kind="composition_preview", state="succeeded", rendition=rendition)
        failed = self.artifact(state="failed")
        candidates = cleanup.candidates("jobs")["items"]
        self.assertEqual({x["id"] for x in candidates}, {str(rendered.pk), str(failed.pk)})
        self.assertFalse(next(x for x in candidates if x["id"] == str(rendered.pk))["recommended"])
        blocked = self.plan(job_ids=[str(analysis_job.pk), str(rendered.pk)])
        with self.assertRaisesRegex(media.MediaError, "blocked"):
            self.execute(blocked)
        receipt = self.execute(self.plan(job_ids=[str(rendered.pk), str(failed.pk)]))
        self.assertEqual(receipt["status"], "completed")
        self.assertEqual(Job.objects.filter(artifacts_purged_at__isnull=False).count(), 2)
        self.assertTrue(EditVersion.objects.filter(pk=first.pk).exists())
        self.assertTrue(jobs.artifact_dir(analysis_job.pk).exists())
        self.assertFalse(jobs.artifact_dir(rendered.pk).exists())
        self.assertFalse(jobs.artifact_dir(failed.pk).with_name(str(failed.pk)+".tmp").exists())

    def test_pending_removal_is_durable_and_retryable(self):
        track = self.track()
        analysis = MusicAnalysis.objects.create(music=track, number=1, profile={})
        job = self.artifact(kind="music_analysis", state="succeeded", music_analysis=analysis)
        plan = self.plan(music_ids=[str(track.pk)])
        with patch("fita.core.cleanup._remove_directory", side_effect=PermissionError):
            receipt = self.execute(plan)
        self.assertEqual(receipt["status"], "partial")
        self.assertFalse(MusicAsset.objects.filter(pk=track.pk).exists())
        self.assertFalse(Job.objects.filter(pk=job.pk).exists())
        self.assertTrue(music.path(track.pk).exists())
        self.assertEqual(PendingMediaCleanup.objects.count(), 2)
        pending = cleanup.candidates("pending")["items"]
        self.assertEqual({x["id"] for x in pending}, set(receipt["pending_cleanup_ids"]))
        retry = self.execute(self.plan(pending_ids=receipt["pending_cleanup_ids"]))
        self.assertEqual(retry["status"], "completed")
        self.assertEqual(PendingMediaCleanup.objects.count(), 0)
        self.assertFalse(music.path(track.pk).exists())

    def test_symlink_parent_and_invalid_ids_are_rejected(self):
        with self.assertRaises(media.MediaError):
            self.plan(project_ids=["../outside"])
        source = self.source()
        external = self.root/"external"
        (self.root/"sources").rename(external)
        (self.root/"sources").symlink_to(external, target_is_directory=True)
        with self.assertRaisesRegex(media.MediaError, "symlink"):
            self.plan(source_ids=[str(source.pk)])
        self.assertTrue((external/str(source.pk)/"original").exists())
