import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TransactionTestCase, override_settings
from starlette.testclient import TestClient

from . import jobs, media, security
from .models import Collection, Project, SourceAsset, EditVersion, Job


def fixture(path, color):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                    "-i", f"color=c={color}:s=160x90:r=8", "-t", "1", "-an", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", "-threads", "1", str(path)], check=True, timeout=20)
    return path.read_bytes()


async def content(response):
    return b"".join([part async for part in response.streaming_content])


class MediaTests(TransactionTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.override = override_settings(DATA_DIR=self.root)
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.user = get_user_model().objects.create_user(username="media", password="test-password-not-a-secret")
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.user)
        self.csrf = self.client.get("/api/session").json()["csrf"]
        self.collection = self.post("/api/collections", {"name": "Test collection"}).json()
        self.project = self.post("/api/projects", {"name": "Test project", "collection_id": self.collection["id"]}).json()
        self.red = fixture(self.root / "red.mp4", "red")
        self.blue = fixture(self.root / "blue.mp4", "blue")

    def post(self, path, body):
        return self.client.post(path, body, content_type="application/json", HTTP_X_CSRFTOKEN=self.csrf)

    def upload(self, name, data):
        return self.client.post(f'/api/projects/{self.project["id"]}/sources',
            {"file": SimpleUploadedFile(name, data, content_type="video/mp4")},
            HTTP_X_CSRFTOKEN=self.csrf)

    def sources(self):
        result = []
        for name, data in (("red.mp4", self.red), ("blue.mp4", self.blue)):
            response = self.upload(name, data)
            self.assertEqual(response.status_code, 201, response.content)
            asset = response.json()
            self.assertEqual(asset["sha256"], hashlib.sha256(data).hexdigest())
            self.assertEqual(media.source_path(asset["id"]).read_bytes(), data)
            result.append(asset)
        return result

    def test_authenticated_upload_original_range(self):
        path = f'/api/projects/{self.project["id"]}/sources'
        self.assertEqual(Client().post(path, {"file": SimpleUploadedFile("red.mp4", self.red)}).status_code, 401)
        self.assertEqual(self.client.post(path, {"file": SimpleUploadedFile("red.mp4", self.red)}).status_code, 403)
        self.assertEqual(self.upload("fake.mp4", b"not a video").status_code, 400)
        with override_settings(MAX_UPLOAD_BYTES=8):
            self.assertEqual(self.upload("red.mp4", self.red).status_code, 400)
        self.assertFalse(SourceAsset.objects.exists())
        red, _ = self.sources()
        link = f'/api/sources/{red["id"]}/original'
        self.assertEqual(Client().get(link).status_code, 401)
        response = self.client.get(link, HTTP_RANGE="bytes=3-17")
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response["Content-Range"], f"bytes 3-17/{len(self.red)}")
        self.assertEqual(async_to_sync(content)(response), self.red[3:18])
        response = self.client.get(link, HTTP_RANGE="bytes=-10")
        self.assertEqual(async_to_sync(content)(response), self.red[-10:])
        response = self.client.get(link+"?download=1")
        self.assertTrue(response["Content-Disposition"].startswith("attachment;"))
        self.assertEqual(async_to_sync(content)(response), self.red)
        self.assertEqual(self.client.get(link, HTTP_RANGE="bytes=999999999-").status_code, 416)
        self.assertEqual(self.client.get(link, HTTP_RANGE="bytes=1-2,4-5").status_code, 416)
        self.assertEqual(self.client.head(link)["Content-Length"], str(len(self.red)))

    def test_version_validation_and_cross_project(self):
        first, second = self.sources()
        segment = {"source_id": first["id"], "start_ms": 0, "end_ms": 750}
        edit = media.create_composition(self.project["id"], "Cut", [segment])
        revised = media.revise_composition(edit["composition_id"], [dict(segment, source_id=second["id"])])
        self.assertEqual(revised["number"], 2)
        self.assertEqual(EditVersion.objects.get(pk=edit["id"]).segments, [segment])
        other = media.create_project(self.collection["id"], "Other")
        for invalid in [dict(segment, start_ms=-1), dict(segment, end_ms=1001),
                        dict(segment, start_ms=0.0), dict(segment, end_ms=10)]:
            with self.assertRaises(media.MediaError):
                media.create_composition(self.project["id"], "Invalid", [invalid])
        with self.assertRaises(media.MediaError):
            media.create_composition(other["id"], "Cross project", [segment])

    def test_real_mcp_two_source_render(self):
        from importlib import reload
        from fita import mcp_app
        app = reload(mcp_app).app  # SDK session managers are single-use per process lifespan
        first, second = self.sources()
        base = "https://test.example.ts.net/fita/mcp"
        token=security._tokens(base,self.user,self.user.get_session_auth_hash())["access_token"]
        headers={"host":"test.example.ts.net","x-forwarded-host":"test.example.ts.net",
                 "x-forwarded-proto":"https","x-forwarded-prefix":"/fita/mcp",
                 "authorization":"Bearer "+token,"accept":"application/json, text/event-stream"}
        segments=[{"source_id":x["id"],"start_ms":125,"end_ms":875} for x in (first, second)]
        with TestClient(app,base_url="https://test.example.ts.net",headers=headers) as mcp:
            def rpc(method, params=None):
                data={"jsonrpc":"2.0","id":1,"method":method}
                if params is not None:data["params"]=params
                response=mcp.post("/",json=data)
                self.assertEqual(response.status_code,200,response.text)
                return response.json()["result"]
            rpc("initialize",{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"test","version":"1"}})
            tools=rpc("tools/list")["tools"]
            self.assertIn("create_composition",[x["name"] for x in tools])
            def call(name, arguments):
                result=rpc("tools/call",{"name":name,"arguments":arguments})
                self.assertFalse(result.get("isError",False),result)
                return result.get("structuredContent") or json.loads(result["content"][0]["text"])
            detail=call("inspect_project",{"project_id":self.project["id"]})
            self.assertEqual(len(detail["sources"]),2)
            edit=call("create_composition",{"project_id":self.project["id"],"name":"Two source cut","segments":segments})
            receipt=call("render_composition",{"edit_id":edit["id"]})
            self.assertEqual(receipt["state"],"queued")
            self.assertEqual(receipt["rendition"]["profile"]["output_frames"],12)
        jobs.process_job.call_local(receipt["id"])
        job=Job.objects.get(pk=receipt["id"])
        self.assertEqual(job.state,Job.State.SUCCEEDED,job.error)
        output=jobs.artifact_dir(job.id)/"preview.mp4"
        def pixel(sec):
            return subprocess.run(["ffmpeg","-hide_banner","-loglevel","error","-ss",str(sec),"-i",str(output),
                "-frames:v","1","-vf","scale=1:1","-pix_fmt","rgb24","-threads","1","-f","rawvideo","-"],
                check=True,capture_output=True,timeout=10).stdout
        red,blue=pixel(.25),pixel(1.0)
        self.assertEqual(len(red),3)
        self.assertEqual(len(blue),3)
        self.assertGreater(red[0],red[2]+20)
        self.assertGreater(blue[2],blue[0]+20)
        result=media.probe(output)
        self.assertFalse(result["has_audio"])
        self.assertLessEqual(abs(result["duration_ms"]-1500),125)
        self.assertEqual(media.source_path(first["id"]).read_bytes(),self.red)
        self.assertEqual(media.source_path(second["id"]).read_bytes(),self.blue)
        resp=self.client.get(f"/api/jobs/{job.id}/preview.mp4",HTTP_RANGE="bytes=0-31")
        self.assertEqual(resp.status_code,206)
        self.assertEqual(async_to_sync(content)(resp),output.read_bytes()[:32])
        jobs.process_job.call_local(str(job.id))
        job.refresh_from_db()
        self.assertEqual(job.attempts,1)
