import hashlib
import os
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TransactionTestCase, override_settings

from . import analysis, jobs, media
from .models import AssetAnalysis, Job, SourceAsset


class AnalysisTests(TransactionTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        override = override_settings(DATA_DIR=self.root)
        override.enable()
        self.addCleanup(override.disable)
        self.collection = media.create_collection("Fixtures")
        self.project = media.create_project(self.collection["id"], "Analysis")
        # Two distinct visual scenes, plus an actual silent audio track.
        fixture = self.root / "scenes.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                        "-f", "lavfi", "-i", "color=red:s=160x90:r=8:d=1",
                        "-f", "lavfi", "-i", "color=blue:s=160x90:r=8:d=1",
                        "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono",
                        "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
                        "-map", "[v]", "-map", "2:a", "-t", "2", "-c:v", "libx264",
                        "-threads", "1", "-pix_fmt", "yuv420p", "-c:a", "aac", str(fixture)],
                       check=True, timeout=25)
        self.data = fixture.read_bytes()

    def upload(self):
        return media.import_source(self.project["id"], SimpleUploadedFile("scenes.mp4", self.data))

    def run_version(self, asset):
        latest = asset["analysis"]
        jobs.process_job.call_local(latest["job_id"])
        return AssetAnalysis.objects.get(pk=latest["id"])

    def test_upload_automatic_analysis_real_ffmpeg(self):
        asset = self.upload()
        self.assertEqual(asset["analysis"]["state"], "queued")
        self.assertEqual(asset["analysis"]["number"], 1)
        row = self.run_version(asset)
        self.assertEqual(row.job.state, Job.State.SUCCEEDED, row.job.error)
        result = analysis.read_analysis(row.id)
        self.assertEqual(result["transcript"]["status"], "silent_audio")
        self.assertEqual(result["audio_quality"]["state"], "completed")
        self.assertEqual(result["audio_quality"]["speech_interval_count"], 0)
        self.assertIsNone(result["audio_quality"]["speech_rms_dbfs"])
        self.assertEqual(result["intelligence"]["detectors"]["motion"]["state"], "completed")
        self.assertGreater(result["intelligence"]["detectors"]["motion"]["samples"], 0)
        self.assertEqual(result["intelligence"]["highlight_count"], 0)
        if os.environ.get("FITA_TEST_VISION_MODELS") == "1":
            for kind in ("face", "pose"):
                diagnostic = result["intelligence"]["detectors"][kind]
                self.assertEqual(diagnostic["state"], "completed", f"{kind} detector: {diagnostic}")
                self.assertGreater(diagnostic["samples"], 0, f"{kind} detector: {diagnostic}")
        self.assertEqual(result["metadata"]["sha256"], hashlib.sha256(self.data).hexdigest())
        self.assertEqual(result["silences"], [{"start_ms": 0, "end_ms": 2000}])
        self.assertTrue(any(abs(x["timestamp_ms"]-1000)<=250 for x in result["scenes"]), result["scenes"])
        self.assertGreater(len(result["frames"]), 2)
        self.assertLessEqual(len(result["frames"]), 16)
        self.assertTrue(analysis.frame_path(row.id, 0).read_bytes().startswith(b"\x89PNG"))
        with self.assertRaises(analysis.AnalysisError):
            analysis.frame_path(row.id, -1)
        self.assertEqual(analysis.transcript_page(row.id)["total"], 0)
        self.assertTrue((jobs.artifact_dir(row.job.id)/"preview.mp4").is_file())
        self.assertFalse((jobs.artifact_dir(row.job.id)/"audio.wav").exists())
        self.assertEqual(media.source_path(asset["id"]).read_bytes(), self.data)
        jobs.process_job.call_local(str(row.job.id))
        row.job.refresh_from_db()
        self.assertEqual(row.job.attempts, 1)

    def test_versions_retry_failure_and_transcript_pagination(self):
        asset = self.upload()
        first = asset["analysis"]
        self.assertEqual(analysis.queue_analysis(asset["id"])["id"], first["id"])
        with patch.object(analysis, "render_analysis", side_effect=analysis.AnalysisError("Test failure")):
            jobs.process_job.call_local(first["job_id"])
        self.assertEqual(Job.objects.get(pk=first["job_id"]).state, Job.State.FAILED)
        with self.assertRaises(analysis.AnalysisError):
            analysis.read_analysis(first["id"])
        second = analysis.queue_analysis(asset["id"])
        self.assertEqual(second["number"], 2)
        self.assertNotEqual(second["id"], first["id"])
        # Exercise transcript persistence/pagination deterministically without a network
        # dependency. A local Whisper model is exercised on real speech at acceptance.
        transcript = {"status": "completed", "language": "pt", "segments": [
            {"start_ms": 0, "end_ms": 500, "text": "Teste"},
            {"start_ms": 500, "end_ms": 1000, "text": "local"}]}
        def fake_transcribe(audio, output, profile, duration):
            self.assertTrue(audio.is_file())
            output.write_text("{}")
            return transcript
        with patch.object(analysis, "silence_intervals", return_value=[]), patch.object(analysis, "transcribe", side_effect=fake_transcribe):
            jobs.process_job.call_local(second["job_id"])
        page = analysis.transcript_page(second["id"], 0, 1)
        self.assertEqual(page["segments"], transcript["segments"][:1])
        self.assertEqual(page["next_offset"], 1)
        self.assertEqual(analysis.transcript_page(second["id"], 1, 1)["segments"], transcript["segments"][1:])
        self.assertEqual(AssetAnalysis.objects.filter(source_id=asset["id"]).count(), 2)
        self.assertEqual(Job.objects.get(pk=first["job_id"]).error, "Test failure")

    def test_backfill_only_sources_without_analysis(self):
        asset = self.upload()
        # Reproduce a pre-M2 source by removing the test-only pending row.
        Job.objects.filter(analysis_id=asset["analysis"]["id"]).delete()
        AssetAnalysis.objects.filter(pk=asset["analysis"]["id"]).delete()
        self.assertEqual(AssetAnalysis.objects.count(), 0)
        analysis.backfill_sources()
        analysis.backfill_sources()
        self.assertEqual(AssetAnalysis.objects.filter(source_id=asset["id"]).count(), 1)

    def test_silence_parser_bounds(self):
        self.assertEqual(analysis.silence_intervals("silence_start: -0.08\nsilence_end: 0.5\nsilence_start: 1.1", 2000, 300),
                         [{"start_ms": 0, "end_ms": 500}, {"start_ms": 1100, "end_ms": 2000}])

    def test_authenticated_mcp_analysis_and_image(self):
        from importlib import reload
        from django.contrib.auth import get_user_model
        from starlette.testclient import TestClient
        from fita import mcp_app
        from . import security
        asset = self.upload()
        row = self.run_version(asset)
        self.assertEqual(row.job.state, Job.State.SUCCEEDED, row.job.error)
        app = reload(mcp_app).app
        user = get_user_model().objects.create_user(username="analysis", password="local-test-password")
        base = "https://test.example.ts.net/fita/mcp"
        token = security._tokens(base, user, user.get_session_auth_hash())["access_token"]
        headers = {"host":"test.example.ts.net", "x-forwarded-host":"test.example.ts.net",
                   "x-forwarded-proto":"https", "x-forwarded-prefix":"/fita/mcp",
                   "accept":"application/json, text/event-stream"}
        with TestClient(app, base_url="https://test.example.ts.net", headers=headers) as client:
            def rpc(method, params=None):
                payload = {"jsonrpc":"2.0", "id":1, "method":method}
                if params is not None:
                    payload["params"] = params
                response = client.post("/", json=payload, headers={"authorization":"Bearer "+token})
                self.assertEqual(response.status_code, 200, response.text)
                return response.json()["result"]
            self.assertEqual(client.post("/", json={"jsonrpc":"2.0", "id":1, "method":"tools/list"}).status_code, 401)
            rpc("initialize", {"protocolVersion":"2025-06-18", "capabilities":{}, "clientInfo":{"name":"test","version":"1"}})
            tools = [tool["name"] for tool in rpc("tools/list")["tools"]]
            for name in ("get_source_frame","list_source_events","list_project_highlights","queue_music_analysis",
                         "inspect_music_analysis","read_music_beats","suggest_highlight_montage",
                         "inspect_source_audio","suggest_audio_treatment","inspect_audio_mix"):
                self.assertIn(name,tools)
            events = rpc("tools/call", {"name":"list_source_events","arguments":{"analysis_id":str(row.id),"limit":2}})
            self.assertFalse(events.get("isError",False),events)
            result = rpc("tools/call", {"name":"read_source_analysis", "arguments":{"analysis_id":str(row.id)}})
            self.assertFalse(result.get("isError", False), result)
            image = rpc("tools/call", {"name":"get_source_frame", "arguments":{"analysis_id":str(row.id), "frame_index":0}})
            self.assertFalse(image.get("isError", False), image)
            self.assertEqual(image["content"][0]["type"], "image")
            self.assertEqual(image["content"][0]["mimeType"], "image/png")

    def test_failed_old_pipeline_retried_once(self):
        asset = self.upload()
        row = AssetAnalysis.objects.get(pk=asset["analysis"]["id"])
        row.profile = {**row.profile, "pipeline": 1}
        row.save(update_fields=["profile"])
        with patch.object(analysis, "render_analysis", side_effect=analysis.AnalysisError("old pipeline")):
            jobs.process_job.call_local(str(row.job.id))
        analysis.backfill_sources()
        analysis.backfill_sources()
        latest = AssetAnalysis.objects.filter(source_id=asset["id"]).latest("number")
        self.assertEqual(latest.number, 2)
        self.assertEqual(latest.profile["pipeline"], analysis.PIPELINE)
        self.assertEqual(latest.job.state, Job.State.QUEUED)
        self.assertEqual(AssetAnalysis.objects.filter(source_id=asset["id"]).count(), 2)

    def test_canonical_wav_decoding_without_pyav(self):
        import wave
        import struct
        from .transcribe import pcm_samples
        audio = self.root / "pcm.wav"
        with wave.open(str(audio), "wb") as writer:
            writer.setnchannels(1)
            writer.setsampwidth(2)
            writer.setframerate(16000)
            writer.writeframes(struct.pack("<hhhh", -32768, -16384, 0, 16384))
        self.assertEqual(pcm_samples(audio).tolist(), [-1.0, -0.5, 0.0, 0.5])
