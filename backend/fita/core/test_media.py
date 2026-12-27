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

    def test_upload_fifteen_minute_original(self):
        # Exercise real upload/probe/queue with a tiny 15-minute fixture, not a
        # gigabyte allocation. The source must not be limited to composition length.
        path = self.root / "long.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                        "-f", "lavfi", "-i", "color=c=black:s=16x16:r=1",
                        "-t", "900", "-an", "-c:v", "libx264", "-threads", "1",
                        "-pix_fmt", "yuv420p", str(path)], check=True, timeout=30)
        response = self.upload("long.mp4", path.read_bytes())
        self.assertEqual(response.status_code, 201, response.content)
        asset = response.json()
        self.assertEqual(asset["duration_ms"], 900_000)
        self.assertEqual(asset["size_bytes"], path.stat().st_size)
        self.assertTrue(Job.objects.filter(analysis__source_id=asset["id"], kind="source_analysis").exists())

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
        library_asset=self.upload_music(self.audio_fixture()).json()
        with TestClient(app,base_url="https://test.example.ts.net",headers=headers) as mcp:
            def rpc(method, params=None):
                data={"jsonrpc":"2.0","id":1,"method":method}
                if params is not None:data["params"]=params
                response=mcp.post("/",json=data)
                self.assertEqual(response.status_code,200,response.text)
                return response.json()["result"]
            rpc("initialize",{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"test","version":"1"}})
            tools=rpc("tools/list")["tools"]
            for name in ("create_composition", "suggest_editorial_edit", "export_composition", "list_edit_renditions", "list_music_library", "inspect_music_asset", "list_music_catalog", "import_catalog_track"):
                self.assertIn(name, [x["name"] for x in tools])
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
            revised = call("revise_composition", {"composition_id": edit["composition_id"],
                "segments": [dict(segments[0], fade_in_ms=125, zoom_start=1, zoom_end=1.2,
                                  captions=[{"start_ms": 250, "end_ms": 750, "text": "Review"}]), segments[1]]})
            self.assertEqual(call("list_music_library", {})["result"][0]["id"],library_asset["id"])
            self.assertEqual(call("inspect_music_asset", {"music_id":library_asset["id"]})["duration_ms"],500)
            catalog_track=call("list_music_catalog", {"mood":"calm"})["result"][0]
            denied=rpc("tools/call", {"name":"import_catalog_track", "arguments":{"catalog_id":catalog_track["id"],"authorized":False}})
            self.assertTrue(denied["isError"])
            bundled=call("import_catalog_track", {"catalog_id":catalog_track["id"],"authorized":True})
            self.assertEqual(bundled["catalog_key"],catalog_track["id"])
            self.assertEqual(call("import_catalog_track", {"catalog_id":catalog_track["id"],"authorized":True})["id"],bundled["id"])
            mixed=call("revise_composition", {"composition_id":edit["composition_id"],"segments":[dict(segments[0],source_gain_db=-60),segments[1]],
                        "audio":{"source_gain_db":-2,"background":{"music_id":library_asset["id"],"gain_db":-20,"loop":True,
                            "gain_keyframes":[{"time_ms":0,"gain_db":-20},{"time_ms":400,"gain_db":-4}]} }})
            self.assertEqual(mixed["audio"]["background"]["gain_db"],-20)
            self.assertEqual(mixed["segments"][0]["source_gain_db"],-60)
            self.assertEqual(mixed["audio"]["background"]["gain_keyframes"][1]["gain_db"],-4)
            multi = call("revise_composition", {"composition_id": edit["composition_id"], "segments": segments,
                "audio":{"backgrounds":[{"music_id":library_asset["id"],"output_start_ms":0,"output_end_ms":500},
                                       {"music_id":bundled["id"],"output_start_ms":500,"output_end_ms":1250}]}})
            self.assertEqual(len(multi["audio"]["backgrounds"]),2)
            final = call("export_composition", {"edit_id": revised["id"]})
            self.assertEqual(final["kind"], "composition_export")
            self.assertEqual(call("list_edit_renditions", {"edit_id": revised["id"]})["result"][0]["id"], final["id"])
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

    def test_editorial_proposal_and_real_effects_export(self):
        from . import editorial
        from .models import AssetAnalysis
        first, second = self.sources()
        for row in (first, second):
            analysis = AssetAnalysis.objects.get(source_id=row["id"])
            analysis.result = {"silences": [{"start_ms": 0, "end_ms": 250}] if row == first else [],
                "transcript": {"segments": [{"start_ms": 300, "end_ms": 875, "text": "Test caption"}]}}
            analysis.save(update_fields=["result"])
            Job.objects.filter(analysis=analysis).update(state=Job.State.SUCCEEDED)
        proposal = editorial.suggest(self.project["id"], [first["id"], second["id"]], min_silence_ms=200, keep_silence_ms=0)
        self.assertEqual(proposal["duration_ms"], 1750)
        self.assertEqual(proposal["segments"][0]["start_ms"], 250)
        self.assertFalse(EditVersion.objects.exists())
        segments = proposal["segments"]
        segments[0].update(zoom_start=1, zoom_end=1.4, fade_in_ms=250)
        segments[1].update(fade_out_ms=250)
        for invalid in (dict(segments[0], zoom_start=float("nan")), dict(segments[0], fade_in_ms=800),
                        dict(segments[0], captions=[{"start_ms": 300, "end_ms": 600, "text": "{\\unsafe}"}]),
                        dict(segments[0], analysis_id=segments[1]["analysis_id"])):
            with self.assertRaises(media.MediaError):
                media.create_composition(self.project["id"], "Invalid", [invalid])
        edit = media.create_composition(self.project["id"], "Editorial", segments)
        revised = media.revise_composition(edit["composition_id"], [dict(segments[0], zoom_end=1.8), segments[1]])
        self.assertEqual(revised["number"], 2)
        self.assertEqual(EditVersion.objects.get(pk=edit["id"]).segments[0]["zoom_end"], 1.4)
        for mode in ("preview", "export"):
            receipt = media.queue_rendition(revised["id"], mode)
            profile = receipt["rendition"]["profile"]
            self.assertEqual(profile["mode"], mode)
            self.assertEqual(profile["caption_timeline"][1]["output_start_frame"],
                             profile["timeline"][1]["output_start_frame"] + editorial.frames(300, profile["fps"]))
            jobs.process_job.call_local(receipt["id"])
            job = Job.objects.get(pk=receipt["id"])
            self.assertEqual(job.state, Job.State.SUCCEEDED, job.error)
            output = jobs.artifact_dir(job.id) / (mode + ".mp4")
            meta = media.probe(output)
            self.assertEqual((meta["width"], meta["height"]), (profile["width"], profile["height"]))
            self.assertFalse(meta["has_audio"])
            def rgb(sec):
                return subprocess.run(["ffmpeg", "-v", "error", "-ss", str(sec), "-i", str(output),
                    "-frames:v", "1", "-pix_fmt", "rgb24", "-threads", "1", "-f", "rawvideo", "-"],
                    check=True, capture_output=True, timeout=10).stdout
            black = rgb(0)
            captioned = rgb(.375)
            self.assertLess(max(black), 20)
            self.assertGreater(sum(1 for i in range(0,len(captioned),3) if min(captioned[i:i+3]) > 180), 0)
            self.assertEqual(Client().get(f"/api/jobs/{job.id}/{mode}.mp4").status_code, 401)
            response = self.client.get(f"/api/jobs/{job.id}/{mode}.mp4?download=1", HTTP_RANGE="bytes=0-31")
            self.assertEqual(response.status_code, 206)
            self.assertTrue(response["Content-Disposition"].startswith("attachment;"))
        self.assertEqual(len(media.edit_renditions(revised["id"])), 2)
        path = f'/api/edits/{revised["id"]}/export'
        self.assertEqual(Client().post(path, {}).status_code, 401)
        self.assertEqual(self.post(path, {}).status_code, 202)

    def audio_fixture(self):
        import wave
        target = self.root / "silence.wav"
        with wave.open(str(target), "wb") as out:
            out.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
            out.writeframes(b"\x00" * 48000)  # 500 ms of silence, no generated sound or music.
        return target.read_bytes()

    def upload_music(self, content, authorized="true", name="authorized-silence.wav"):
        return self.client.post("/api/music", {"file": SimpleUploadedFile(name, content), "authorized": authorized},
                                HTTP_X_CSRFTOKEN=self.csrf)

    def test_authorized_music_library_and_validation(self):
        from . import music
        from .models import MusicAsset
        silence = self.audio_fixture()
        self.assertEqual(Client().get("/api/music").status_code, 401)
        self.assertEqual(Client().post("/api/music", {"file": SimpleUploadedFile("audio.wav", silence),
                                                      "authorized": "true"}).status_code, 401)
        self.assertEqual(self.client.post("/api/music", {"file": SimpleUploadedFile("audio.wav", silence),
                                                          "authorized": "true"}).status_code, 403)
        self.assertEqual(self.upload_music(silence, authorized="false").status_code, 400)
        self.assertEqual(self.upload_music(b"not audio").status_code, 400)
        self.assertEqual(self.upload_music(self.red, name="video.mp4").status_code, 400)
        self.assertFalse(MusicAsset.objects.exists())
        response = self.upload_music(silence)
        self.assertEqual(response.status_code,201,response.content)
        asset=response.json()
        self.assertTrue(asset["authorized"])
        self.assertEqual(asset["duration_ms"],500)
        self.assertEqual(asset["sha256"],hashlib.sha256(silence).hexdigest())
        self.assertEqual(music.path(asset["id"]).read_bytes(),silence)
        self.assertEqual(self.client.get("/api/music").json()["music"][0]["id"],asset["id"])
        link=f'/api/music/{asset["id"]}/original'
        self.assertEqual(Client().get(link).status_code,401)
        r=self.client.get(link+"?download=1",HTTP_RANGE="bytes=0-31")
        self.assertEqual(r.status_code,206)
        self.assertEqual(async_to_sync(content)(r),silence[:32])
        self.assertTrue(r["Content-Disposition"].startswith("attachment;"))
        track={"music_id":asset["id"],"start_ms":100,"end_ms":400,"output_start_ms":100}
        for recipe in (
            {"source_gain_db":float("nan")},{"source_gain_db":True},{"source_gain_db":13},
            {"background":dict(track,music_id="bad")},{"background":dict(track,end_ms=501)},
            {"background":dict(track,output_start_ms=1000)},{"background":dict(track,loop="true")},
            {"background":dict(track,start_ms=350,loop=True)},{"background":dict(track,fade_in_ms=200,fade_out_ms=200)},
            {"background":dict(track,gain_db=-61)},{"background":dict(track,url="https://example.invalid/music.mp3")}):
            with self.assertRaises(media.MediaError):
                music.validate(recipe,1000)

    def test_mix_preview_export_version_and_audio_duration(self):
        from . import music
        silence = self.audio_fixture()
        asset = self.upload_music(silence).json()
        first, second = self.sources()
        # The second source contains an actual AAC track of silence. No audible fixture is generated.
        with_audio = self.root / "with-audio.mp4"
        subprocess.run(["ffmpeg","-v","error","-y","-i",str(self.root/"blue.mp4"),
                        "-f","lavfi","-i","anullsrc=r=48000:cl=stereo","-t","1",
                        "-c:v","copy","-c:a","aac",str(with_audio)],check=True,timeout=10)
        response=self.upload("with-audio.mp4",with_audio.read_bytes())
        self.assertEqual(response.status_code,201,response.content)
        second=response.json()
        self.assertTrue(second["has_audio"])
        segments=[{"source_id":s["id"],"start_ms":125,"end_ms":875} for s in (first,second)]
        track={"music_id":asset["id"],"start_ms":100,"end_ms":400,"output_start_ms":125,
               "gain_db":-18,"fade_in_ms":100,"fade_out_ms":100,"loop":True}
        recipe={"source_gain_db":-3,"background":track}
        v1=media.create_composition(self.project["id"],"Mix",segments,recipe)
        self.assertEqual(v1["audio"]["background"],track)
        v2=media.revise_composition(v1["composition_id"],segments)
        self.assertEqual(v2["audio"],v1["audio"])
        v3=media.revise_composition(v1["composition_id"],segments,{})
        self.assertEqual(v3["audio"],{})
        self.assertEqual(EditVersion.objects.get(pk=v1["id"]).audio,v1["audio"])
        for edit,mode in ((v1,"preview"),(v2,"export")):
            receipt=media.queue_rendition(edit["id"],mode)
            plan=receipt["rendition"]["profile"]["audio"]
            self.assertEqual(plan["output_samples"],72000)
            self.assertEqual(plan["background"]["output_start_sample"],6000)
            self.assertEqual(plan["background"]["play_samples"],66000)
            self.assertEqual(plan["background"]["clip_samples"],14400)
            jobs.process_job.call_local(receipt["id"])
            job=Job.objects.get(pk=receipt["id"])
            self.assertEqual(job.state,Job.State.SUCCEEDED,job.error)
            path=jobs.artifact_dir(job.id)/(mode+".mp4")
            meta=media.probe(path)
            self.assertTrue(meta["has_audio"])
            self.assertEqual(meta["duration_ms"],1500)
            streams=json.loads(subprocess.check_output(["ffprobe","-v","error","-show_streams","-of","json",str(path)]))["streams"]
            audio=next(s for s in streams if s["codec_type"]=="audio")
            self.assertAlmostEqual(float(audio["duration"]),1.5,delta=.025)
        # Non-looping bed must stop after its clip, even without a source audio stream.
        short=media.create_composition(self.project["id"],"Single clip",[segments[0]],
            {"background":dict(track,loop=False,fade_in_ms=0,fade_out_ms=0)})
        receipt=media.queue_rendition(short["id"])
        self.assertEqual(receipt["rendition"]["profile"]["audio"]["background"]["play_samples"],14400)
        jobs.process_job.call_local(receipt["id"])
        job=Job.objects.get(pk=receipt["id"])
        self.assertEqual(job.state,Job.State.SUCCEEDED,job.error)
        self.assertTrue(media.probe(jobs.artifact_dir(job.id)/"preview.mp4")["has_audio"])
        self.assertEqual(music.path(asset["id"]).read_bytes(),silence)

    def test_speech_mix_gain_keyframes_and_segment_overrides(self):
        """Diagnostic tones only: verify amplitude by frequency in real preview and export."""
        import math
        import struct
        import wave
        from . import music

        def tone(filename, frequency, seconds):
            target = self.root / filename
            with wave.open(str(target), "wb") as out:
                out.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
                out.writeframes(b"".join(struct.pack("<h", round(7000 * math.sin(2 * math.pi * frequency * i / 48000)))
                                          for i in range(48000 * seconds)))
            return target

        speech = tone("diagnostic-source.wav", 431, 1)
        bed = tone("diagnostic-bed.wav", 997, 4)
        track = self.upload_music(bed.read_bytes()).json()
        video = self.root / "diagnostic-source.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(self.root / "blue.mp4"),
                        "-i", str(speech), "-t", "1", "-c:v", "copy", "-c:a", "aac", str(video)],
                       check=True, timeout=15)
        source = self.upload("diagnostic.mp4", video.read_bytes()).json()
        seg = {"source_id": source["id"], "start_ms": 0, "end_ms": 1000}
        segments = [dict(seg, source_gain_db=0), dict(seg, source_gain_db=-60), seg]
        points = [{"time_ms": t, "gain_db": g} for t, g in
                  [(0, -24), (800, -24), (1100, -4), (1800, -4), (2100, -24)]]
        background = {"music_id": track["id"], "gain_keyframes": points}
        for bad in ([], [{"time_ms": 1, "gain_db": -4}],
                    [points[0], points[0]], [points[0], {"time_ms": 3001, "gain_db": 0}],
                    [{"time_ms": 0, "gain_db": float("nan")}], [{"time_ms": 0, "gain_db": True}]):
            with self.assertRaises(media.MediaError):
                music.validate({"background": dict(background, gain_keyframes=bad)}, 3000)
        for invalid in (True, -61, 12.1, float("nan")):
            with self.assertRaises(media.MediaError):
                media.create_composition(self.project["id"], "Invalid", [dict(seg, source_gain_db=invalid)])
        edit = media.create_composition(self.project["id"], "Speech montage", segments,
                                        {"source_gain_db": -6, "background": background})
        self.assertEqual(edit["audio"]["background"]["gain_db"], -24)
        self.assertEqual(edit["audio"]["background"]["gain_keyframes"], points)
        for mode in ("preview", "export"):
            receipt = media.queue_rendition(edit["id"], mode)
            plan = receipt["rendition"]["profile"]
            self.assertEqual(plan["timeline"][1]["source_gain_db"], -60)
            self.assertEqual(plan["audio"]["background"]["gain_keyframes"], points)
            jobs.process_job.call_local(receipt["id"])
            job = Job.objects.get(pk=receipt["id"])
            self.assertEqual(job.state, Job.State.SUCCEEDED, job.error)
            path = jobs.artifact_dir(job.id) / (mode + ".mp4")
            raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0",
                                           "-ac", "1", "-ar", "48000", "-f", "s16le", "-"])
            samples = struct.unpack("<" + "h" * (len(raw) // 2), raw)

            def magnitude(freq, start, end):
                window = samples[round(start * 48000):round(end * 48000)]
                a = sum(v * math.sin(2 * math.pi * freq * i / 48000) for i, v in enumerate(window))
                b = sum(v * math.cos(2 * math.pi * freq * i / 48000) for i, v in enumerate(window))
                return math.hypot(a, b) / len(window)

            spoken = [magnitude(431, t, t + .3) for t in (.3, 1.3, 2.3)]
            bg = [magnitude(997, t, t + .3) for t in (.3, 1.3, 2.3)]
            self.assertGreater(spoken[0], spoken[1] * 30)
            self.assertGreater(spoken[2], spoken[1] * 15)
            self.assertGreater(spoken[0], spoken[2] * 1.5)
            self.assertGreater(bg[1], bg[0] * 6)
            self.assertGreater(bg[1], bg[2] * 6)
            self.assertAlmostEqual(bg[0], bg[2], delta=bg[0] * .30)
        revised = media.revise_composition(edit["composition_id"], segments)
        self.assertEqual(revised["audio"], edit["audio"])
        self.assertEqual(EditVersion.objects.get(pk=edit["id"]).segments, edit["segments"])
        # Two independent music cues, a clear transition, and a music-free speech outro.
        second_bed = self.upload_music(tone("diagnostic-bed-B.wav", 1379, 4).read_bytes()).json()
        cues = [{"music_id": track["id"], "start_ms": 0, "end_ms": 1000,
                 "output_start_ms": 0, "output_end_ms": 1000, "gain_db": -10, "fade_out_ms": 100},
                {"music_id": second_bed["id"], "start_ms": 200, "end_ms": 1200,
                 "output_start_ms": 1000, "output_end_ms": 2000, "gain_db": 0, "fade_in_ms": 50,
                 "fade_out_ms": 100}]
        for bad in ([], cues[::-1], [cues[0], dict(cues[1], output_start_ms=900)],
                    [dict(cues[0], output_end_ms=3001)], [{"music_id": track["id"]}], [cues[0]] * 9):
            with self.assertRaises(media.MediaError):
                music.validate({"backgrounds": bad}, 3000)
        with self.assertRaises(media.MediaError):
            music.validate({"background": background, "backgrounds": cues}, 3000)
        multi = media.create_composition(self.project["id"], "Two music cues", segments,
                                         {"source_gain_db": 0, "backgrounds": cues})
        for mode in ("preview", "export"):
            receipt = media.queue_rendition(multi["id"], mode)
            plan = receipt["rendition"]["profile"]["audio"]
            self.assertEqual(plan["output_samples"], 144000)
            self.assertEqual([(c["output_start_sample"], c["output_end_sample"]) for c in plan["backgrounds"]],
                             [(0, 48000), (48000, 96000)])
            jobs.process_job.call_local(receipt["id"])
            job = Job.objects.get(pk=receipt["id"])
            self.assertEqual(job.state, Job.State.SUCCEEDED, job.error)
            path = jobs.artifact_dir(job.id) / (mode + ".mp4")
            raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0",
                                           "-ac", "1", "-ar", "48000", "-f", "s16le", "-"])
            samples = struct.unpack("<" + "h" * (len(raw) // 2), raw)
            first = [magnitude(997, t, t + .3) for t in (.3, 1.3, 2.3)]
            second = [magnitude(1379, t, t + .3) for t in (.3, 1.3, 2.3)]
            voice = [magnitude(431, t, t + .3) for t in (.3, 1.3, 2.3)]
            self.assertGreater(first[0], max(first[1:]) * 15)
            self.assertGreater(second[1], max(second[0], second[2]) * 15)
            self.assertGreater(second[1], first[0] * 2)
            self.assertGreater(voice[0], voice[1] * 30)
            self.assertGreater(voice[2], voice[1] * 30)
            self.assertGreater(voice[2], max(first[2], second[2]) * 30)
        self.assertEqual(media.revise_composition(multi["composition_id"], segments)["audio"], multi["audio"])
