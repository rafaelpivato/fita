"""M2 source intelligence. All time values refer to the immutable original.

Preview-relative scene and frame timestamps are quantized to the analysis FPS.
No external service receives media; Whisper runs locally in a bounded subprocess.
"""
import json
import logging
import math
import re
import shutil
import subprocess
import sys

from django.conf import settings
from django.db import transaction

from . import media, configuration, execution, intelligence, audio_processing
from .models import AssetAnalysis, Job, SourceAsset


logger = logging.getLogger(__name__)
PIPELINE = 5


class AnalysisError(ValueError):
    pass


def analysis_profile(language="auto", language_origin="project"):
    from .transcribe import normalize_language
    language = normalize_language(language)
    processing = configuration.processing()
    return {**settings.ANALYSIS, **{f"preview_{k}": processing[f"analysis_{k}"] for k in ("width","height","fps")},
            "pipeline": PIPELINE, "word_timestamps": True, "transcription_language": language, "transcription_language_origin": language_origin,
            "intelligence": intelligence.profile(),
            "audio_quality": {"version":audio_processing.VERSION}}


def language_selection(profile):
    """Resolve the immutable selected language and its provenance.

    Before project preferences existed, explicit pt/en values were video
    overrides. Legacy auto profiles are indistinguishable from explicit auto
    overrides and follow the project on the next new analysis.
    """
    language = profile.get("transcription_language", "auto")
    origin = profile.get("transcription_language_origin", "project" if language == "auto" else "source")
    return language, origin


@transaction.atomic
def queue_analysis(source_id, *, initial=False, language=None):
    source = media._get(SourceAsset, source_id)
    latest = source.analyses.order_by("-number").first()
    from .transcribe import normalize_language
    previous_language, previous_origin = language_selection(latest.profile if latest else {})
    if language == "project" or (language is None and previous_origin == "project"):
        selected_language, selected_origin = source.project.transcription_language, "project"
    elif language is None:
        selected_language, selected_origin = previous_language, "source"
    else:
        selected_language, selected_origin = normalize_language(language), "source"
    if latest and (initial or latest.job.state in (Job.State.QUEUED, Job.State.RUNNING)):
        if language is not None and (selected_language, selected_origin) != (previous_language, previous_origin):
            raise AnalysisError("Analysis already queued or running; cancel or wait before changing the language")
        return summary(latest)
    version = AssetAnalysis.objects.create(source=source, number=latest.number+1 if latest else 1,
                                           profile=analysis_profile(selected_language, selected_origin))
    job = Job.objects.create(kind="source_analysis", analysis=version)
    from .jobs import process_job
    transaction.on_commit(lambda: process_job(str(job.id)), robust=True)
    return summary(version)


def backfill_sources():
    # Existing M1 imports must be prepared without requiring another upload.
    # Each pending source receives exactly one initial version.
    for source_id in SourceAsset.objects.filter(analyses__isnull=True).order_by("created_at").values_list("id", flat=True)[:20]:
        with transaction.atomic():
            if SourceAsset.objects.filter(pk=source_id).exists():
                queue_analysis(source_id, initial=True)
    # Only failed results from older pipeline revisions are retried automatically.
    # Successful prior versions and same-revision failures remain untouched.
    for source in SourceAsset.objects.filter(analyses__job__state=Job.State.FAILED).exclude(
            analyses__profile__pipeline=PIPELINE).distinct().order_by("created_at")[:20]:
        with transaction.atomic():
            latest = source.analyses.select_related("job").order_by("-number").first()
            if latest and latest.job.state == Job.State.FAILED and latest.profile.get("pipeline", 0) < PIPELINE:
                queue_analysis(source.id)


def summary(row):
    job = row.job
    result = row.result if job.state == Job.State.SUCCEEDED else {}
    return {"id": str(row.id), "source_id": str(row.source_id), "number": row.number,
            "state": job.state, "job_id": str(job.id), "error": job.error,
            "progress": job.progress, "stage": job.stage, "cancel_requested": job.cancel_requested,
            "profile": row.profile, "created_at": row.created_at.isoformat(),
            "transcript_count": len(result.get("transcript", {}).get("segments", [])),
            "language": result.get("transcript", {}).get("language"),
            "language_requested": language_selection(row.profile)[0],
            "language_origin": language_selection(row.profile)[1],
            "transcription_status": result.get("transcript", {}).get("status"),
            "silence_count": len(result.get("silences", [])), "scene_count": len(result.get("scenes", [])),
            "frames": result.get("frames", []), "intelligence": intelligence.summarize(result.get("intelligence")),
            "audio_quality": audio_processing.summary(result.get("audio_quality"))}


def inspect(source_id):
    source = media._get(SourceAsset, source_id)
    return {"source": media.source_data(source), "versions": [summary(row) for row in
            source.analyses.select_related("job").order_by("-number")[:20]]}


def successful(analysis_id):
    row = media._get(AssetAnalysis, analysis_id)
    if row.job.state != Job.State.SUCCEEDED:
        raise AnalysisError("Analysis has not completed")
    return row


def read_analysis(analysis_id, offset=0, limit=100):
    if type(offset) is not int or type(limit) is not int or offset < 0 or not 1 <= limit <= 100:
        raise AnalysisError("Use an offset >= 0 and a limit from 1 to 100")
    row = successful(analysis_id)
    result = row.result
    transcript = result.get("transcript", {})
    return {**summary(row), "metadata": result["metadata"], "silences": result["silences"][offset:offset+limit],
            "scenes": result["scenes"][offset:offset+limit], "event_offset": offset,
            "next_event_offset": offset+limit if offset+limit < max(len(result["silences"]), len(result["scenes"])) else None,
            "preview": result["preview"], "transcript": {k: v for k, v in transcript.items() if k != "segments"}}


def transcript_page(analysis_id, offset=0, limit=50):
    if type(offset) is not int or type(limit) is not int or offset < 0 or not 1 <= limit <= 100:
        raise AnalysisError("Use an offset >= 0 and a limit from 1 to 100")
    row = successful(analysis_id)
    transcript = row.result["transcript"]
    segments = transcript["segments"]
    has_words = any(segment.get("words") for segment in segments)
    return {"analysis_id": str(row.id), "language": transcript.get("language"),
            "language_requested": language_selection(row.profile)[0],
            "language_origin": language_selection(row.profile)[1], "status": transcript["status"],
            "word_timing": "estimated" if has_words else "unavailable",
            "word_alignment": "faster-whisper" if has_words else None,
            "offset": offset, "total": len(segments), "segments": segments[offset:offset+limit],
            "next_offset": offset+limit if offset+limit < len(segments) else None}


def frame_path(analysis_id, index):
    row = successful(analysis_id)
    frames = row.result["frames"]
    if type(index) is not int or not 0 <= index < len(frames):
        raise AnalysisError("Unknown frame index; inspect the analysis for available timestamps")
    from .jobs import artifact_dir
    path = artifact_dir(row.job.id) / f"frame-{index:03d}.png"
    if not path.is_file():
        raise AnalysisError("Frame artifact missing")
    return path


def run_ffmpeg(args, timeout=300, progress=None):
    return execution.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "info", "-y", *args],
                          check=True, timeout=timeout, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, progress=progress)


def milliseconds(value, duration):
    return max(0, min(duration, round(float(value) * 1000)))


def silence_intervals(log, duration, minimum):
    intervals = []
    start = None
    for kind, value in re.findall(r"silence_(start|end):\s*(-?[\d.]+)", log):
        stamp = milliseconds(value, duration)
        if kind == "start":
            start = stamp
        elif start is not None:
            if stamp-start >= minimum:
                intervals.append({"start_ms": start, "end_ms": stamp})
            start = None
    if start is not None and duration-start >= minimum:
        intervals.append({"start_ms": start, "end_ms": duration})
    return intervals


def selected_frames(count, fps, scenes, maximum):
    if count < 1:
        raise AnalysisError("Preview contains no frames")
    # Retain both endpoints and distribute samples across the source. Prefer
    # scene-change frames when space remains; never exceed the configured bound.
    uniform = min(count, max(2, maximum//2))
    candidates = {round(i*(count-1)/max(1, uniform-1)) for i in range(uniform)}
    for ms in scenes:
        if len(candidates) >= maximum:
            break
        candidates.add(max(0, min(count-1, round(ms*fps/1000))))
    if len(candidates) < min(count, maximum):
        for i in range(min(count, maximum)):
            candidates.add(round(i*(count-1)/max(1, min(count, maximum)-1)))
            if len(candidates) >= maximum:
                break
    return sorted(candidates)


def transcribe(audio, output, profile, duration):
    cache = settings.DATA_DIR / "models"
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        execution.run([sys.executable, "-m", "fita.core.transcribe", str(audio), str(output), str(cache),
                        profile["whisper_model"], str(profile["cpu_threads"]), str(duration),
                        "words" if profile.get("word_timestamps") else "segments", profile.get("transcription_language", "auto")],
                       check=True, timeout=profile["transcription_timeout"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, progress=("transcribing",51,72,None))
        result = json.loads(output.read_text(encoding="utf-8"))
    except subprocess.CalledProcessError as exc:
        stderr = (exc.stderr or b"").decode(errors="replace")
        # Log only bounded, whitelisted diagnostic categories; never dump media,
        # model download URLs, request headers or raw exception traces.
        failure = re.search(r"FITA_WHISPER_FAILURE (model_load|inference) ([A-Za-z0-9_]{1,80})", stderr)
        cause = f"{failure.group(1)}: {failure.group(2)}" if failure else f"process exit {exc.returncode}"
        if "socksio" in stderr:
            cause = "SOCKS dependency missing"
        elif "PermissionError" in stderr:
            cause = "model cache permission denied"
        elif "HTTPStatusError" in stderr or "HfHubHTTPError" in stderr:
            cause += " (model HTTP request failed)"
        logger.warning("Local Whisper failed: %s", cause)
        raise AnalysisError(f"Local Whisper failed: {cause}. Check model download access and retry.") from None
    except subprocess.TimeoutExpired:
        raise AnalysisError("Local Whisper transcription timed out. Retry after checking worker resources.") from None
    except (OSError, ValueError):
        raise AnalysisError("Local Whisper could not start or returned an invalid result.") from None
    return {"status": "completed", **result}


def render_analysis(job):
    from .jobs import artifact_dir
    row = job.analysis
    source = row.source
    p = row.profile
    original = media.source_path(source.id)
    final = artifact_dir(job.id)
    staging = final.with_name(final.name + ".tmp")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, mode=0o700)
    try:
        w, h, fps = p["preview_width"], p["preview_height"], p["preview_fps"]
        if source.width > source.height and w < h:
            w, h = h, w
        duration = source.duration_ms/1000
        timeout = max(90, min(1800, math.ceil(duration*max(2,w*h*fps/(180*320*8)))))
        preview = staging / "preview.mp4"
        run_ffmpeg([*media.INPUT_OPTIONS, "-i", str(original), "-map", "0:V:0", "-map", "0:a:0?",
                    "-vf", f"fps={fps},scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1",
                    "-t", str(source.duration_ms/1000), "-c:v", "libx264", "-preset", "ultrafast",
                    "-threads", "1", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(preview)], timeout, ("analysis_preview",5,25,duration))
        execution.checkpoint("counting_frames",25)
        count_result = execution.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
                                       "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(preview)],
                                      check=True, capture_output=True, timeout=timeout)
        frame_count = int(count_result.stdout.strip())
        scene_log = run_ffmpeg(["-i", str(preview), "-vf", f"select=gt(scene\\,{p['scene_threshold']}),showinfo",
                                "-an", "-f", "null", "-"], timeout, ("detecting_scenes",30,40,duration)).stderr.decode(errors="replace")
        scenes = sorted({milliseconds(x, source.duration_ms) for x in
                  re.findall(r"pts_time:\s*([\d.]+)", scene_log) if milliseconds(x, source.duration_ms) > 0})
        # Keep the original audio in the preview, and derive a temporary mono WAV only for analysis.
        silences = []
        transcript = {"status": "no_audio", "language": None, "segments": []}
        audio = None
        if source.has_audio:
            audio = staging / "audio.wav"
            run_ffmpeg([*media.INPUT_OPTIONS, "-i", str(original), "-map", "0:a:0", "-vn",
                        "-t", str(source.duration_ms/1000), "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(audio)], timeout, ("extracting_audio",40,47,duration))
            silence_log = run_ffmpeg(["-i", str(audio), "-af",
                                      f"silencedetect=noise={p['silence_db']}dB:d={p['silence_min_ms']/1000}",
                                      "-f", "null", "-"], timeout, ("detecting_silence",47,51,duration)).stderr.decode(errors="replace")
            silences = silence_intervals(silence_log, source.duration_ms, p["silence_min_ms"])
            if silences and silences[0]["start_ms"] == 0 and silences[0]["end_ms"] >= source.duration_ms-40:
                transcript = {"status": "silent_audio", "language": None, "segments": []}
            else:
                output = staging / "transcript.json"
                transcript = transcribe(audio, output, p, source.duration_ms)
                output.unlink(missing_ok=True)
        quality = None
        if p.get("audio_quality"):
            import wave
            try:
                quality = audio_processing.measure(audio, transcript, source.duration_ms)
            except (OSError, ValueError, wave.Error) as exc:
                quality = {"version":audio_processing.VERSION,"state":"unavailable","detail":type(exc).__name__,"speech_intervals":[]}
        evidence = intelligence.run_video(row, original, audio, staging) if p.get("intelligence") else None
        if audio:
            audio.unlink()
        indices = selected_frames(frame_count, fps, scenes, p["max_frames"])
        if evidence:
            # Bound new evidence samples independently of the original uniform budget.
            extra = {max(0,min(frame_count-1,round(h["peak_ms"]*fps/1000)))
                     for h in evidence.get("highlights",[])[:24]}
            indices = sorted(set(indices) | extra)
        # Produce image artifacts with an exact preview frame index (not a guessed seek time).
        select = "+".join(f"eq(n\\,{x})" for x in indices)
        run_ffmpeg(["-i", str(preview), "-vf", f"select={select}", "-fps_mode", "vfr", "-an",
                    "-threads", "1", "-start_number", "0", str(staging / "frame-%03d.png")], timeout, ("extracting_frames",92,96,None))
        frames = [{"index": i, "preview_frame": n, "timestamp_ms": min(source.duration_ms-1, round(n*1000/fps))}
                  for i, n in enumerate(indices)]
        if any(not (staging / f"frame-{i:03d}.png").is_file() for i in range(len(frames))):
            raise AnalysisError("Frame extraction did not produce the expected images")
        if evidence:
            intelligence.enrich_frames(evidence, frames)
        result = {"metadata": {k: getattr(source, k) for k in ("duration_ms", "width", "height", "has_audio", "size_bytes", "sha256", "mime_type")},
                  "preview": {"width": w, "height": h, "fps": fps, "frames": frame_count},
                  "silences": silences, "scenes": [{"timestamp_ms": x} for x in scenes],
                  "frames": frames, "transcript": transcript, "intelligence": evidence}
        if quality is not None:
            result["audio_quality"] = quality
        execution.checkpoint("publishing",97)
        shutil.rmtree(final, ignore_errors=True)
        staging.replace(final)
        AssetAnalysis.objects.filter(pk=row.id).update(result=result)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
