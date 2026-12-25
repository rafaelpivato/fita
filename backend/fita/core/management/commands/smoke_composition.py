"""Explicit CI/diagnostic task using only silent synthetic fixtures."""
import hashlib
import subprocess
import tempfile
import time
import wave
from pathlib import Path

from django.core.files import File
from django.core.management.base import BaseCommand, CommandError
from fita.core import media, jobs, music
from fita.core.models import Job


class Command(BaseCommand):
    help = "Create two silent synthetic sources, queue a composition and verify the real worker."

    def handle(self, *args, **options):
        collection = media.create_collection("Synthetic smoke fixtures")
        project = media.create_project(collection["id"], "Two-source composition")
        sources = []
        with tempfile.TemporaryDirectory() as directory:
            for color in ("red", "blue"):
                path = Path(directory) / f"{color}.mp4"
                subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                                "-i", f"color=c={color}:s=160x90:r=8", "-t", "1", "-an", "-c:v", "libx264",
                                "-threads", "1", "-pix_fmt", "yuv420p", str(path)], check=True, timeout=20)
                with path.open("rb") as original:
                    sources.append(media.import_source(project["id"], File(original, name=path.name)))
            # Explicit, authorized silence fixture; no music or audible signal is generated in CI.
            audio_file = Path(directory) / "silence.wav"
            with wave.open(str(audio_file), "wb") as silence:
                silence.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
                silence.writeframes(b"\x00" * 48000)
            with audio_file.open("rb") as original:
                asset = music.import_audio(File(original, name=audio_file.name), True)
        edit = media.create_composition(project["id"], "Two colors", [
            {"source_id": source["id"], "start_ms": 0, "end_ms": 750, "fade_in_ms": 125,
             "zoom_start": 1, "zoom_end": 1.2, "captions": [{"start_ms": 250, "end_ms": 750, "text": "Smoke test"}]} for source in sources
        ])
        receipt = media.queue_rendition(edit["id"])
        export = media.queue_rendition(edit["id"], "export")
        mixed = media.revise_composition(edit["composition_id"], edit["segments"],
            {"background": {"music_id": asset["id"], "start_ms": 100, "end_ms": 400, "loop": True,
                            "gain_db": -18, "fade_in_ms": 100, "fade_out_ms": 100}})
        mix_export = media.queue_rendition(mixed["id"], "export")
        identifier = receipt["id"]
        self.stdout.write(f"Queued composition preview {identifier} and export {export['id']}")
        deadline = time.monotonic() + 160
        while time.monotonic() < deadline:
            job = Job.objects.get(pk=identifier)
            final = Job.objects.get(pk=export["id"])
            mix_job = Job.objects.get(pk=mix_export["id"])
            if mix_job.state == Job.State.FAILED:
                raise CommandError(mix_job.error)
            if final.state == Job.State.FAILED:
                raise CommandError(final.error)
            if job.state == Job.State.FAILED:
                raise CommandError(job.error)
            if all(j.state == Job.State.SUCCEEDED for j in (job, final, mix_job)):
                output = jobs.artifact_dir(job.pk) / "preview.mp4"
                result = media.probe(output)
                if result["has_audio"] or abs(result["duration_ms"] - 1500) > 125:
                    raise CommandError("Output does not match the expected silent fixture")
                exported = media.probe(jobs.artifact_dir(final.pk) / "export.mp4")
                profile = final.rendition.profile
                if (exported["width"], exported["height"]) != (profile["width"], profile["height"]):
                    raise CommandError("Export dimensions do not match profile")
                mixed_meta = media.probe(jobs.artifact_dir(mix_job.pk) / "export.mp4")
                if not mixed_meta["has_audio"] or abs(mixed_meta["duration_ms"] - 1500) > 10:
                    raise CommandError("Mixed output does not match expected audio/video duration")
                if hashlib.sha256(music.path(asset["id"]).read_bytes()).hexdigest() != asset["sha256"]:
                    raise CommandError("Music original changed")
                for source in sources:
                    if hashlib.sha256(media.source_path(source["id"]).read_bytes()).hexdigest() != source["sha256"]:
                        raise CommandError("Original changed")
                for source in sources:
                    analysis = Job.objects.get(pk=source["analysis"]["job_id"])
                    if analysis.state != Job.State.SUCCEEDED or not (jobs.artifact_dir(analysis.id) / "preview.mp4").is_file():
                        raise CommandError(f"Source analysis did not complete: {analysis.state} {analysis.error}")
                self.stdout.write(self.style.SUCCESS(f"PASS: two-source job {identifier}, analyses and background-track export completed, original hashes unchanged"))
                return
            time.sleep(1)
        raise CommandError("Composition worker smoke timed out")
