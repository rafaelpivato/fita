"""M10 private review and follow-up edits through the authenticated MCP transport."""
import json
from importlib import reload
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TransactionTestCase
from starlette.testclient import TestClient

from . import security
from .models import Collection, Composition, EditVersion, Project, SourceAsset


class ReviewMCPTests(TransactionTestCase):
    def setUp(self):
        from fita import mcp_app
        self.mcp = reload(mcp_app)
        owner = get_user_model().objects.create_user(username="editor")
        host = "test.example.ts.net"
        base = f"https://{host}/fita/mcp"
        token = security._tokens(base, owner, owner.get_session_auth_hash())["access_token"]
        self.client = self.enterContext(TestClient(
            self.mcp.app, base_url=f"https://{host}",
            headers={"host": host, "x-forwarded-host": host, "x-forwarded-proto": "https",
                     "x-forwarded-prefix": "/fita/mcp", "authorization": "Bearer " + token,
                     "accept": "application/json, text/event-stream"},
        ))
        self.project = Project.objects.create(collection=Collection.objects.create(name="Films"), name="Demo")
        source = SourceAsset.objects.create(
            project=self.project, name="speech.mp4", size_bytes=50, sha256="0" * 64,
            mime_type="video/mp4", duration_ms=2000, width=160, height=90, has_audio=True,
        )
        self.segments = [{"source_id": str(source.pk), "start_ms": 0, "end_ms": 1000}]

    def call(self, tool, *, error=False, **arguments):
        response = self.client.post("/?ignored=private", json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        })
        self.assertEqual(response.status_code, 200)
        result = response.json()["result"]
        self.assertEqual(result.get("isError", False), error, result)
        if error:
            return result["content"][0]["text"]
        return result.get("structuredContent") or json.loads(result["content"][0]["text"])

    def test_follow_up_keeps_identity_and_rejects_stale_base(self):
        project_id = str(self.project.pk)
        first = self.call("create_composition", project_id=project_id, name="Hello",
                          segments=self.segments, audio={"source_gain_db": -2})
        cid = first["composition_id"]
        url = f"https://test.example.ts.net:10000/fita/web/#/projects/{project_id}/compositions/{cid}/versions/"
        self.assertEqual(first["review_url"], url + "1")
        args = dict(composition_id=cid, base_edit_id=first["id"],
                    segments=[dict(self.segments[0], end_ms=750)])
        revised = self.call("revise_composition", **args)
        self.assertEqual(revised["review_url"], url + "2")
        self.assertEqual(revised["audio"], first["audio"])
        stale = self.call("revise_composition", error=True, **args)
        self.assertIn("list_edit_versions", stale)
        self.assertEqual(Composition.objects.count(), 1)
        self.assertEqual(EditVersion.objects.count(), 2)
        history = self.call("list_edit_versions", composition_id=cid)
        self.assertEqual([v["review_url"] for v in history["versions"]], [url + "2", url + "1"])
        self.assertEqual(history["versions"][1]["segments"], self.segments)
        self.assertEqual(history["composition"]["latest_version"]["id"], revised["id"])
        project = self.call("inspect_project", project_id=project_id)
        self.assertEqual(project["compositions"][0]["latest_version"]["review_url"], url + "2")

        # Rendering an older version must still return its own review URL.
        with patch("fita.core.jobs.process_job"):
            job = self.call("render_composition", edit_id=first["id"])
        self.assertEqual(job["review_url"], url + "1")
        self.assertEqual(self.call("get_job", job_id=job["id"])["review_url"], url + "1")
        self.assertEqual(self.call("fita_status")["jobs"][0]["review_url"], url + "1")
        self.assertEqual(self.mcp._review_url(project_id, cid, 1),
                         f"/fita/web/#/projects/{project_id}/compositions/{cid}/versions/1")

    def test_cleanup_requires_reviewed_revision_and_explicit_confirmation(self):
        project_id = str(self.project.pk)
        selection = {"project_ids": [project_id]}
        plan = self.call("preview_media_cleanup", selection=selection)
        self.assertEqual(plan["counts"]["sources"], 1)
        self.assertIn("confirmation", self.call("apply_media_cleanup", error=True,
                     selection=selection, revision=plan["revision"]))
        self.assertIn("changed", self.call("apply_media_cleanup", error=True,
                     selection=selection, revision="wrong", confirm=True))
        self.assertTrue(Project.objects.filter(pk=project_id).exists())
        result = self.call("apply_media_cleanup", selection=selection,
                           revision=plan["revision"], confirm=True)
        self.assertEqual(result["status"], "completed")
        self.assertFalse(Project.objects.filter(pk=project_id).exists())

    def test_speech_delivery_and_explicit_language_are_available_through_mcp(self):
        from .models import AssetAnalysis, Job
        source_id = self.segments[0]["source_id"]
        row = AssetAnalysis.objects.create(source_id=source_id, number=1, profile={},
            result={"transcript":{"status":"completed","language":"en","segments":[
                {"start_ms":100,"end_ms":500,"text":"Hello","words":[
                    {"start_ms":100,"end_ms":500,"text":"Hello","probability":.9}]}]}})
        Job.objects.create(analysis=row, kind="source_analysis", state="succeeded")
        evidence = self.call("inspect_speech_delivery", analysis_id=str(row.pk))
        self.assertEqual(evidence["takes"][0]["recognized_text"],"Hello")
        self.assertEqual(evidence["word_timing"],"estimated")
        self.assertEqual(Job.objects.count(),1)
        with patch("fita.core.jobs.process_job"):
            queued = self.call("retry_source_analysis", source_id=source_id, language="pt-BR")
        self.assertEqual(queued["language_requested"],"pt")
        self.assertIn("already queued", self.call("retry_source_analysis", error=True,
                    source_id=source_id, language="en"))

    def test_project_language_is_exposed_and_video_override_is_independent(self):
        pid = str(self.project.pk)
        source_id = self.segments[0]["source_id"]
        self.assertEqual(self.call("inspect_project",project_id=pid)["project"]["transcription_language"],"auto")
        self.assertEqual(self.call("update_project",project_id=pid,transcription_language="pt-BR")["transcription_language"],"pt")
        new = self.call("create_project",collection_id=str(self.project.collection_id),
                        name="English",transcription_language="en")
        self.assertEqual(new["transcription_language"],"en")
        with patch("fita.core.jobs.process_job"):
            queued = self.call("retry_source_analysis",source_id=source_id)
        self.assertEqual((queued["language_requested"],queued["language_origin"]),("pt","project"))
        from .models import Job
        Job.objects.filter(pk=queued["job_id"]).update(state="failed")
        with patch("fita.core.jobs.process_job"):
            overridden = self.call("retry_source_analysis",source_id=source_id,language="en")
        self.assertEqual((overridden["language_requested"],overridden["language_origin"]),("en","source"))
        self.assertEqual(self.call("inspect_project",project_id=pid)["project"]["transcription_language"],"pt")
        Job.objects.filter(pk=overridden["job_id"]).update(state="failed")
        with patch("fita.core.jobs.process_job"):
            reset = self.call("retry_source_analysis",source_id=source_id,language="project")
        self.assertEqual((reset["language_requested"],reset["language_origin"]),("pt","project"))
