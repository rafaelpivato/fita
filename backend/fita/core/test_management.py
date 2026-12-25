import json
import subprocess
import sys
import tempfile
import threading
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import close_old_connections
from django.test import Client, TransactionTestCase, override_settings
from django.utils import timezone

from . import analysis, configuration, execution, jobs, media, storage
from .models import Job, SourceAsset, WorkspaceSettings
from .test_media import fixture


class ManagementTests(TransactionTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        override = override_settings(DATA_DIR=self.root)
        override.enable()
        self.addCleanup(override.disable)
        self.user = get_user_model().objects.create_user(username="owner",password="test-password-only")
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.user)
        self.csrf = self.client.get("/api/session").json()["csrf"]

    def post(self, path, body):
        return self.client.post(path, body, content_type="application/json", HTTP_X_CSRFTOKEN=self.csrf)

    def test_profiles_reuse_and_hd_render(self):
        defaults = configuration.processing()
        self.assertEqual(Client().get("/api/settings").status_code,401)
        self.assertEqual(self.client.post("/api/settings", {"export_fps":24}, content_type="application/json").status_code,403)
        self.assertEqual(self.post("/api/settings", {"analysis_width":181}).status_code,400)
        self.assertEqual(self.post("/api/settings", {"export_fps":True}).status_code,400)
        self.assertEqual(self.post("/api/settings", {"unknown":10}).status_code,400)
        changed = self.post("/api/settings", {"analysis_width":320,"analysis_height":180,"analysis_fps":10,
                    "export_width":1280,"export_height":720,"export_fps":24}).json()["processing"]
        self.assertEqual(changed["preview_width"],defaults["preview_width"])
        self.assertTrue(WorkspaceSettings.objects.exists())
        c1 = media.create_collection("Original")
        c2 = media.create_collection("Destination")
        p1 = media.create_project(c1["id"],"Video")
        p2 = media.create_project(c1["id"],"Project")
        data = fixture(self.root/"red.mp4","red")
        original = media.import_source(p1["id"],SimpleUploadedFile("red.mp4",data))
        alias = self.post("/api/projects/"+p2["id"]+"/reuse",{"source_id":original["id"]}).json()
        self.assertTrue(alias["reused"])
        self.assertEqual(alias["original_asset_id"], original["id"])
        self.assertEqual(media.reuse_source(p2["id"],alias["id"])["id"],alias["id"])
        self.assertEqual(media.reuse_source(p1["id"],alias["id"])["id"],original["id"])
        self.assertEqual(SourceAsset.objects.count(),2)
        self.assertEqual(media.source_path(alias["id"]),media.source_path(original["id"]))
        self.assertFalse(media.source_dir(alias["id"]).exists())
        self.assertEqual(alias["analysis"]["profile"]["preview_fps"],10)
        self.assertEqual(self.post("/api/projects/"+p2["id"]+"/update",{"name":"Moved","collection_id":c2["id"]}).json()["collection_id"],c2["id"])
        self.assertEqual(self.post("/api/collections/"+c2["id"]+"/update",{"name":"Renamed"}).json()["name"],"Renamed")
        with self.assertRaises(media.MediaError):
            media.create_composition(p2["id"],"Invalid",[{"source_id":original["id"],"start_ms":0,"end_ms":1000}])
        edit = media.create_composition(p2["id"],"Reused video",[{"source_id":alias["id"],"start_ms":0,"end_ms":1000}])
        receipt = media.queue_rendition(edit["id"],"export")
        self.assertEqual(receipt["rendition"]["profile"]["width"],1280)
        self.assertEqual(self.post("/api/settings/reset",{}).json()["processing"],defaults)
        jobs.process_job.call_local(alias["analysis"]["job_id"])
        result = analysis.read_analysis(alias["analysis"]["id"])
        self.assertEqual(result["preview"]["fps"],10)
        jobs.process_job.call_local(receipt["id"])
        completed=jobs.get_job(receipt["id"])
        self.assertEqual(completed["state"],"succeeded",completed["error"])
        self.assertEqual(completed["progress"],100)
        output=jobs.artifact_dir(receipt["id"])/"export.mp4"
        info=json.loads(subprocess.check_output(["ffprobe","-v","error","-select_streams","v:0","-show_entries","stream=width,height,r_frame_rate","-of","json",str(output)]))["streams"][0]
        self.assertEqual((info["width"],info["height"],info["r_frame_rate"]),(1280,720,"24/1"))
        report=storage.report()
        self.assertEqual((report["source_originals"],report["source_references"],report["source_bytes"]),(1,1,len(data)))
        self.assertGreater(report["artifact_bytes"],0)
        self.assertEqual(self.post("/api/jobs/"+receipt["id"]+"/manage",{"action":"purge"}).status_code,400)
        self.assertEqual(self.post("/api/jobs/"+alias["analysis"]["job_id"]+"/manage",{"action":"purge","confirm":True}).status_code,400)
        self.assertEqual(self.post("/api/jobs/"+receipt["id"]+"/manage",{"action":"purge","confirm":True}).status_code,200)
        self.assertEqual(self.client.get("/api/jobs/"+receipt["id"]+"/export.mp4").status_code,404)
        self.assertFalse(output.exists())
        self.assertEqual(media.source_path(alias["id"]).read_bytes(),data)
        self.assertTrue(media.edit_renditions(edit["id"])[0]["artifacts_purged"])
        self.assertEqual(self.client.get("/api/storage").status_code,200)

    def test_queued_cancellation_retry_and_recovery(self):
        identifier=jobs.create_job()["id"]
        self.assertEqual(jobs.cancel(identifier)["state"],"cancelled")
        jobs.process_job.call_local(identifier)
        self.assertEqual(jobs.get_job(identifier)["attempts"],0)
        self.assertEqual(jobs.retry(identifier)["state"],"queued")
        jobs.process_job.call_local(identifier)
        self.assertEqual(jobs.get_job(identifier)["state"],"succeeded")
        now=timezone.now()
        stale=Job.objects.create(state="running",attempts=1,heartbeat_at=now-timedelta(minutes=4),run_token="old")
        cancelled=Job.objects.create(state="running",attempts=1,heartbeat_at=now-timedelta(minutes=4),cancel_requested=True)
        failed=Job.objects.create(state="running",attempts=3,heartbeat_at=now-timedelta(minutes=4))
        healthy=Job.objects.create(state="running",attempts=1,heartbeat_at=now)
        with patch.object(jobs,"process_job") as enqueue:
            jobs.reconcile_jobs.call_local()
            enqueue.assert_called_with(str(stale.pk))
        self.assertEqual(jobs.get_job(stale.pk)["stage"],"recovering")
        self.assertEqual(jobs.get_job(cancelled.pk)["state"],"cancelled")
        self.assertEqual(jobs.get_job(failed.pk)["state"],"failed")
        self.assertEqual(jobs.get_job(healthy.pk)["state"],"running")
        self.assertEqual(len(jobs.list_jobs(0,2)),2)
        self.assertEqual(jobs.list_jobs(0,2)[0]["state"],"running")

    def test_cancel_running_child_process(self):
        identifier=jobs.create_job()["id"]
        entered=threading.Event()
        errors=[]
        # The shared in-memory SQLite test DB returns SQLITE_LOCKED rather
        # than honoring busy_timeout for concurrent table access. Synchronize
        # after the first heartbeat from the already-running child, not a
        # racing SELECT while the worker is writing its initial checkpoint.
        checkpoint = execution.checkpoint
        def signal_checkpoint(stage=None, progress=None):
            checkpoint(stage, progress)
            if stage == "test" and progress is None:
                entered.set()
        def slow(_identifier, _profile):
            execution.run([sys.executable,"-c","import time; time.sleep(30)"],timeout=35, progress=("test",5,90,None))
        def worker():
            close_old_connections()
            try:
                jobs.process_job.call_local(identifier)
            except Exception as exc:
                errors.append(exc)
            finally:
                close_old_connections()
        with patch.object(jobs,"run_demo",side_effect=slow), patch.object(execution,"checkpoint",side_effect=signal_checkpoint):
            thread=threading.Thread(target=worker)
            thread.start()
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(jobs.get_job(identifier)["stage"],"test")
                self.assertTrue(jobs.cancel(identifier)["cancel_requested"])
            finally:
                thread.join(7)
            self.assertFalse(thread.is_alive())
        self.assertFalse(errors,errors)
        self.assertEqual(jobs.get_job(identifier)["state"],"cancelled")
        self.assertEqual(jobs.retry(identifier)["state"],"queued")
        jobs.process_job.call_local(identifier)
        self.assertEqual(jobs.get_job(identifier)["state"],"succeeded")
        self.assertEqual(jobs.get_job(identifier)["attempts"],2)
